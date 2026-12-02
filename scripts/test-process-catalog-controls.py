#!/usr/bin/env python3
"""Semantic validator, vector runner, and negative-control suite for process-catalog/v0."""

from __future__ import annotations

import fnmatch
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
FAMILY_DIR = REPO_ROOT / "schemas" / "process-catalog" / "v0"
RFC8785_SCRIPT = REPO_ROOT / "scripts" / "rfc8785-canonicalize.py"
GENERATOR_SCRIPT = REPO_ROOT / "scripts" / "gen-process-catalog.py"

CANONICAL_WINDOWS_CONSOLE_EVENTS: dict[str, int] = {
    "CTRL_C_EVENT": 0,
    "CTRL_BREAK_EVENT": 1,
    "CTRL_CLOSE_EVENT": 2,
    "CTRL_LOGOFF_EVENT": 5,
    "CTRL_SHUTDOWN_EVENT": 6,
}

FULMEN_V1_WINDOWS_EVENTS: dict[str, str] = {
    "int": "CTRL_C_EVENT",
    "quit": "CTRL_BREAK_EVENT",
    "term": "CTRL_CLOSE_EVENT",
}

REVIEWED_RANGE_EXCEPTIONS: frozenset[tuple[int, str, str]] = frozenset(
    {(64, "EXIT_USAGE", "usage")}
)


class ValidationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def sha256_bytes(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def run_goneat_validate(schema_path: Path, data_path: Path) -> None:
    goneat = shutil.which("goneat")
    if not goneat:
        raise RuntimeError("goneat is required")
    proc = subprocess.run(
        [
            goneat,
            "validate",
            "data",
            "--schema-file",
            str(schema_path),
            "--data",
            str(data_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise ValidationError(
            "schema_invalid",
            f"{data_path.name} failed {schema_path.name}: {proc.stderr or proc.stdout}",
        )


def check_rfc8785_file(data_path: Path) -> None:
    raw = data_path.read_bytes()
    if not raw.endswith(b"\n") or raw.endswith(b"\n\n") or b"\r" in raw:
        raise ValidationError(
            "canonical_newline",
            f"{data_path.name} must end with a single LF newline and contain no CR",
        )
    proc = subprocess.run(
        [sys.executable, str(RFC8785_SCRIPT), str(data_path)],
        capture_output=True,
        check=True,
    )
    expected = proc.stdout.rstrip(b"\n") + b"\n"
    if raw != expected:
        raise ValidationError(
            "canonical_bytes",
            f"{data_path.name} is not byte-exact RFC 8785 canonical JSON + LF",
        )


def validate_signals_semantics(doc: dict[str, Any]) -> None:
    win_events = doc.get("windows_console_events", [])
    seen_event_names: set[str] = set()
    seen_event_codes: set[int] = set()
    event_code_by_name: dict[str, int] = {}
    prev_code = -1
    for ev in win_events:
        name = ev["name"]
        code = ev["code"]
        if name in seen_event_names:
            raise ValidationError(
                "duplicate_windows_event", f"duplicate event name {name}"
            )
        if code in seen_event_codes:
            raise ValidationError(
                "duplicate_windows_event_code", f"duplicate event code {code}"
            )
        if code < prev_code:
            raise ValidationError(
                "unsorted_windows_events",
                "windows_console_events must be sorted by code",
            )
        if CANONICAL_WINDOWS_CONSOLE_EVENTS.get(name) != code:
            raise ValidationError(
                "invalid_windows_event_code",
                f"non-canonical Win32 console event code {name}={code}",
            )
        prev_code = code
        seen_event_names.add(name)
        seen_event_codes.add(code)
        event_code_by_name[name] = code

    if event_code_by_name != CANONICAL_WINDOWS_CONSOLE_EVENTS:
        raise ValidationError(
            "invalid_windows_event_code",
            "windows_console_events inventory does not match canonical Win32 console events",
        )

    signals = doc.get("signals", [])
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    seen_tokens: set[str] = set()
    platform_nums: dict[str, set[int]] = {
        "linux": set(),
        "darwin": set(),
        "freebsd": set(),
    }

    ids = [s["id"] for s in signals]
    if ids != sorted(ids):
        raise ValidationError(
            "unsorted_signals", "signals array must be sorted by id ascending"
        )

    for sig in signals:
        sig_id = sig["id"]
        sig_name = sig["name"]
        if sig_id in seen_ids:
            raise ValidationError(
                "duplicate_signal_id", f"duplicate signal id {sig_id}"
            )
        if sig_name in seen_names:
            raise ValidationError(
                "duplicate_signal_name", f"duplicate signal name {sig_name}"
            )
        seen_ids.add(sig_id)
        seen_names.add(sig_name)

        norm_name = sig_name.upper()
        if norm_name in seen_tokens:
            raise ValidationError(
                "duplicate_signal_alias", f"token collision on {norm_name}"
            )
        seen_tokens.add(norm_name)

        aliases = sig.get("aliases", [])
        if aliases != sorted(aliases):
            raise ValidationError(
                "unsorted_aliases", f"aliases for {sig_id} must be sorted"
            )
        for alias in aliases:
            tok = alias.upper()
            if tok in seen_tokens:
                raise ValidationError(
                    "duplicate_signal_alias", f"alias collision on {alias}"
                )
            seen_tokens.add(tok)

        pnums = sig["platform_numbers"]
        pshell = sig["shell_presentation_exit_codes"]
        for plat in ("linux", "darwin", "freebsd"):
            num = pnums[plat]
            if num in platform_nums[plat]:
                raise ValidationError(
                    "duplicate_platform_number",
                    f"duplicate {plat} signal number {num} on {sig_id}",
                )
            platform_nums[plat].add(num)
            if pshell[plat] != 128 + num:
                raise ValidationError(
                    "shell_presentation_mismatch",
                    f"{sig_id}.{plat} shell code {pshell[plat]} != 128 + {num}",
                )

        win_sup = sig["platform_support"]["windows"]
        win_map = sig["windows_mapping"]
        if win_sup == "unsupported":
            if win_map is not None:
                raise ValidationError(
                    "invalid_windows_mapping",
                    f"{sig_id}: unsupported windows signal must have windows_mapping=null",
                )
        elif win_sup == "mapped":
            if win_map is None:
                raise ValidationError(
                    "invalid_windows_mapping",
                    f"{sig_id}: mapped windows signal must declare windows_mapping",
                )
            if win_map["kind"] == "console_event":
                if win_map.get("convention") != "fulmen-v1":
                    raise ValidationError(
                        "invalid_windows_mapping",
                        f"{sig_id}: console_event mapping must declare convention='fulmen-v1'",
                    )
                ev_name = win_map["event"]
                if FULMEN_V1_WINDOWS_EVENTS.get(sig_id) != ev_name:
                    raise ValidationError(
                        "invalid_windows_event_pairing",
                        f"{sig_id}: fulmen-v1 convention does not pair {sig_id} with {ev_name}",
                    )
                if ev_name not in event_code_by_name:
                    raise ValidationError(
                        "invalid_windows_mapping",
                        f"{sig_id}: unknown windows console event {ev_name}",
                    )
                if event_code_by_name[ev_name] != win_map["event_code"]:
                    raise ValidationError(
                        "invalid_windows_mapping",
                        f"{sig_id}: event_code mismatch for {ev_name}",
                    )
            elif win_map["kind"] == "terminate_process":
                if sig["capabilities"]["catchable"] is not False or sig_id != "kill":
                    raise ValidationError(
                        "invalid_windows_mapping",
                        f"{sig_id}: terminate_process mapping is permitted only for non-catchable kill",
                    )


def validate_exit_codes_semantics(
    ec_doc: dict[str, Any], sig_doc: dict[str, Any]
) -> None:
    signals_by_id = {s["id"]: s for s in sig_doc["signals"]}

    categories = ec_doc["categories"]
    cat_by_id: dict[str, dict[str, Any]] = {}
    prev_min = -1
    for cat in categories:
        cid = cat["id"]
        if cid in cat_by_id:
            raise ValidationError("duplicate_category_id", f"duplicate category {cid}")
        rmin = cat["range"]["min"]
        rmax = cat["range"]["max"]
        if rmin > rmax:
            raise ValidationError(
                "invalid_category_range", f"{cid}: min {rmin} > max {rmax}"
            )
        if rmin < prev_min:
            raise ValidationError(
                "unsorted_categories", "categories must be sorted by range.min"
            )
        prev_min = rmin
        cat_by_id[cid] = cat

    seen_codes: set[int] = set()
    seen_names: set[str] = set()
    seen_tokens: set[str] = set()
    referenced_signals: dict[str, dict[str, Any]] = {}
    ec_by_code: dict[int, dict[str, Any]] = {}

    codes_list = [r["code"] for r in ec_doc["exit_codes"]]
    if codes_list != sorted(codes_list):
        raise ValidationError(
            "unsorted_exit_codes", "exit_codes must be sorted by code ascending"
        )

    for row in ec_doc["exit_codes"]:
        code = row["code"]
        name = row["name"]
        cid = row["category"]
        if code in seen_codes:
            raise ValidationError("duplicate_exit_code", f"duplicate exit code {code}")
        if name in seen_names:
            raise ValidationError(
                "duplicate_exit_name", f"duplicate exit code name {name}"
            )
        if cid not in cat_by_id:
            raise ValidationError("unknown_category", f"{name}: unknown category {cid}")
        seen_codes.add(code)
        seen_names.add(name)
        ec_by_code[code] = row

        if name in seen_tokens:
            raise ValidationError("duplicate_exit_alias", f"token collision on {name}")
        seen_tokens.add(name)
        aliases = row.get("aliases", [])
        if aliases != sorted(aliases):
            raise ValidationError(
                "unsorted_exit_aliases", f"aliases on {name} must be sorted"
            )
        for alias in aliases:
            if alias in seen_tokens:
                raise ValidationError(
                    "duplicate_exit_alias", f"alias collision on {alias}"
                )
            seen_tokens.add(alias)

        cat_range = cat_by_id[cid]["range"]
        in_range = cat_range["min"] <= code <= cat_range["max"]
        is_exception = bool(row.get("range_exception", False))
        if not in_range:
            if not is_exception:
                raise ValidationError(
                    "range_violation",
                    f"{name} ({code}) outside category {cid} range {cat_range['min']}..{cat_range['max']}",
                )
            if (code, name, cid) not in REVIEWED_RANGE_EXCEPTIONS:
                raise ValidationError(
                    "undeclared_range_exception",
                    f"{name} ({code}) in category {cid} is not in REVIEWED_RANGE_EXCEPTIONS",
                )
        elif is_exception:
            raise ValidationError(
                "unnecessary_range_exception",
                f"{name} ({code}) is within category {cid} range but marked range_exception",
            )

        sig_id = row.get("signal_id")
        if cid == "signals" and not sig_id:
            raise ValidationError(
                "missing_signal_ref", f"{name} in signals category lacks signal_id"
            )
        if sig_id:
            if sig_id not in signals_by_id:
                raise ValidationError(
                    "unknown_signal_ref", f"{name}: unknown signal_id {sig_id}"
                )
            if sig_id in referenced_signals:
                raise ValidationError(
                    "duplicate_signal_ref", f"multiple exit codes reference {sig_id}"
                )
            referenced_signals[sig_id] = row
            expected_linux = signals_by_id[sig_id]["shell_presentation_exit_codes"][
                "linux"
            ]
            if code != expected_linux:
                raise ValidationError(
                    "signal_exit_code_mismatch",
                    f"{name} ({code}) != linux 128+N ({expected_linux}) for {sig_id}",
                )

    if set(referenced_signals.keys()) != set(signals_by_id.keys()):
        missing = sorted(set(signals_by_id.keys()) - set(referenced_signals.keys()))
        raise ValidationError(
            "unreferenced_signals", f"signals missing from exit_codes: {missing}"
        )

    # Validate shell_presentation.signal_projections (uniqueness + exact exit_code_name target)
    projections = ec_doc["shell_presentation"]["signal_projections"]
    proj_ids = [p["signal_id"] for p in projections]
    if len(proj_ids) != len(set(proj_ids)):
        raise ValidationError(
            "duplicate_projection_id", "signal_projections contains duplicate signal_id"
        )
    if proj_ids != sorted(proj_ids) or set(proj_ids) != set(signals_by_id.keys()):
        raise ValidationError(
            "projection_inventory_mismatch",
            "signal_projections must match signals sorted by id",
        )
    for proj in projections:
        sid = proj["signal_id"]
        sig = signals_by_id[sid]
        ec_row = referenced_signals[sid]
        if proj["exit_code_name"] != ec_row["name"]:
            raise ValidationError(
                "projection_target_mismatch",
                f"projection for {sid} names {proj['exit_code_name']}, expected {ec_row['name']}",
            )
        if (
            proj["signal_name"] != sig["name"]
            or proj["linux_code"] != sig["shell_presentation_exit_codes"]["linux"]
            or proj["darwin_code"] != sig["shell_presentation_exit_codes"]["darwin"]
            or proj["freebsd_code"] != sig["shell_presentation_exit_codes"]["freebsd"]
        ):
            raise ValidationError(
                "projection_mismatch",
                f"signal projection mismatch for {sid}",
            )

    # Validate BSD sysexits profile (uniqueness, ordering, references, coincidences)
    bsd = ec_doc["bsd_sysexits"]
    bsd_by_code: dict[int, str] = {}
    seen_bsd_names: set[str] = set()
    bsd_code_order = [e["code"] for e in bsd["codes"]]
    if bsd_code_order != sorted(bsd_code_order):
        raise ValidationError(
            "unsorted_bsd_codes", "bsd_sysexits.codes must be sorted by code ascending"
        )
    for entry in bsd["codes"]:
        c = entry["code"]
        n = entry["name"]
        if c in bsd_by_code:
            raise ValidationError("duplicate_bsd_code", f"duplicate BSD code {c}")
        if n in seen_bsd_names:
            raise ValidationError("duplicate_bsd_name", f"duplicate BSD name {n}")
        bsd_by_code[c] = n
        seen_bsd_names.add(n)

    b2f_codes = [r["bsd_code"] for r in bsd["bsd_to_fulmen"]]
    if b2f_codes != sorted(b2f_codes):
        raise ValidationError(
            "unsorted_bsd_mappings",
            "bsd_to_fulmen must be sorted by bsd_code ascending",
        )
    b2f_map: dict[int, int] = {}
    seen_b2f: set[int] = set()
    for row in bsd["bsd_to_fulmen"]:
        bc = row["bsd_code"]
        if bc in seen_b2f:
            raise ValidationError(
                "duplicate_bsd_mapping_source",
                f"duplicate bsd_to_fulmen source {bc}",
            )
        seen_b2f.add(bc)
        if bsd_by_code.get(bc) != row["bsd_name"]:
            raise ValidationError(
                "bsd_unknown_source", f"unknown BSD source {bc}/{row['bsd_name']}"
            )
        if row["disposition"] == "mapped":
            fc = row["fulmen_code"]
            if fc not in ec_by_code or ec_by_code[fc]["name"] != row["fulmen_name"]:
                raise ValidationError(
                    "bsd_missing_target",
                    f"unknown Fulmen target {fc}/{row['fulmen_name']}",
                )
            b2f_map[bc] = fc

    f2b_codes = [r["fulmen_code"] for r in bsd["fulmen_to_bsd"]]
    if f2b_codes != sorted(f2b_codes):
        raise ValidationError(
            "unsorted_bsd_mappings",
            "fulmen_to_bsd must be sorted by fulmen_code ascending",
        )
    f2b_map: dict[int, int] = {}
    seen_f2b: set[int] = set()
    for row in bsd["fulmen_to_bsd"]:
        fc = row["fulmen_code"]
        if fc in seen_f2b:
            raise ValidationError(
                "duplicate_fulmen_mapping_source",
                f"duplicate fulmen_to_bsd source {fc}",
            )
        seen_f2b.add(fc)
        if fc not in ec_by_code or ec_by_code[fc]["name"] != row["fulmen_name"]:
            raise ValidationError(
                "fulmen_unknown_source",
                f"unknown Fulmen source {fc}/{row['fulmen_name']}",
            )
        if row["disposition"] == "mapped":
            bc = row["bsd_code"]
            if bsd_by_code.get(bc) != row["bsd_name"]:
                raise ValidationError(
                    "bsd_missing_target",
                    f"unknown BSD target {bc}/{row['bsd_name']}",
                )
            f2b_map[fc] = bc

    # Verify invertible flags strictly match directional tables
    for row in bsd["bsd_to_fulmen"]:
        if row["disposition"] == "mapped":
            is_inv = f2b_map.get(row["fulmen_code"]) == row["bsd_code"]
            if row["invertible"] != is_inv:
                raise ValidationError(
                    "invertible_mismatch",
                    f"bsd_to_fulmen {row['bsd_code']} invertible flag wrong",
                )
    for row in bsd["fulmen_to_bsd"]:
        if row["disposition"] == "mapped":
            is_inv = b2f_map.get(row["bsd_code"]) == row["fulmen_code"]
            if row["invertible"] != is_inv:
                raise ValidationError(
                    "invertible_mismatch",
                    f"fulmen_to_bsd {row['fulmen_code']} invertible flag wrong",
                )

    # Validate numeric_coincidences inventory, ordering, uniqueness, and references
    coinc = bsd["numeric_coincidences"]
    coinc_codes = [r["code"] for r in coinc]
    if coinc_codes != sorted(coinc_codes):
        raise ValidationError(
            "unsorted_numeric_coincidences",
            "numeric_coincidences must be sorted by code ascending",
        )
    seen_coinc: set[int] = set()
    for row in coinc:
        c = row["code"]
        if c in seen_coinc:
            raise ValidationError(
                "duplicate_numeric_coincidence",
                f"duplicate numeric_coincidence code {c}",
            )
        seen_coinc.add(c)
        if c not in ec_by_code or ec_by_code[c]["name"] != row["fulmen_name"]:
            raise ValidationError(
                "invalid_numeric_coincidence",
                f"coincidence {c}: fulmen_name {row['fulmen_name']} does not match exit_codes",
            )
        if bsd_by_code.get(c) != row["bsd_name"]:
            raise ValidationError(
                "invalid_numeric_coincidence",
                f"coincidence {c}: bsd_name {row['bsd_name']} does not match bsd_sysexits.codes",
            )
        expected_equiv = b2f_map.get(c) == c and f2b_map.get(c) == c
        if row["equivalent"] is not expected_equiv:
            raise ValidationError(
                "invalid_coincidence_equivalence",
                f"coincidence {c}: equivalent={row['equivalent']} contradicts directional tables (expected {expected_equiv})",
            )


EXPECTED_UPSTREAM_PROVENANCE: list[dict[str, Any]] = [
    {
        "repository": "https://github.com/fulmenhq/crucible",
        "ref": "v0.5.1",
        "commit": "9e3c2062f0ea46c0536efdf14d3b5e75fb3f30d8",
        "license": "MIT",
        "paths": [
            "config/library/foundry/exit-codes.yaml",
            "config/library/foundry/signals.yaml",
        ],
    },
    {
        "repository": "https://github.com/fulmenhq/rsfulmen",
        "ref": "pr-46",
        "commit": "da4c005f917f7b893c03abb423dde47f27e555e3",
        "license": "MIT",
        "paths": [
            "schemas/crucible-rs/library/foundry/v1.0.0/exit-codes.schema.json",
            "config/crucible-rs/library/foundry/fixtures/signals/valid/complete.yaml",
        ],
    },
]


def _load_generator_module(gen_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("gen_pc", gen_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ensure_contained_non_symlink(root: Path, rel_path: str) -> Path:
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValidationError("manifest_invalid_path", f"unsafe path {rel_path}")
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValidationError(
                "manifest_symlink_rejected", f"symlink not permitted: {rel_path}"
            )
    resolved = cur.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValidationError("manifest_invalid_path", f"path escapes root: {rel_path}")
    return cur


def validate_manifest(
    manifest: dict[str, Any], family_dir: Path, repo_root: Path
) -> None:
    # Validate generator path containment and digest without executing it.
    gen_name = manifest["generator"]["name"]
    gen_path = ensure_contained_non_symlink(repo_root, gen_name)
    if not gen_path.is_file():
        raise ValidationError(
            "manifest_missing_generator", f"missing generator {gen_path}"
        )
    actual_gen_sha = sha256_bytes(gen_path.read_bytes())
    if actual_gen_sha != manifest["generator"]["sha256"]:
        raise ValidationError(
            "manifest_digest_mismatch",
            f"generator digest mismatch: expected {manifest['generator']['sha256']}, got {actual_gen_sha}",
        )

    if manifest.get("upstream_provenance") != EXPECTED_UPSTREAM_PROVENANCE:
        raise ValidationError(
            "manifest_provenance_mismatch",
            "upstream_provenance does not match expected pinned upstream commits",
        )

    listed_paths: set[str] = set()
    art_paths = [a["path"] for a in manifest["artifacts"]]
    if art_paths != sorted(art_paths):
        raise ValidationError(
            "manifest_unsorted_artifacts", "manifest artifacts must be sorted by path"
        )
    for art in manifest["artifacts"]:
        rel = art["path"]
        if rel in listed_paths:
            raise ValidationError(
                "manifest_duplicate_artifact", f"duplicate artifact {rel}"
            )
        listed_paths.add(rel)
        full = ensure_contained_non_symlink(family_dir, rel)
        if not full.is_file():
            raise ValidationError(
                "manifest_missing_artifact", f"missing artifact {rel}"
            )
        raw = full.read_bytes()
        if len(raw) != art["bytes"]:
            raise ValidationError(
                "manifest_size_mismatch", f"{rel}: size {len(raw)} != {art['bytes']}"
            )
        actual_sha = sha256_bytes(raw)
        if actual_sha != art["sha256"]:
            raise ValidationError("manifest_digest_mismatch", f"{rel}: sha256 mismatch")

    expected_paths = {
        "README.md",
        "contract.json",
        "exit-codes.data.json",
        "exit-codes.schema.json",
        "manifest.schema.json",
        "signals.data.json",
        "signals.schema.json",
        "vector-suite.schema.json",
    }
    for vp in (family_dir / "vectors").glob("*.json"):
        expected_paths.add(f"vectors/{vp.name}")
    for rp in (family_dir / "rejects").glob("*.json"):
        expected_paths.add(f"rejects/{rp.name}")
    if listed_paths != expected_paths:
        raise ValidationError(
            "manifest_inventory_mismatch",
            f"manifest artifacts {sorted(listed_paths)} != expected {sorted(expected_paths)}",
        )


def run_vectors(sig_doc: dict[str, Any], ec_doc: dict[str, Any]) -> int:
    sig_by_token: dict[str, dict[str, Any]] = {}
    sig_by_id: dict[str, dict[str, Any]] = {}
    for s in sig_doc["signals"]:
        sig_by_id[s["id"]] = s
        sig_by_token[s["name"].upper()] = s
        for a in s["aliases"]:
            sig_by_token[a.upper()] = s

    ec_by_code = {r["code"]: r for r in ec_doc["exit_codes"]}
    ec_by_token: dict[str, dict[str, Any]] = {}
    for r in ec_doc["exit_codes"]:
        ec_by_token[r["name"]] = r
        for a in r["aliases"]:
            ec_by_token[a] = r

    bsd_by_code = {r["code"]: r for r in ec_doc["bsd_sysexits"]["codes"]}
    b2f_by_code = {r["bsd_code"]: r for r in ec_doc["bsd_sysexits"]["bsd_to_fulmen"]}
    f2b_by_code = {r["fulmen_code"]: r for r in ec_doc["bsd_sysexits"]["fulmen_to_bsd"]}
    coinc_by_code = {
        r["code"]: r for r in ec_doc["bsd_sysexits"]["numeric_coincidences"]
    }

    count = 0
    for vp in sorted((FAMILY_DIR / "vectors").glob("*.json")):
        suite = json.loads(vp.read_text(encoding="utf-8"))
        for vec in suite["vectors"]:
            count += 1
            op = vec["operation"]
            inp = vec["input"]
            exp = vec["expected"]

            if op == "resolve_signal_name":
                q = inp["query"].strip().upper()
                hit = sig_by_token.get(q)
                actual = (
                    {
                        "ok": True,
                        "id": hit["id"],
                        "name": hit["name"],
                        "sendable": hit["capabilities"]["sendable"],
                        "catchable": hit["capabilities"]["catchable"],
                    }
                    if hit
                    else {"ok": False, "error": "unknown_signal"}
                )
            elif op == "match_signal_names":
                pat = inp["pattern"].strip().upper()
                matches = sorted(
                    s["name"]
                    for s in sig_doc["signals"]
                    if fnmatch.fnmatchcase(s["name"].upper(), pat)
                )
                actual = {"ok": True, "matches": matches}
            elif op == "resolve_signal_number":
                plat = inp["platform"]
                num = inp["number"]
                if plat == "windows":
                    actual = {"ok": False, "error": "unsupported_platform_numbering"}
                elif plat not in ("linux", "darwin", "freebsd"):
                    actual = {"ok": False, "error": "unknown_platform"}
                else:
                    found = next(
                        (
                            s
                            for s in sig_doc["signals"]
                            if s["platform_numbers"][plat] == num
                        ),
                        None,
                    )
                    actual = (
                        {"ok": True, "id": found["id"], "name": found["name"]}
                        if found
                        else {"ok": False, "error": "unknown_signal_number"}
                    )
            elif op == "resolve_windows_mapping":
                sig = sig_by_id[inp["signal_id"]]
                wm = sig["windows_mapping"]
                actual = {
                    "windows_support": sig["platform_support"]["windows"],
                    "is_native": sig["platform_support"]["windows"] == "native",
                    "kind": wm["kind"] if wm else None,
                    "convention": wm.get("convention") if wm else None,
                    "event": wm.get("event") if wm else None,
                    "event_code": wm.get("event_code") if wm else None,
                }
            elif op == "resolve_exit_code":
                hit = (
                    ec_by_token.get(inp["query"])
                    if "query" in inp
                    else ec_by_code.get(inp["code"])
                )
                if hit:
                    actual = {
                        "ok": True,
                        "code": hit["code"],
                        "name": hit["name"],
                        "category": hit["category"],
                    }
                    if "signal_id" in hit:
                        actual["signal_id"] = hit["signal_id"]
                else:
                    actual = {"ok": False, "error": "unknown_exit_code"}
            elif op == "map_bsd_to_fulmen":
                row = b2f_by_code.get(inp["bsd_code"])
                if not row or row["disposition"] == "unmapped":
                    actual = {"disposition": "unmapped"}
                else:
                    actual = {
                        "disposition": "mapped",
                        "fulmen_code": row["fulmen_code"],
                        "fulmen_name": row["fulmen_name"],
                        "quality": row["quality"],
                        "invertible": row["invertible"],
                    }
            elif op == "map_fulmen_to_bsd":
                row = f2b_by_code.get(inp["fulmen_code"])
                if not row or row["disposition"] == "unmapped":
                    actual = {"disposition": "unmapped"}
                else:
                    actual = {
                        "disposition": "mapped",
                        "bsd_code": row["bsd_code"],
                        "bsd_name": row["bsd_name"],
                        "quality": row["quality"],
                        "invertible": row["invertible"],
                    }
            elif op == "compare_profile_code":
                code = inp["code"]
                c_row = coinc_by_code.get(code)
                actual = {
                    "equivalent": bool(c_row["equivalent"]) if c_row else False,
                    "left_name": ec_by_code[code]["name"],
                    "right_name": bsd_by_code[code]["name"],
                }
            elif op == "project_shell_signal_exit":
                sig = sig_by_id[inp["signal_id"]]
                actual = {
                    "lossy": ec_doc["shell_presentation"]["lossy"],
                    "semantics": ec_doc["shell_presentation"]["semantics"],
                    "codes": {
                        p: sig["shell_presentation_exit_codes"][p]
                        for p in inp["platforms"]
                    },
                }
            elif op == "interpret_observed_exit_code":
                plat = inp["platform"]
                code = inp["exit_code"]
                cand = next(
                    (
                        s["id"]
                        for s in sig_doc["signals"]
                        if s["shell_presentation_exit_codes"][plat] == code
                    ),
                    None,
                )
                actual = {
                    "proves_signal_termination": False,
                    "candidate_shell_presentation_signal": cand,
                    "semantics": ec_doc["shell_presentation"]["semantics"],
                }
            else:
                raise AssertionError(f"unsupported vector operation {op}")

            if actual != exp:
                raise AssertionError(
                    f"vector {vec['id']} mismatch:\n  expected: {exp}\n  actual:   {actual}"
                )
    return count


def run_rejects(
    sig_doc: dict[str, Any], ec_doc: dict[str, Any], manifest: dict[str, Any]
) -> int:
    rejects_dir = FAMILY_DIR / "rejects"
    files = sorted(rejects_dir.glob("*.json"))
    if not files:
        raise AssertionError("no reject fixtures found")
    for rf in files:
        spec = json.loads(rf.read_text(encoding="utf-8"))
        target = spec["target"]
        expected_code = spec["expected_error"]
        op = spec["mutation"]

        if target == "vector_schema":
            with tempfile.TemporaryDirectory(prefix="pc-vec-reject-") as tmp:
                bad_vec = Path(tmp) / "bad.vectors.json"
                bad_vec.write_text(
                    json.dumps(
                        {
                            "contract_id": "contract:process-catalog/v0",
                            "suite_id": "bad",
                            "description": "Malformed vector payload reject",
                            "vectors": [
                                {
                                    "id": "bad.unknown-field",
                                    "operation": "resolve_signal_name",
                                    "input": {"query": "SIGTERM", "extra": 1},
                                    "expected": {
                                        "ok": False,
                                        "error": "unknown_signal",
                                    },
                                    "notes": "Unknown field must fail closed.",
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                try:
                    run_goneat_validate(
                        FAMILY_DIR / "vector-suite.schema.json", bad_vec
                    )
                except ValidationError as err:
                    if err.code != expected_code:
                        raise AssertionError(
                            f"reject {rf.name}: expected {expected_code}, got {err.code}"
                        ) from err
                else:
                    raise AssertionError(f"reject {rf.name} was NOT rejected")
            continue

        mutated = json.loads(
            json.dumps(
                {"signals": sig_doc, "exit_codes": ec_doc, "manifest": manifest}[target]
            )
        )
        try:
            if op == "duplicate_signal_id":
                mutated["signals"].insert(
                    1, dict(mutated["signals"][0], name="SIGDUP", aliases=["DUP"])
                )
                validate_signals_semantics(mutated)
            elif op == "duplicate_platform_number":
                mutated["signals"][1]["platform_numbers"]["darwin"] = mutated[
                    "signals"
                ][0]["platform_numbers"]["darwin"]
                validate_signals_semantics(mutated)
            elif op == "duplicate_signal_alias":
                mutated["signals"][1]["aliases"] = list(
                    mutated["signals"][0]["aliases"]
                )
                validate_signals_semantics(mutated)
            elif op == "invalid_windows_mapping":
                mutated["signals"][0]["platform_support"]["windows"] = "mapped"
                mutated["signals"][0]["windows_mapping"] = None
                validate_signals_semantics(mutated)
            elif op == "invalid_windows_event_code":
                mutated["windows_console_events"][0]["code"] = 99
                for s in mutated["signals"]:
                    wm = s.get("windows_mapping")
                    if wm and wm.get("event") == "CTRL_C_EVENT":
                        wm["event_code"] = 99
                validate_signals_semantics(mutated)
            elif op == "catchable_terminate_process":
                for s in mutated["signals"]:
                    if s["id"] == "int":
                        s["windows_mapping"] = {
                            "kind": "terminate_process",
                            "api": "TerminateProcess",
                        }
                validate_signals_semantics(mutated)
            elif op == "duplicate_exit_code":
                mutated["exit_codes"].append(
                    dict(mutated["exit_codes"][0], name="EXIT_DUP")
                )
                mutated["exit_codes"].sort(key=lambda r: r["code"])
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "unknown_signal_ref":
                for r in mutated["exit_codes"]:
                    if r.get("signal_id") == "kill":
                        r["signal_id"] = "bogus"
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "range_violation":
                mutated["exit_codes"][0]["category"] = "security"
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "undeclared_range_exception":
                mutated["exit_codes"][0]["category"] = "security"
                mutated["exit_codes"][0]["range_exception"] = True
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "duplicate_projection_id":
                projs = mutated["shell_presentation"]["signal_projections"]
                projs.insert(1, dict(projs[0]))
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "projection_target_mismatch":
                mutated["shell_presentation"]["signal_projections"][0][
                    "exit_code_name"
                ] = "EXIT_SIGNAL_BOGUS"
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "bsd_missing_target":
                mutated["bsd_sysexits"]["bsd_to_fulmen"][0]["fulmen_code"] = 250
                mutated["bsd_sysexits"]["bsd_to_fulmen"][0]["fulmen_name"] = "EXIT_NOPE"
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "duplicate_bsd_mapping_source":
                mutated["bsd_sysexits"]["bsd_to_fulmen"].append(
                    dict(mutated["bsd_sysexits"]["bsd_to_fulmen"][0])
                )
                mutated["bsd_sysexits"]["bsd_to_fulmen"].sort(
                    key=lambda r: r["bsd_code"]
                )
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "duplicate_bsd_name":
                mutated["bsd_sysexits"]["codes"][1]["name"] = mutated["bsd_sysexits"][
                    "codes"
                ][0]["name"]
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "invalid_numeric_coincidence":
                mutated["bsd_sysexits"]["numeric_coincidences"][0]["bsd_name"] = (
                    "EX_BOGUS"
                )
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "false_coincidence_equivalence":
                mutated["bsd_sysexits"]["numeric_coincidences"][-1]["equivalent"] = True
                validate_exit_codes_semantics(mutated, sig_doc)
            elif op == "wrong_windows_event_pairing":
                for s in mutated["signals"]:
                    if s["id"] == "term":
                        s["windows_mapping"] = {
                            "kind": "console_event",
                            "convention": "fulmen-v1",
                            "event": "CTRL_C_EVENT",
                            "event_code": 0,
                        }
                validate_signals_semantics(mutated)
            elif op == "manifest_digest_mismatch":
                mutated["artifacts"][0]["sha256"] = "sha256:" + ("0" * 64)
                validate_manifest(mutated, FAMILY_DIR, REPO_ROOT)
            elif op == "manifest_provenance_drift":
                mutated["upstream_provenance"][0]["commit"] = "0" * 40
                validate_manifest(mutated, FAMILY_DIR, REPO_ROOT)
            else:
                raise AssertionError(f"unknown reject mutation {op}")
        except ValidationError as err:
            if err.code != expected_code:
                raise AssertionError(
                    f"reject {rf.name}: expected {expected_code}, got {err.code} ({err})"
                ) from err
        else:
            raise AssertionError(
                f"reject {rf.name} was NOT rejected (expected {expected_code})"
            )
    return len(files)


def test_generator_mismatched_ref_refusal(verified_gen_path: Path) -> None:
    mod = _load_generator_module(verified_gen_path)
    try:
        mod.verify_pinned_ref(REPO_ROOT, "HEAD", "0" * 40)
    except ValueError:
        return
    raise AssertionError(
        "generator verify_pinned_ref failed to refuse mismatched commit"
    )


def test_symlink_and_untrusted_generator_controls(
    verified_gen_path: Path, manifest: dict[str, Any]
) -> None:
    mod = _load_generator_module(verified_gen_path)
    with tempfile.TemporaryDirectory(prefix="pc-security-reject-") as tmp:
        tmp_path = Path(tmp)

        # 1) Untrusted (modified) generator must fail digest check without executing.
        sim_repo = tmp_path / "sim-repo"
        (sim_repo / "scripts").mkdir(parents=True)
        marker = tmp_path / "ran.marker"
        bad_gen = sim_repo / "scripts" / "gen-process-catalog.py"
        bad_gen.write_text(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n",
            encoding="utf-8",
        )
        try:
            validate_manifest(manifest, FAMILY_DIR, sim_repo)
        except ValidationError as err:
            if err.code != "manifest_digest_mismatch":
                raise AssertionError(f"unexpected error: {err.code}") from err
        else:
            raise AssertionError("modified generator was not rejected")
        if marker.exists():
            raise AssertionError("modified generator code executed before digest check")

        # 2) Symlinked generator and symlinked output destination (MANIFEST.json) refused.
        outside_sentinel = tmp_path / "sentinel.txt"
        outside_sentinel.write_text("sentinel-untouched", encoding="utf-8")
        sym_repo = tmp_path / "sym-repo"
        (sym_repo / "scripts").mkdir(parents=True)
        sym_gen = sym_repo / "scripts" / "gen-process-catalog.py"
        try:
            sym_gen.symlink_to(bad_gen)
        except OSError:
            return
        try:
            validate_manifest(manifest, FAMILY_DIR, sym_repo)
        except ValidationError as err:
            if err.code != "manifest_symlink_rejected":
                raise AssertionError(f"unexpected symlink error: {err.code}") from err
        else:
            raise AssertionError("symlinked generator was not rejected")
        if marker.exists():
            raise AssertionError("symlinked generator executed before symlink check")

        # 3) Generator write_manifest must refuse symlinked MANIFEST.json without modifying target.
        sim_family = tmp_path / "sim-family"
        shutil.copytree(FAMILY_DIR, sim_family)
        (sim_family / "MANIFEST.json").unlink()
        (sim_family / "MANIFEST.json").symlink_to(outside_sentinel)
        try:
            mod.write_manifest(REPO_ROOT, sim_family)
        except ValueError:
            pass
        else:
            raise AssertionError(
                "generator write_manifest did not refuse symlink destination"
            )
        if outside_sentinel.read_text(encoding="utf-8") != "sentinel-untouched":
            raise AssertionError(
                "generator write_manifest modified external symlink target"
            )


def main() -> int:
    run_goneat_validate(
        FAMILY_DIR / "signals.schema.json", FAMILY_DIR / "signals.data.json"
    )
    run_goneat_validate(
        FAMILY_DIR / "exit-codes.schema.json", FAMILY_DIR / "exit-codes.data.json"
    )
    run_goneat_validate(
        FAMILY_DIR / "manifest.schema.json", FAMILY_DIR / "MANIFEST.json"
    )
    for vp in sorted((FAMILY_DIR / "vectors").glob("*.json")):
        run_goneat_validate(FAMILY_DIR / "vector-suite.schema.json", vp)

    check_rfc8785_file(FAMILY_DIR / "signals.data.json")
    check_rfc8785_file(FAMILY_DIR / "exit-codes.data.json")
    check_rfc8785_file(FAMILY_DIR / "MANIFEST.json")

    sig_doc = json.loads((FAMILY_DIR / "signals.data.json").read_text(encoding="utf-8"))
    ec_doc = json.loads(
        (FAMILY_DIR / "exit-codes.data.json").read_text(encoding="utf-8")
    )
    manifest = json.loads((FAMILY_DIR / "MANIFEST.json").read_text(encoding="utf-8"))

    validate_signals_semantics(sig_doc)
    validate_exit_codes_semantics(ec_doc, sig_doc)
    validate_manifest(manifest, FAMILY_DIR, REPO_ROOT)
    verified_gen_path = ensure_contained_non_symlink(
        REPO_ROOT, manifest["generator"]["name"]
    )
    test_generator_mismatched_ref_refusal(verified_gen_path)
    test_symlink_and_untrusted_generator_controls(verified_gen_path, manifest)

    vec_count = run_vectors(sig_doc, ec_doc)
    rej_count = run_rejects(sig_doc, ec_doc, manifest)
    print(
        f"process-catalog/v0 controls PASS "
        f"(signals={len(sig_doc['signals'])}, exit_codes={len(ec_doc['exit_codes'])}, "
        f"vectors={vec_count}, rejects={rej_count})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

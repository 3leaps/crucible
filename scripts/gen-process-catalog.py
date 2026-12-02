#!/usr/bin/env python3
"""Deterministic generator for schemas/process-catalog/v0/ exports and MANIFEST.json.

Reads pinned upstream fulmenhq/crucible v0.5.1 YAML sources (via --fulmen-crucible-dir
using Ruby's stdlib YAML parser, or pre-converted JSON via --signals-json / --exit-codes-json),
applies the core-vs-overlay field split, emits RFC 8785 canonical JSON exports with a
single trailing LF, and writes MANIFEST.json with SHA-256 digests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

GENERATOR_NAME = "scripts/gen-process-catalog.py"
GENERATOR_VERSION = "0.1.0"
CONTRACT_ID = "contract:process-catalog/v0"
CONTRACT_VERSION = "0.1.0"
CATALOG_VERSION = "0.1.0"

FULMEN_CRUCIBLE_REPO = "https://github.com/fulmenhq/crucible"
FULMEN_CRUCIBLE_REF = "v0.5.1"
FULMEN_CRUCIBLE_COMMIT = "9e3c2062f0ea46c0536efdf14d3b5e75fb3f30d8"

RSFULMEN_REPO = "https://github.com/fulmenhq/rsfulmen"
RSFULMEN_REF = "pr-46"
RSFULMEN_COMMIT = "da4c005f917f7b893c03abb423dde47f27e555e3"

BSD_SYSEXITS_CODES: list[dict[str, Any]] = [
    {"code": 64, "name": "EX_USAGE", "description": "Command line usage error"},
    {"code": 65, "name": "EX_DATAERR", "description": "Data format error"},
    {"code": 66, "name": "EX_NOINPUT", "description": "Cannot open input"},
    {"code": 67, "name": "EX_NOUSER", "description": "Addressee unknown"},
    {"code": 68, "name": "EX_NOHOST", "description": "Host name unknown"},
    {"code": 69, "name": "EX_UNAVAILABLE", "description": "Service unavailable"},
    {"code": 70, "name": "EX_SOFTWARE", "description": "Internal software error"},
    {"code": 71, "name": "EX_OSERR", "description": "System error"},
    {"code": 72, "name": "EX_OSFILE", "description": "Critical OS file missing"},
    {
        "code": 73,
        "name": "EX_CANTCREAT",
        "description": "Cannot create user output file",
    },
    {"code": 74, "name": "EX_IOERR", "description": "Input/output error"},
    {
        "code": 75,
        "name": "EX_TEMPFAIL",
        "description": "Temporary failure; user is invited to retry",
    },
    {"code": 76, "name": "EX_PROTOCOL", "description": "Remote error in protocol"},
    {"code": 77, "name": "EX_NOPERM", "description": "Permission denied"},
    {"code": 78, "name": "EX_CONFIG", "description": "Configuration error"},
]

SIGNAL_EXIT_ALIASES: dict[str, list[str]] = {
    "EXIT_SIGNAL_ALRM": ["EXIT_SIGALRM"],
    "EXIT_SIGNAL_HUP": ["EXIT_SIGHUP"],
    "EXIT_SIGNAL_INT": ["EXIT_SIGINT"],
    "EXIT_SIGNAL_KILL": ["EXIT_SIGKILL"],
    "EXIT_SIGNAL_PIPE": ["EXIT_SIGPIPE"],
    "EXIT_SIGNAL_QUIT": ["EXIT_SIGQUIT"],
    "EXIT_SIGNAL_TERM": ["EXIT_SIGTERM"],
    "EXIT_SIGNAL_USR1": ["EXIT_SIGUSR1"],
    "EXIT_SIGNAL_USR2": ["EXIT_SIGUSR2"],
}

REVIEWED_RANGE_EXCEPTIONS: frozenset[tuple[int, str, str]] = frozenset(
    {(64, "EXIT_USAGE", "usage")}
)


def sha256_bytes(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def canonicalize_rfc8785(repo_root: Path, obj: Any) -> bytes:
    script = repo_root / "scripts" / "rfc8785-canonicalize.py"
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    proc = subprocess.run(
        [sys.executable, str(script)],
        input=raw,
        capture_output=True,
        check=True,
    )
    out = proc.stdout
    if out.endswith(b"\n"):
        out = out.rstrip(b"\n")
    return out + b"\n"


def verify_pinned_ref(repo_dir: Path, ref: str, expected_commit: str) -> str:
    resolved = (
        subprocess.check_output(
            ["git", "-C", str(repo_dir), "rev-parse", f"{ref}^{{commit}}"]
        )
        .decode("utf-8")
        .strip()
    )
    if resolved != expected_commit:
        raise ValueError(
            f"upstream ref {ref!r} resolved to {resolved}, expected pinned commit {expected_commit}"
        )
    return resolved


def load_yaml_from_git(repo_dir: Path, commit: str, rel_path: str) -> dict[str, Any]:
    raw_yaml = subprocess.check_output(
        ["git", "-C", str(repo_dir), "show", f"{commit}:{rel_path}"]
    )
    proc = subprocess.run(
        [
            "ruby",
            "-ryaml",
            "-rjson",
            "-e",
            "puts JSON.generate(YAML.safe_load(STDIN.read))",
        ],
        input=raw_yaml,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout.decode("utf-8"))


def build_signals_export(src: dict[str, Any]) -> dict[str, Any]:
    win_events_map: dict[str, int] = src["os_mappings"]["windows"]
    windows_console_events = [
        {"name": name, "code": code}
        for name, code in sorted(win_events_map.items(), key=lambda kv: (kv[1], kv[0]))
    ]
    support_by_name = {row["signal"]: row for row in src["platform_support"]}

    signals: list[dict[str, Any]] = []
    for row in sorted(src["signals"], key=lambda r: r["id"]):
        sig_id = row["id"]
        sig_name = row["name"]
        short_alias = sig_name.removeprefix("SIG")
        unix_num = int(row["unix_number"])
        overrides = row.get("platform_overrides") or {}
        darwin_num = int(overrides.get("darwin", unix_num))
        freebsd_num = int(overrides.get("freebsd", unix_num))

        sup = support_by_name[sig_name]
        win_sup = sup["windows"]
        win_event = row.get("windows_event")
        if win_sup == "mapped":
            if win_event is not None:
                windows_mapping: dict[str, Any] | None = {
                    "kind": "console_event",
                    "convention": "fulmen-v1",
                    "event": win_event,
                    "event_code": int(win_events_map[win_event]),
                }
            elif sig_id == "kill":
                windows_mapping = {
                    "kind": "terminate_process",
                    "api": "TerminateProcess",
                }
            else:
                raise ValueError(
                    f"signal {sig_id}: mapped windows support without platform target"
                )
        elif win_sup == "unsupported":
            windows_mapping = None
        else:
            raise ValueError(f"signal {sig_id}: unexpected windows support {win_sup!r}")

        entry: dict[str, Any] = {
            "id": sig_id,
            "name": sig_name,
            "aliases": [short_alias],
            "description": row["description"],
            "capabilities": {
                "sendable": True,
                "catchable": sig_id != "kill",
            },
            "platform_numbers": {
                "linux": unix_num,
                "darwin": darwin_num,
                "freebsd": freebsd_num,
            },
            "platform_support": {
                "linux": sup["linux"],
                "darwin": sup["macos"],
                "freebsd": sup["freebsd"],
                "windows": win_sup,
            },
            "windows_mapping": windows_mapping,
            "shell_presentation_exit_codes": {
                "linux": 128 + unix_num,
                "darwin": 128 + darwin_num,
                "freebsd": 128 + freebsd_num,
            },
        }
        if "double_tap_window_seconds" in row and "double_tap_exit_code" in row:
            entry["double_tap_defaults"] = {
                "overridable": True,
                "window_seconds": int(row["double_tap_window_seconds"]),
                "exit_code": int(row["double_tap_exit_code"]),
            }
        signals.append(entry)

    return {
        "contract_id": "contract:process-catalog/v0/signals",
        "catalog_version": CATALOG_VERSION,
        "description": src["description"],
        "array_order": (
            "signals sorted by id ascending; aliases sorted ascending; "
            "windows_console_events sorted by code ascending"
        ),
        "windows_console_events": windows_console_events,
        "signals": signals,
    }


def build_exit_codes_export(
    ec_src: dict[str, Any], signals_export: dict[str, Any]
) -> dict[str, Any]:
    signals_by_id = {s["id"]: s for s in signals_export["signals"]}

    categories: list[dict[str, Any]] = []
    exit_codes: list[dict[str, Any]] = []

    for cat in sorted(ec_src["categories"], key=lambda c: (c["range"]["min"], c["id"])):
        cat_id = cat["id"]
        categories.append(
            {
                "id": cat_id,
                "name": cat["name"],
                "description": cat["description"],
                "range": {
                    "min": int(cat["range"]["min"]),
                    "max": int(cat["range"]["max"]),
                },
            }
        )
        for row in cat["codes"]:
            code = int(row["code"])
            name = row["name"]
            entry: dict[str, Any] = {
                "code": code,
                "name": name,
                "category": cat_id,
                "aliases": sorted(SIGNAL_EXIT_ALIASES.get(name, [])),
                "description": row["description"],
            }
            if code < int(cat["range"]["min"]) or code > int(cat["range"]["max"]):
                if (code, name, cat_id) not in REVIEWED_RANGE_EXCEPTIONS:
                    raise ValueError(
                        f"unreviewed range exception for {name} ({code}) in category {cat_id}"
                    )
                entry["range_exception"] = True

            sig_ref = row.get("signal_catalog")
            if sig_ref:
                sig_id = sig_ref.split("#", 1)[1]
                entry["signal_id"] = sig_id
            elif name == "EXIT_SIGNAL_KILL":
                # Additive correction vs fulmenhq/crucible v0.5.1 (concurred by fulmenhq).
                entry["signal_id"] = "kill"

            exit_codes.append(entry)

    exit_codes.sort(key=lambda r: r["code"])

    signal_projections: list[dict[str, Any]] = []
    for row in exit_codes:
        sig_id = row.get("signal_id")
        if not sig_id:
            continue
        sig = signals_by_id[sig_id]
        signal_projections.append(
            {
                "signal_id": sig_id,
                "signal_name": sig["name"],
                "exit_code_name": row["name"],
                "linux_code": sig["shell_presentation_exit_codes"]["linux"],
                "darwin_code": sig["shell_presentation_exit_codes"]["darwin"],
                "freebsd_code": sig["shell_presentation_exit_codes"]["freebsd"],
            }
        )
    signal_projections.sort(key=lambda r: r["signal_id"])

    bsd_to_fulmen: list[dict[str, Any]] = [
        {
            "bsd_code": 64,
            "bsd_name": "EX_USAGE",
            "disposition": "mapped",
            "fulmen_code": 64,
            "fulmen_name": "EXIT_USAGE",
            "quality": "exact",
            "invertible": True,
            "notes": (
                "Code 64 breaks the usage category range (40-49) but is preserved for "
                "direct BSD sysexits compatibility."
            ),
        },
        {
            "bsd_code": 71,
            "bsd_name": "EX_OSERR",
            "disposition": "mapped",
            "fulmen_code": 33,
            "fulmen_name": "EXIT_RESOURCE_EXHAUSTED",
            "quality": "partial",
            "invertible": False,
            "notes": (
                "BSD EX_OSERR (71) conflicts with Fulmen EXIT_AUTHORIZATION_FAILED (71); "
                "mapped to EXIT_RESOURCE_EXHAUSTED (33) with no inverse."
            ),
            "compatibility_notes": [
                {
                    "implementation": "gofulmen",
                    "legacy_behavior": "MapFromBSD inverted per-row bsd_equivalent and returned unmapped for 71.",
                    "disposition": "Catalog selects rsfulmen/bsd_compatibility table (71 -> 33); gofulmen retains compatibility note.",
                }
            ],
        },
        {
            "bsd_code": 74,
            "bsd_name": "EX_IOERR",
            "disposition": "mapped",
            "fulmen_code": 54,
            "fulmen_name": "EXIT_FILE_WRITE_ERROR",
            "quality": "partial",
            "invertible": False,
            "notes": (
                "BSD EX_IOERR (74) mapped to EXIT_FILE_WRITE_ERROR (54) with no inverse; "
                "read-only failures use EXIT_FILE_READ_ERROR (53)."
            ),
            "compatibility_notes": [
                {
                    "implementation": "gofulmen",
                    "legacy_behavior": "MapFromBSD inverted per-row bsd_equivalent and returned unmapped for 74.",
                    "disposition": "Catalog selects rsfulmen/bsd_compatibility table (74 -> 54); gofulmen retains compatibility note.",
                }
            ],
        },
        {
            "bsd_code": 75,
            "bsd_name": "EX_TEMPFAIL",
            "disposition": "mapped",
            "fulmen_code": 34,
            "fulmen_name": "EXIT_OPERATION_TIMEOUT",
            "quality": "partial",
            "invertible": False,
            "notes": (
                "BSD EX_TEMPFAIL (75) mapped to EXIT_OPERATION_TIMEOUT (34) with no inverse."
            ),
            "compatibility_notes": [
                {
                    "implementation": "gofulmen",
                    "legacy_behavior": "MapFromBSD inverted per-row bsd_equivalent and returned unmapped for 75.",
                    "disposition": "Catalog selects rsfulmen/bsd_compatibility table (75 -> 34); gofulmen retains compatibility note.",
                }
            ],
        },
        {
            "bsd_code": 76,
            "bsd_name": "EX_PROTOCOL",
            "disposition": "unmapped",
            "notes": (
                "EX_PROTOCOL has no BSD-to-Fulmen mapping entry; Fulmen 73 -> BSD 76 "
                "is strictly one-directional."
            ),
            "compatibility_notes": [
                {
                    "implementation": "gofulmen",
                    "legacy_behavior": "MapFromBSD inverted EXIT_CERTIFICATE_INVALID bsd_equivalent and returned 73.",
                    "disposition": "Catalog leaves 76 unmapped in BSD-to-Fulmen direction; gofulmen retains compatibility note.",
                }
            ],
        },
    ]

    fulmen_to_bsd: list[dict[str, Any]] = [
        {
            "fulmen_code": 33,
            "fulmen_name": "EXIT_RESOURCE_EXHAUSTED",
            "disposition": "unmapped",
            "notes": "No inverse of BSD EX_OSERR (71) -> 33.",
        },
        {
            "fulmen_code": 34,
            "fulmen_name": "EXIT_OPERATION_TIMEOUT",
            "disposition": "unmapped",
            "notes": "No inverse of BSD EX_TEMPFAIL (75) -> 34.",
        },
        {
            "fulmen_code": 54,
            "fulmen_name": "EXIT_FILE_WRITE_ERROR",
            "disposition": "unmapped",
            "notes": "No inverse of BSD EX_IOERR (74) -> 54.",
        },
        {
            "fulmen_code": 64,
            "fulmen_name": "EXIT_USAGE",
            "disposition": "mapped",
            "bsd_code": 64,
            "bsd_name": "EX_USAGE",
            "quality": "exact",
            "invertible": True,
            "notes": "Direct bidirectional equivalent with BSD EX_USAGE (64).",
        },
        {
            "fulmen_code": 73,
            "fulmen_name": "EXIT_CERTIFICATE_INVALID",
            "disposition": "mapped",
            "bsd_code": 76,
            "bsd_name": "EX_PROTOCOL",
            "quality": "exact",
            "invertible": False,
            "notes": "One-directional mapping from Fulmen 73 to BSD EX_PROTOCOL (76); 76 is unmapped in reverse.",
        },
        {
            "fulmen_code": 126,
            "fulmen_name": "EXIT_CANNOT_EXECUTE",
            "disposition": "mapped",
            "bsd_code": 77,
            "bsd_name": "EX_NOPERM",
            "quality": "partial",
            "invertible": False,
            "notes": "Partial mapping from POSIX shell cannot-execute (126) to BSD EX_NOPERM (77).",
        },
        {
            "fulmen_code": 127,
            "fulmen_name": "EXIT_NOT_FOUND",
            "disposition": "mapped",
            "bsd_code": 69,
            "bsd_name": "EX_UNAVAILABLE",
            "quality": "partial",
            "invertible": False,
            "notes": "Partial mapping from POSIX shell command-not-found (127) to BSD EX_UNAVAILABLE (69).",
        },
    ]

    numeric_coincidences: list[dict[str, Any]] = [
        {
            "code": 70,
            "fulmen_name": "EXIT_AUTHENTICATION_FAILED",
            "bsd_name": "EX_SOFTWARE",
            "equivalent": False,
            "notes": "Numeric coincidence only: Fulmen 70 is authentication failure; BSD 70 is internal software error.",
        },
        {
            "code": 71,
            "fulmen_name": "EXIT_AUTHORIZATION_FAILED",
            "bsd_name": "EX_OSERR",
            "equivalent": False,
            "notes": "Numeric coincidence only: Fulmen 71 is authorization failure; BSD 71 is OS error (mapped to Fulmen 33).",
        },
        {
            "code": 72,
            "fulmen_name": "EXIT_SECURITY_VIOLATION",
            "bsd_name": "EX_OSFILE",
            "equivalent": False,
            "notes": "Numeric coincidence only: Fulmen 72 is security violation; BSD 72 is missing critical OS file.",
        },
        {
            "code": 73,
            "fulmen_name": "EXIT_CERTIFICATE_INVALID",
            "bsd_name": "EX_CANTCREAT",
            "equivalent": False,
            "notes": "Numeric coincidence only: Fulmen 73 is invalid certificate (maps to BSD 76 EX_PROTOCOL); BSD 73 is cannot create output file.",
        },
    ]

    return {
        "contract_id": "contract:process-catalog/v0/exit-codes",
        "catalog_version": CATALOG_VERSION,
        "description": ec_src["description"],
        "array_order": (
            "categories sorted by range.min ascending; exit_codes sorted by code ascending; "
            "shell_presentation.signal_projections sorted by signal_id ascending; "
            "bsd_sysexits.codes sorted by code ascending; mapping arrays sorted by source code ascending"
        ),
        "categories": categories,
        "exit_codes": exit_codes,
        "shell_presentation": {
            "offset": 128,
            "lossy": True,
            "semantics": "presentation_projection_only",
            "description": (
                "POSIX shell 128 + native_signal_number presentation convention. "
                "Lossy projection only: an observed numeric exit code in 129-255 does not "
                "prove signal termination and must not substitute for observed termination status."
            ),
            "signal_projections": signal_projections,
        },
        "bsd_sysexits": {
            "profile_id": "bsd-sysexits",
            "description": (
                "Opt-in one-directional mapping profile between BSD sysexits.h (64-78) and "
                "the Fulmen exit-code profile. Numeric coincidence does not establish equivalence."
            ),
            "codes": BSD_SYSEXITS_CODES,
            "bsd_to_fulmen": sorted(bsd_to_fulmen, key=lambda r: r["bsd_code"]),
            "fulmen_to_bsd": sorted(fulmen_to_bsd, key=lambda r: r["fulmen_code"]),
            "numeric_coincidences": sorted(
                numeric_coincidences, key=lambda r: r["code"]
            ),
        },
    }


def ensure_contained_non_symlink(root: Path, rel_path: str) -> Path:
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"unsafe relative path: {rel_path}")
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"symlink not permitted: {rel_path}")
    resolved = cur.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError(f"path escapes root: {rel_path}")
    return cur


def write_manifest(repo_root: Path, family_dir: Path) -> None:
    artifact_specs: list[tuple[str, str]] = [
        ("README.md", "docs"),
        ("contract.json", "contract"),
        ("exit-codes.data.json", "data"),
        ("exit-codes.schema.json", "schema"),
        ("manifest.schema.json", "schema"),
        ("signals.data.json", "data"),
        ("signals.schema.json", "schema"),
        ("vector-suite.schema.json", "schema"),
    ]
    vectors_dir = family_dir / "vectors"
    if vectors_dir.is_dir():
        for p in sorted(vectors_dir.glob("*.json")):
            artifact_specs.append((f"vectors/{p.name}", "vectors"))
    rejects_dir = family_dir / "rejects"
    if rejects_dir.is_dir():
        for p in sorted(rejects_dir.glob("*.json")):
            artifact_specs.append((f"rejects/{p.name}", "rejects"))

    artifacts: list[dict[str, Any]] = []
    for rel_path, kind in sorted(artifact_specs, key=lambda item: item[0]):
        full = ensure_contained_non_symlink(family_dir, rel_path)
        if not full.is_file():
            raise FileNotFoundError(f"missing expected artifact: {full}")
        data = full.read_bytes()
        artifacts.append(
            {
                "path": rel_path,
                "kind": kind,
                "sha256": sha256_bytes(data),
                "bytes": len(data),
            }
        )

    gen_path = ensure_contained_non_symlink(repo_root, GENERATOR_NAME)
    gen_bytes = gen_path.read_bytes()
    manifest = {
        "capabilities": ["contract: process-catalog/v0"],
        "contract": {
            "id": CONTRACT_ID,
            "version": CONTRACT_VERSION,
        },
        "canonicalization": {
            "scheme": "rfc8785",
            "trailing_newline": "lf",
            "data_files": ["exit-codes.data.json", "signals.data.json"],
        },
        "generator": {
            "name": GENERATOR_NAME,
            "version": GENERATOR_VERSION,
            "sha256": sha256_bytes(gen_bytes),
        },
        "upstream_provenance": [
            {
                "repository": FULMEN_CRUCIBLE_REPO,
                "ref": FULMEN_CRUCIBLE_REF,
                "commit": FULMEN_CRUCIBLE_COMMIT,
                "license": "MIT",
                "paths": [
                    "config/library/foundry/exit-codes.yaml",
                    "config/library/foundry/signals.yaml",
                ],
            },
            {
                "repository": RSFULMEN_REPO,
                "ref": RSFULMEN_REF,
                "commit": RSFULMEN_COMMIT,
                "license": "MIT",
                "paths": [
                    "schemas/crucible-rs/library/foundry/v1.0.0/exit-codes.schema.json",
                    "config/crucible-rs/library/foundry/fixtures/signals/valid/complete.yaml",
                ],
            },
        ],
        "artifacts": artifacts,
    }
    manifest_out = ensure_contained_non_symlink(family_dir, "MANIFEST.json")
    manifest_out.write_bytes(canonicalize_rfc8785(repo_root, manifest))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fulmen-crucible-dir",
        type=Path,
        help="Path to local fulmenhq/crucible checkout (verifies tag v0.5.1 resolves to pinned commit)",
    )
    parser.add_argument(
        "--refresh-manifest-only",
        action="store_true",
        help="Only recompute MANIFEST.json digests from existing committed artifacts",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    family_dir = repo_root / "schemas" / "process-catalog" / "v0"

    if not args.refresh_manifest_only:
        if not args.fulmen_crucible_dir:
            parser.error(
                "--fulmen-crucible-dir is required unless --refresh-manifest-only is set"
            )
        pinned_commit = verify_pinned_ref(
            args.fulmen_crucible_dir,
            FULMEN_CRUCIBLE_REF,
            FULMEN_CRUCIBLE_COMMIT,
        )
        sig_src = load_yaml_from_git(
            args.fulmen_crucible_dir,
            pinned_commit,
            "config/library/foundry/signals.yaml",
        )
        ec_src = load_yaml_from_git(
            args.fulmen_crucible_dir,
            pinned_commit,
            "config/library/foundry/exit-codes.yaml",
        )
        signals_export = build_signals_export(sig_src)
        exit_codes_export = build_exit_codes_export(ec_src, signals_export)

        signals_out = ensure_contained_non_symlink(family_dir, "signals.data.json")
        exit_codes_out = ensure_contained_non_symlink(
            family_dir, "exit-codes.data.json"
        )
        signals_out.write_bytes(canonicalize_rfc8785(repo_root, signals_export))
        exit_codes_out.write_bytes(canonicalize_rfc8785(repo_root, exit_codes_export))

    write_manifest(repo_root, family_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

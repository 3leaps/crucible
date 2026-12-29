#!/usr/bin/env python3
"""Controls for contract: yaml-jcs-rfc8785/v0 (ADR-0025).

Verifies:
1. Schema conformance of schemas/yaml-jcs-rfc8785/v0/cases.json and rejection
   of every negative fixture in schemas/yaml-jcs-rfc8785/v0/rejects/*.json via
   goneat.
2. Consistency between contract.json, cases.json, ADR-0025, and
   docs/standards/yaml-jcs-rfc8785-projection.md (scheme, parameters, two-stage
   stream/document evaluation, ordered phases, stage-phase-to-refusal-kind
   mapping including invalid_yaml and too_deep in both stages, and exclusion of
   too_large from profile refusals).
3. Byte-exact existence, byte length, and SHA-256 of every fixture under
   schemas/yaml-jcs-rfc8785/v0/inputs/ (including EOF-terminated block scalars,
   CRLF line breaks, UTF-8 BOM, and ill-formed UTF-8 .bin inputs).
4. Complete coverage across all 12 closed refusal kinds, all 5 phases, both
   evaluation stages (including invalid_yaml and too_deep in both stream and
   document stages), and all normative points (YP-01..YP-08 and D1-PRECEDENCE),
   with explicit section derivation references on every case.
5. RFC 8785 JCS canonicalization and SHA-256 digest of every accept case using
   Crucible's reviewed stdlib JCS conformance-oracle witness
   (scripts/rfc8785-canonicalize.py, EPR-0005 / PDR-0006 Rule 2c), plus an
   independent ECMAScript (Node.js V8) RFC 8785 cross-test when node is on PATH.
6. Self-controls proving these checks fail on mutated digests, non-canonical
   JCS strings, altered input bytes, missing refusal kinds, phase drift, or
   stage-membership drift.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "schemas/yaml-jcs-rfc8785/v0"
SCHEMA = BUNDLE / "cases.schema.json"
CONTRACT = BUNDLE / "contract.json"
CASES_PATH = BUNDLE / "cases.json"
INPUTS_DIR = BUNDLE / "inputs"
REJECTS_DIR = BUNDLE / "rejects"
STANDARD = ROOT / "docs/standards/yaml-jcs-rfc8785-projection.md"
ADR = ROOT / "docs/decisions/ADR-0025-yaml-jcs-rfc8785-projection-contract.md"
JCS_SCRIPT = ROOT / "scripts/rfc8785-canonicalize.py"

EXPECTED_STAGES = ["stream", "document"]
EXPECTED_PHASES = ["input", "syntax", "limit", "structure", "resolution"]
EXPECTED_PHASE_MAP = {
    "input": ["invalid_utf8"],
    "syntax": ["invalid_yaml"],
    "limit": ["too_deep"],
    "structure": [
        "empty_stream",
        "multi_document_stream",
        "unsupported_tag",
        "merge_key_rejected",
        "duplicate_key",
    ],
    "resolution": [
        "non_string_key",
        "integer_outside_ijson",
        "non_finite_number",
        "noncharacter",
    ],
}
EXPECTED_STAGE_PHASE_MAP = {
    "stream": {
        "input": ["invalid_utf8"],
        "syntax": ["invalid_yaml"],
        "limit": ["too_deep"],
        "structure": [
            "empty_stream",
            "multi_document_stream",
        ],
    },
    "document": {
        "syntax": ["invalid_yaml"],
        "limit": ["too_deep"],
        "structure": [
            "unsupported_tag",
            "merge_key_rejected",
            "duplicate_key",
        ],
        "resolution": [
            "non_string_key",
            "integer_outside_ijson",
            "non_finite_number",
            "noncharacter",
        ],
    },
}
EXPECTED_POINTS = {
    "YP-01",
    "YP-02",
    "YP-03",
    "YP-04",
    "YP-05",
    "YP-06",
    "YP-07",
    "YP-08",
    "D1-PRECEDENCE",
}

_spec = importlib.util.spec_from_file_location("jcs_oracle", JCS_SCRIPT)
assert _spec is not None and _spec.loader is not None
jcs_oracle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jcs_oracle)


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def parse_strict_json(raw: str, label: str) -> object:
    def no_dups(pairs: list[tuple[str, object]]) -> dict[str, object]:
        out: dict[str, object] = {}
        for k, v in pairs:
            require(k not in out, f"{label}: duplicate JSON member {k!r}")
            out[k] = v
        return out

    return json.loads(raw, object_pairs_hook=no_dups)


def find_goneat() -> str:
    local = ROOT / "bin/goneat"
    local_exe = ROOT / "bin/goneat.exe"
    if local.is_file():
        return str(local)
    if local_exe.is_file():
        return str(local_exe)
    found = shutil.which("goneat")
    require(found is not None, "goneat binary is required")
    return str(found)


def run_goneat_validate(
    goneat: str, data_path: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            goneat,
            "validate",
            "data",
            "--schema-file",
            str(SCHEMA),
            "--data",
            str(data_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def validate_bundle_semantics(contract: dict, doc: dict, base_dir: Path) -> None:
    require(
        contract.get("capability") == "contract: yaml-jcs-rfc8785/v0",
        "contract.json capability mismatch",
    )
    require(
        contract.get("scheme") == "jcs-rfc8785-v0",
        "contract.json scheme must be jcs-rfc8785-v0",
    )
    require(
        contract.get("stages") == EXPECTED_STAGES,
        f"contract.json stages mismatch: {contract.get('stages')!r}",
    )
    require(
        contract.get("phases") == EXPECTED_PHASES,
        f"contract.json phases mismatch: {contract.get('phases')!r}",
    )
    require(
        contract.get("phase_refusal_kinds") == EXPECTED_PHASE_MAP,
        "contract.json phase_refusal_kinds mismatch",
    )
    require(
        contract.get("stage_phase_refusal_kinds") == EXPECTED_STAGE_PHASE_MAP,
        "contract.json stage_phase_refusal_kinds mismatch",
    )

    # Verify union across stages equals phase_refusal_kinds, and invalid_yaml / too_deep appear in both stages.
    stage_map = contract["stage_phase_refusal_kinds"]
    for phase in EXPECTED_PHASES:
        merged: list[str] = []
        for st in EXPECTED_STAGES:
            for k in stage_map.get(st, {}).get(phase, []):
                if k not in merged:
                    merged.append(k)
        require(
            merged == EXPECTED_PHASE_MAP[phase],
            f"stage union for phase {phase!r} ({merged!r}) != {EXPECTED_PHASE_MAP[phase]!r}",
        )
    require(
        "invalid_yaml" in stage_map["stream"]["syntax"]
        and "invalid_yaml" in stage_map["document"]["syntax"],
        "invalid_yaml must appear in syntax phase of both stream and document stages",
    )
    require(
        "too_deep" in stage_map["stream"]["limit"]
        and "too_deep" in stage_map["document"]["limit"],
        "too_deep must appear in limit phase of both stream and document stages",
    )

    flat_kinds = [k for phase in EXPECTED_PHASES for k in EXPECTED_PHASE_MAP[phase]]
    require(
        contract.get("refusal_kinds") == flat_kinds,
        "contract.json refusal_kinds must equal flattened phase order",
    )
    require(
        "too_large" not in contract.get("refusal_kinds", []),
        "too_large must not appear in closed profile refusal_kinds",
    )
    require(
        contract.get("budget_outcomes_reserved") == ["too_large"],
        "contract.json must reserve too_large under budget_outcomes_reserved",
    )
    require(
        contract.get("parameters")
        == {"document_cardinality": "single", "max_depth": 64, "merge_keys": "reject"},
        "contract.json parameters mismatch",
    )

    require(doc.get("scheme") == "jcs-rfc8785-v0", "cases.json scheme mismatch")
    require(doc.get("stages") == EXPECTED_STAGES, "cases.json stages mismatch")
    require(doc.get("phases") == EXPECTED_PHASES, "cases.json phases mismatch")
    require(
        doc.get("parameters") == contract["parameters"],
        "cases.json parameters must match contract.json",
    )

    kind_to_phase = {
        kind: phase for phase, kinds in EXPECTED_PHASE_MAP.items() for kind in kinds
    }
    require(
        len(kind_to_phase) == 12, "expected 12 unique refusal kinds across 5 phases"
    )
    allowed_stage_phase_kinds: set[tuple[str, str, str]] = {
        (stage, phase, kind)
        for stage, pmap in stage_map.items()
        for phase, kinds in pmap.items()
        for kind in kinds
    }

    seen_ids: set[str] = set()
    seen_inputs: set[str] = set()
    seen_refusals: set[str] = set()
    seen_phases: set[str] = set()
    seen_stages: set[str] = set()
    seen_triples: set[tuple[str, str, str]] = set()
    seen_points: set[str] = set()
    accept_count = 0
    refuse_count = 0

    def check_refusal_tuple(cid: str, tup: dict) -> tuple[str, str, str]:
        stage = tup.get("stage")
        phase = tup.get("phase")
        refusal = tup.get("refusal")
        require(stage in EXPECTED_STAGES, f"{cid}: unknown stage {stage!r}")
        require(refusal in kind_to_phase, f"{cid}: unknown refusal kind {refusal!r}")
        require(
            kind_to_phase[refusal] == phase,
            f"{cid}: refusal {refusal!r} mapped to phase {phase!r}, want {kind_to_phase[refusal]!r}",
        )
        triple = (stage, phase, refusal)
        require(
            triple in allowed_stage_phase_kinds,
            f"{cid}: (stage={stage!r}, phase={phase!r}, refusal={refusal!r}) not allowed by stage_phase_refusal_kinds",
        )
        return triple

    for case in doc.get("cases", []):
        cid = case["id"]
        require(cid not in seen_ids, f"duplicate case id: {cid}")
        seen_ids.add(cid)

        rel_input = case["input"]
        require(rel_input not in seen_inputs, f"duplicate input path: {rel_input}")
        seen_inputs.add(rel_input)

        in_path = base_dir / rel_input
        require(in_path.is_file(), f"{cid}: missing input fixture {rel_input}")
        raw_bytes = in_path.read_bytes()
        require(
            len(raw_bytes) == case["input_bytes"],
            f"{cid}: input_bytes {case['input_bytes']} != actual {len(raw_bytes)}",
        )
        actual_in_sha = hashlib.sha256(raw_bytes).hexdigest()
        require(
            actual_in_sha == case["input_sha256"],
            f"{cid}: input_sha256 {case['input_sha256']} != actual {actual_in_sha}",
        )

        require(bool(case.get("derived_from")), f"{cid}: missing derived_from")
        for pt in case.get("points", []):
            seen_points.add(pt)

        expect = case["expect"]
        if expect["outcome"] == "accept":
            accept_count += 1
            canon_str = expect["canonical_utf8"]
            canon_bytes = canon_str.encode("utf-8")
            require(
                len(canon_bytes) == expect["canonical_bytes"],
                f"{cid}: canonical_bytes {expect['canonical_bytes']} != actual {len(canon_bytes)}",
            )
            parsed_val = jcs_oracle.jcs_loads(canon_str, max_depth=128)
            oracle_str = jcs_oracle.jcs_dumps(parsed_val)
            require(
                oracle_str == canon_str,
                f"{cid}: canonical_utf8 is not RFC 8785 canonical ({canon_str!r} != {oracle_str!r})",
            )
            want_digest = f"sha256:{hashlib.sha256(canon_bytes).hexdigest()}"
            require(
                expect["digest"] == want_digest,
                f"{cid}: digest {expect['digest']} != {want_digest}",
            )
        else:
            refuse_count += 1
            if "any_of" in expect:
                require(
                    "stage" not in expect
                    and "phase" not in expect
                    and "refusal" not in expect,
                    f"{cid}: any_of refuse expectation must not carry top-level stage/phase/refusal",
                )
                alts = expect["any_of"]
                require(
                    isinstance(alts, list) and len(alts) >= 2,
                    f"{cid}: any_of must contain >= 2 refusal tuples",
                )
                local_triples: set[tuple[str, str, str]] = set()
                for alt in alts:
                    tr = check_refusal_tuple(cid, alt)
                    require(
                        tr[0] == "document",
                        f"{cid}: multi-outcome any_of is permitted only in Stage 2 (document), got {tr[0]!r}",
                    )
                    require(
                        tr not in local_triples,
                        f"{cid}: duplicate refusal tuple {tr!r} in any_of",
                    )
                    local_triples.add(tr)
                    seen_stages.add(tr[0])
                    seen_phases.add(tr[1])
                    seen_refusals.add(tr[2])
                    seen_triples.add(tr)
            else:
                tr = check_refusal_tuple(cid, expect)
                seen_stages.add(tr[0])
                seen_phases.add(tr[1])
                seen_refusals.add(tr[2])
                seen_triples.add(tr)

    require(accept_count >= 15, f"expected >= 15 accept cases, got {accept_count}")
    require(refuse_count >= 20, f"expected >= 20 refuse cases, got {refuse_count}")
    missing_kinds = set(kind_to_phase) - seen_refusals
    require(
        not missing_kinds, f"missing refusal kind coverage: {sorted(missing_kinds)}"
    )
    missing_phases = set(EXPECTED_PHASES) - seen_phases
    require(not missing_phases, f"missing phase coverage: {sorted(missing_phases)}")
    missing_stages = set(EXPECTED_STAGES) - seen_stages
    require(not missing_stages, f"missing stage coverage: {sorted(missing_stages)}")
    missing_triples = allowed_stage_phase_kinds - seen_triples
    require(
        not missing_triples,
        f"missing (stage, phase, refusal) coverage: {sorted(missing_triples)}",
    )
    missing_points = EXPECTED_POINTS - seen_points
    require(
        not missing_points,
        f"missing normative point coverage: {sorted(missing_points)}",
    )

    actual_files = {
        f"inputs/{p.name}" for p in (base_dir / "inputs").iterdir() if p.is_file()
    }
    orphan_files = actual_files - seen_inputs
    require(not orphan_files, f"unreferenced files in inputs/: {sorted(orphan_files)}")


def cross_test_jcs_oracle_with_node(doc: dict) -> str:
    """Cross-test Crucible's Python JCS oracle against independent V8 ECMAScript."""
    node = shutil.which("node")
    if node is None:
        return "skipped (node not on PATH)"

    accept_cases = [
        {
            "id": c["id"],
            "canonical_utf8": c["expect"]["canonical_utf8"],
            "digest": c["expect"]["digest"],
        }
        for c in doc["cases"]
        if c["expect"]["outcome"] == "accept"
    ]
    js = r"""
const crypto = require("node:crypto");
const cases = JSON.parse(process.argv[1]);

function utf16Compare(a, b) {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) {
    const d = a.charCodeAt(i) - b.charCodeAt(i);
    if (d !== 0) return d;
  }
  return a.length - b.length;
}

function jcsSerialize(v) {
  if (v === null || typeof v === "boolean") return JSON.stringify(v);
  if (typeof v === "number") {
    if (!Number.isFinite(v)) throw new Error("non-finite");
    return Object.is(v, -0) ? "0" : Number.prototype.toString.call(v);
  }
  if (typeof v === "string") return JSON.stringify(v);
  if (Array.isArray(v)) return "[" + v.map(jcsSerialize).join(",") + "]";
  const keys = Object.keys(v).sort(utf16Compare);
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + jcsSerialize(v[k])).join(",") + "}";
}

for (const c of cases) {
  const val = JSON.parse(c.canonical_utf8);
  const got = jcsSerialize(val);
  if (got !== c.canonical_utf8) {
    throw new Error(`${c.id}: V8 JCS mismatch: ${got} !== ${c.canonical_utf8}`);
  }
  const sha = "sha256:" + crypto.createHash("sha256").update(Buffer.from(got, "utf8")).digest("hex");
  if (sha !== c.digest) {
    throw new Error(`${c.id}: V8 digest mismatch: ${sha} !== ${c.digest}`);
  }
}
process.stdout.write(`verified ${cases.length} accept projections`);
"""
    proc = subprocess.run(
        [node, "-e", js, json.dumps(accept_cases)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    require(
        proc.returncode == 0,
        f"independent V8 JCS cross-test failed: {proc.stderr or proc.stdout}",
    )
    return proc.stdout.strip()


def check_byte_exact_critical_inputs() -> None:
    """Confirm critical byte-sensitive fixtures retain exact bytes on disk."""
    eof_block = (INPUTS_DIR / "block-scalar-eof-no-newline.yaml").read_bytes()
    require(
        not eof_block.endswith((b"\n", b"\r")),
        "block-scalar-eof-no-newline.yaml must have no trailing line break",
    )
    keep_eof = (INPUTS_DIR / "block-scalar-keep-spaces-eof.yaml").read_bytes()
    require(
        keep_eof == b"s: |+\n   ",
        f"block-scalar-keep-spaces-eof.yaml unexpected bytes: {keep_eof!r}",
    )
    crlf_case = (INPUTS_DIR / "linebreaks-crlf-and-nonbreaks.yaml").read_bytes()
    require(
        b"\r\n" in crlf_case,
        "linebreaks-crlf-and-nonbreaks.yaml must preserve CRLF bytes",
    )
    bom_case = (INPUTS_DIR / "utf8-bom-accepted.yaml").read_bytes()
    require(
        bom_case.startswith(b"\xef\xbb\xbf"),
        "utf8-bom-accepted.yaml must start with UTF-8 BOM EF BB BF",
    )
    bad_utf8 = (INPUTS_DIR / "invalid-utf8-refused.bin").read_bytes()
    try:
        bad_utf8.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        pass
    else:
        raise AssertionError("invalid-utf8-refused.bin unexpectedly decoded as UTF-8")


def check_docs_cross_references(contract: dict) -> None:
    require(STANDARD.is_file(), "missing docs/standards/yaml-jcs-rfc8785-projection.md")
    require(
        ADR.is_file(),
        "missing docs/decisions/ADR-0025-yaml-jcs-rfc8785-projection-contract.md",
    )
    std_text = STANDARD.read_text(encoding="utf-8")
    adr_text = ADR.read_text(encoding="utf-8")
    for kind in contract["refusal_kinds"]:
        require(
            f"`{kind}`" in std_text and f"`{kind}`" in adr_text,
            f"refusal kind {kind!r} missing from standard or ADR-0025",
        )
    for stage in EXPECTED_STAGES:
        require(
            f"`{stage}`" in std_text and f"`{stage}`" in adr_text,
            f"stage {stage!r} missing from standard or ADR-0025",
        )
    for point in sorted(EXPECTED_POINTS - {"D1-PRECEDENCE"}):
        require(
            f"`{point}`" in std_text,
            f"normative point {point!r} missing from standard",
        )
    for decision in ("D1", "D2", "D3", "D4", "D5", "D6"):
        require(
            f"`{decision}`" in adr_text,
            f"decision {decision} missing from ADR-0025",
        )


def run_self_controls(contract: dict, doc: dict) -> int:
    """Prove semantic validator rejects corrupted bundles."""
    mutations = []

    # 1. Non-canonical JCS output string (whitespace / unsorted keys).
    m1 = copy.deepcopy(doc)
    for c in m1["cases"]:
        if c["expect"]["outcome"] == "accept" and c["expect"][
            "canonical_utf8"
        ].startswith("{"):
            c["expect"]["canonical_utf8"] = "{ " + c["expect"]["canonical_utf8"][1:]
            c["expect"]["canonical_bytes"] = len(
                c["expect"]["canonical_utf8"].encode("utf-8")
            )
            c["expect"]["digest"] = (
                "sha256:"
                + hashlib.sha256(
                    c["expect"]["canonical_utf8"].encode("utf-8")
                ).hexdigest()
            )
            break
    mutations.append(("non-canonical-jcs", contract, m1))

    # 2. Tampered digest on an accept case.
    m2 = copy.deepcopy(doc)
    for c in m2["cases"]:
        if c["expect"]["outcome"] == "accept":
            c["expect"]["digest"] = "sha256:" + ("0" * 64)
            break
    mutations.append(("tampered-digest", contract, m2))

    # 3. Tampered input_sha256.
    m3 = copy.deepcopy(doc)
    m3["cases"][0]["input_sha256"] = "f" * 64
    mutations.append(("tampered-input-sha256", contract, m3))

    # 4. Wrong phase mapping for a refusal kind.
    m4 = copy.deepcopy(doc)
    for c in m4["cases"]:
        if c["expect"]["outcome"] == "refuse" and "phase" in c["expect"]:
            c["expect"]["phase"] = (
                "resolution" if c["expect"]["phase"] != "resolution" else "structure"
            )
            break
    mutations.append(("wrong-refusal-phase", contract, m4))

    # 5. Wrong stage mapping (Stage 1 multi_document_stream tagged as Stage 2 document).
    m5 = copy.deepcopy(doc)
    for c in m5["cases"]:
        if (
            c["expect"]["outcome"] == "refuse"
            and c["expect"].get("refusal") == "multi_document_stream"
        ):
            c["expect"]["stage"] = "document"
            break
    mutations.append(("wrong-refusal-stage", contract, m5))

    # 6. Stage 1 refusal injected into Stage 2 any_of.
    m6 = copy.deepcopy(doc)
    for c in m6["cases"]:
        if c["expect"]["outcome"] == "refuse" and "any_of" in c["expect"]:
            c["expect"]["any_of"][0] = {
                "stage": "stream",
                "phase": "structure",
                "refusal": "multi_document_stream",
            }
            break
    mutations.append(("stage1-inside-any-of", contract, m6))

    # 7. Dropped refusal-kind coverage (remove empty_stream cases).
    m7 = copy.deepcopy(doc)
    m7["cases"] = [
        c
        for c in m7["cases"]
        if not (
            c["expect"]["outcome"] == "refuse"
            and c["expect"].get("refusal") == "empty_stream"
        )
    ]
    mutations.append(("missing-refusal-kind", contract, m7))

    # 8. Inject reserved budget outcome too_large into profile refusal_kinds.
    c8 = copy.deepcopy(contract)
    c8["refusal_kinds"].append("too_large")
    mutations.append(("too-large-in-refusal-kinds", c8, doc))

    for label, c_mut, d_mut in mutations:
        try:
            validate_bundle_semantics(c_mut, d_mut, BUNDLE)
        except AssertionError:
            continue
        raise AssertionError(f"self-control {label!r} unexpectedly passed")

    return len(mutations)


def main() -> int:
    goneat = find_goneat()
    contract = parse_strict_json(
        CONTRACT.read_text(encoding="utf-8"),
        "schemas/yaml-jcs-rfc8785/v0/contract.json",
    )
    doc = parse_strict_json(
        CASES_PATH.read_text(encoding="utf-8"), "schemas/yaml-jcs-rfc8785/v0/cases.json"
    )
    assert isinstance(contract, dict) and isinstance(doc, dict)

    pos = run_goneat_validate(goneat, CASES_PATH)
    require(
        pos.returncode == 0,
        f"cases.json failed goneat schema validation:\n{pos.stdout}\n{pos.stderr}",
    )

    reject_files = sorted(REJECTS_DIR.glob("*.json"))
    require(len(reject_files) >= 6, "expected at least 6 schema reject fixtures")
    for rf in reject_files:
        parse_strict_json(rf.read_text(encoding="utf-8"), rf.name)
        neg = run_goneat_validate(goneat, rf)
        require(
            neg.returncode != 0,
            f"reject fixture {rf.name} unexpectedly passed cases.schema.json",
        )

    validate_bundle_semantics(contract, doc, BUNDLE)
    check_byte_exact_critical_inputs()
    check_docs_cross_references(contract)
    v8_status = cross_test_jcs_oracle_with_node(doc)
    self_controls = run_self_controls(contract, doc)

    print(
        f"[ok] yaml-jcs-rfc8785/v0 controls passed: "
        f"{len(doc['cases'])} cases, {len(reject_files)} schema rejects, "
        f"{self_controls} self-controls, V8 cross-test: {v8_status}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

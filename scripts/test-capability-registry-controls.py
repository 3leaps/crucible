#!/usr/bin/env python3
"""Controls for contract: capability-registry/v0 and scripts/capability-check.py."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "schemas/capability-registry/v0"
REG_SCHEMA = BUNDLE / "registry.schema.json"
REPO_CAP_SCHEMA = BUNDLE / "repo-capabilities.schema.json"
REGISTRY_YAML = ROOT / "config/capabilities/registry.yaml"
CATALOG_MD = ROOT / "docs/catalog/capabilities.md"
EPR_DOC = ROOT / "docs/decisions/EPR-0006-capability-reuse-and-explicit-exceptions.md"
CHECKER_SCRIPT = ROOT / "scripts/capability-check.py"
JCS_SCRIPT = ROOT / "scripts/rfc8785-canonicalize.py"

_spec = importlib.util.spec_from_file_location("cap_check", CHECKER_SCRIPT)
assert _spec is not None and _spec.loader is not None
cap_check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cap_check
_spec.loader.exec_module(cap_check)


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def find_goneat() -> str:
    for candidate in (ROOT / "bin/goneat", ROOT / "bin/goneat.exe"):
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("goneat")
    require(found is not None, "goneat binary is required")
    return str(found)


def goneat_validate(
    goneat: str, schema: Path, data: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            goneat,
            "validate",
            "data",
            "--schema-file",
            str(schema),
            "--data",
            str(data),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def run_checker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER_SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def synthetic_foundation_registry() -> dict:
    """JSON-compatible registry mirror so R1-R4 controls run even on Windows without yq/yamlprims."""
    return {
        "capabilities": ["contract: capability-registry/v0"],
        "registry_kind": "foundation",
        "entries": [
            {
                "id": "canonical-json/rfc8785",
                "summary": "RFC 8785 JSON Canonicalization Scheme (JCS) bytes and digests",
                "aliases": ["jcs", "canonical-json", "rfc-8785"],
                "standards": ["RFC 8785", "RFC 7493"],
                "do_not_reinvent": "Do not implement custom sorted-key JSON encoders in library or product code.",
                "provider": {"repo": "3leaps/canonprims", "class": "prims"},
                "implementations": [
                    {
                        "language": "go",
                        "package": "github.com/3leaps/canonprims/canon",
                        "availability": "shipped",
                        "cgo": False,
                        "min_version": "v0.2.0",
                    },
                    {
                        "language": "rust",
                        "package": "canonprims-json",
                        "availability": "shipped",
                        "min_version": "0.2.0",
                    },
                    {
                        "language": "python",
                        "package": "canonprims",
                        "availability": "shipped",
                        "min_version": "0.2.0",
                    },
                    {
                        "language": "typescript",
                        "package": "@3leaps/canonprims",
                        "availability": "shipped",
                        "min_version": "0.2.0",
                    },
                ],
                "replaces": [
                    {"ecosystem": "cargo", "name": "serde_jcs"},
                    {"ecosystem": "npm", "name": "canonicalize"},
                    {"ecosystem": "pypi", "name": "rfc8785"},
                ],
                "signals": {
                    "references": ["RFC 8785", "JSON Canonicalization Scheme"],
                    "identifiers": ["canonicalize_jcs", "encode_jcs"],
                },
            },
            {
                "id": "yaml-canonical-cli/jcs-rfc8785",
                "summary": "Command-line RFC 8785 canonical bytes and SHA-256 digests over YAML 1.2.2 Core inputs",
                "aliases": ["canondocs", "yaml-jcs-cli"],
                "standards": ["RFC 8785", "YAML 1.2.2 Core Schema"],
                "do_not_reinvent": "Do not build bespoke shell canonicalization pipelines when canondocs provides verified JCS output.",
                "provider": {"repo": "3leaps/canondocs", "class": "bolt"},
                "implementations": [
                    {
                        "language": "cli",
                        "package": "canondocs",
                        "availability": "cli-only",
                        "min_version": "v0.2.0",
                    }
                ],
                "replaces": [],
                "signals": {"references": ["jcs-rfc8785-v0"], "identifiers": []},
            },
        ],
        "contract_requirements": {
            "approval-decision/v0": ["canonical-json/rfc8785"],
            "action-grant/v0": ["canonical-json/rfc8785"],
            "service-job/v0": ["canonical-json/rfc8785"],
        },
    }


def write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_schemas_and_rejects(goneat: str) -> int:
    res = goneat_validate(goneat, REG_SCHEMA, REGISTRY_YAML)
    require(
        res.returncode == 0,
        f"config/capabilities/registry.yaml failed schema validation:\n{res.stdout}\n{res.stderr}",
    )

    pos_overlay = BUNDLE / "examples/overlay-registry.example.json"
    pos_repo_cap = BUNDLE / "examples/repo-capabilities.example.json"
    require(
        goneat_validate(goneat, REG_SCHEMA, pos_overlay).returncode == 0,
        "overlay-registry.example.json failed registry.schema.json",
    )
    require(
        goneat_validate(goneat, REPO_CAP_SCHEMA, pos_repo_cap).returncode == 0,
        "repo-capabilities.example.json failed repo-capabilities.schema.json",
    )

    rejects_checked = 0
    for rfile in sorted((BUNDLE / "rejects").glob("registry-*.json")):
        neg = goneat_validate(goneat, REG_SCHEMA, rfile)
        require(
            neg.returncode != 0,
            f"registry reject {rfile.name} unexpectedly passed registry.schema.json",
        )
        rejects_checked += 1

    for rfile in sorted((BUNDLE / "rejects").glob("repo-cap-*.json")):
        neg = goneat_validate(goneat, REPO_CAP_SCHEMA, rfile)
        require(
            neg.returncode != 0,
            f"repo-capabilities reject {rfile.name} unexpectedly passed repo-capabilities.schema.json",
        )
        rejects_checked += 1

    require(
        rejects_checked >= 5,
        f"expected >= 5 reject fixtures, checked {rejects_checked}",
    )
    return rejects_checked


def test_checker_red_and_green_fixtures() -> int:
    cases_run = 0
    with tempfile.TemporaryDirectory(prefix="cap-check-") as tmp:
        root = Path(tmp)
        reg_json = root / "registry.json"
        write_file(reg_json, json.dumps(synthetic_foundation_registry(), indent=2))

        # --- Red 1: Contract pin + Go & Rust empty deps + leaf: false + NO capabilities block ---
        r1_dir = root / "red1-no-decl"
        write_file(
            r1_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "profile": "B",
                    "profile_status": "bootstrapping",
                    "leaf": False,
                    "bindings": {
                        "go": "experimental",
                        "rust": "experimental",
                        "python": "planned",
                        "typescript": "planned",
                    },
                }
            ),
        )
        write_file(
            r1_dir / "contract/PIN.md",
            "Pinned contracts: approval-decision/v0 and action-grant/v0 at v0.2.25.\n",
        )
        write_file(
            r1_dir / "go.mod", "module github.com/example/sampleprims\n\ngo 1.24\n"
        )
        write_file(r1_dir / "verify.go", "package sampleprims\n")
        write_file(
            r1_dir / "Cargo.toml",
            '[package]\nname = "sampleprims"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n',
        )
        write_file(r1_dir / "src/lib.rs", "pub fn verify() {}\n")

        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r1_dir), "--format", "json"
        )
        require(
            p.returncode == 1, f"Red 1 expected exit 1, got {p.returncode}: {p.stderr}"
        )
        rep = json.loads(p.stdout)
        rules = {(f["rule"], f.get("tree")) for f in rep["findings"]}
        require(
            ("R1", "go") in rules, f"Red 1 must flag R1 on go tree: {rep['findings']}"
        )
        require(
            ("R1", "rust") in rules,
            f"Red 1 must flag R1 on rust tree: {rep['findings']}",
        )
        require(
            ("R3", None) in rules,
            f"Red 1 must flag R3 leaf: false mismatch: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 2: Provider present & imported in Go tree, absent in Rust tree ---
        r2_dir = root / "red2-partial-tree"
        write_file(
            r2_dir / "contract/PIN.md",
            "Implements action-grant/v0.\n",
        )
        write_file(
            r2_dir / "go.mod",
            "module github.com/example/partialprims\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            r2_dir / "go.sum",
            "github.com/3leaps/canonprims v0.2.1 h1:synthetic=\n",
        )
        write_file(
            r2_dir / "verify.go",
            'package partialprims\n\nimport "github.com/3leaps/canonprims/canon"\n\nvar _ = canon.JCS\n',
        )
        write_file(
            r2_dir / "Cargo.toml",
            '[package]\nname = "partialprims"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n',
        )
        write_file(r2_dir / "src/lib.rs", "pub fn verify() {}\n")

        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r2_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 2 expected exit 1")
        rep = json.loads(p.stdout)
        r1_trees = {f["tree"] for f in rep["findings"] if f["rule"] == "R1"}
        require(
            r1_trees == {"rust"}, f"Red 2 must flag R1 on rust only, got {r1_trees}"
        )
        cases_run += 1

        # --- Red 3: Cargo [workspace.dependencies] present, no workspace member uses it ---
        r3_dir = root / "red3-unused-workspace-dep"
        write_file(r3_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r3_dir / "Cargo.toml",
            '[workspace]\nmembers = ["crates/core"]\nresolver = "2"\n\n'
            '[workspace.dependencies]\ncanonprims-json = "0.2.1"\n',
        )
        write_file(
            r3_dir / "crates/core/Cargo.toml",
            '[package]\nname = "core-member"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n',
        )
        write_file(r3_dir / "crates/core/src/lib.rs", "pub fn run() {}\n")

        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r3_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 3 expected exit 1")
        rep = json.loads(p.stdout)
        require(
            any(
                f["rule"] == "R1"
                and "no workspace member crate depends on it" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 3 must distinguish unused workspace dependency: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 4: go.mod require present, but only imported in *_test.go (not runtime .go) ---
        r4_dir = root / "red4-test-only-go-import"
        write_file(r4_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r4_dir / "go.mod",
            "module github.com/example/unusedgo\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(r4_dir / "main.go", "package unusedgo\n\nfunc Verify() {}\n")
        write_file(
            r4_dir / "main_test.go",
            'package unusedgo\n\nimport "github.com/3leaps/canonprims/canon"\n\nvar _ = canon.JCS\n',
        )

        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r4_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 4 expected exit 1 on test-only Go import")
        rep = json.loads(p.stdout)
        require(
            any(
                f["rule"] == "R1" and "imported only in *_test.go" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 4 must reject test-only Go import for runtime obligation: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 5: Cargo.lock resolved version older than min_version + R2 role-scoped waiver ---
        r5_dir = root / "red5-lock-and-replaces-role"
        write_file(r5_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(r5_dir / "docs/decisions/DDR-0001-test.md", "# Test only\n")
        write_file(
            r5_dir / "Cargo.toml",
            '[package]\nname = "oldlock"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ncanonprims-json = ">=0.1.0"\nserde_jcs = "0.1.0"\n',
        )
        write_file(
            r5_dir / "Cargo.lock",
            'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.1.9"\n',
        )
        write_file(
            r5_dir / "src/lib.rs",
            "pub fn f() { let _ = canonprims_json::canonicalize; }\n",
        )
        write_file(
            r5_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "leaf": False,
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "rust",
                                "role": "test",
                                "exception": {
                                    "kind": "deliberate_independence",
                                    "record": "docs/decisions/DDR-0001-test.md",
                                    "reason": "Test-only exception must NOT waive a runtime replaced dependency.",
                                },
                            }
                        ]
                    },
                }
            ),
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r5_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 5 expected exit 1")
        rep = json.loads(p.stdout)
        require(
            any(
                f["rule"] == "R1" and "Cargo.lock resolved version" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 5 must check Cargo.lock resolved version separately: {rep['findings']}",
        )
        require(
            any(
                f["rule"] == "R2" and f.get("package") == "serde_jcs"
                for f in rep["findings"]
            ),
            f"Red 5 non-runtime exception must NOT waive runtime R2 replaced package: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 6: Unknown exception.kind and explicit null contract_pins.record ---
        r6_dir = root / "red6-bad-exception-and-null-record"
        write_file(
            r6_dir / "contract/PIN.md",
            "Implements action-grant/v0 and service-job/v0.\n",
        )
        write_file(r6_dir / "docs/decisions/DDR-0001-present.md", "# Present\n")
        write_file(
            r6_dir / "go.mod",
            "module github.com/example/badexc\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            r6_dir / "go.sum",
            "github.com/3leaps/canonprims v0.2.1 h1:synthetic=\n",
        )
        write_file(
            r6_dir / "verify.go",
            'package badexc\nimport "github.com/3leaps/canonprims/canon"\nvar _ = canon.JCS\n',
        )
        write_file(
            r6_dir / "Cargo.toml",
            '[package]\nname = "badexc"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\n',
        )
        write_file(r6_dir / "src/lib.rs", "pub fn x() {}\n")
        write_file(
            r6_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "leaf": True,
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "rust",
                                "role": "runtime",
                                "exception": {
                                    "kind": "too_hard_to_import",
                                    "record": "docs/decisions/DDR-0001-present.md",
                                    "reason": "Unknown exception kind must fail R3 and must NOT waive R1.",
                                },
                            }
                        ],
                        "contract_pins": [
                            {
                                "contract": "service-job/v0",
                                "role": "fixtures_only",
                                "record": None,
                                "reason": "Explicit null record violates schema and must fail R3 without waiving R1.",
                            }
                        ],
                    },
                }
            ),
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r6_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 6 expected exit 1")
        rep = json.loads(p.stdout)
        require(
            any(
                f["rule"] == "R3" and "exception.kind" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 6 must reject unknown exception.kind: {rep['findings']}",
        )
        require(
            any(
                f["rule"] == "R3"
                and f.get("contract") == "service-job/v0"
                and "record" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 6 must reject explicit null contract_pins.record: {rep['findings']}",
        )
        require(
            any(
                f["rule"] == "R1"
                and f.get("contract") == "service-job/v0"
                and f.get("tree") == "rust"
                for f in rep["findings"]
            ),
            f"Red 6 invalid null-record fixtures_only pin must not waive R1: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 7: Historical go.sum entry & Cargo prerelease / incompatible Cargo.lock ---
        r7_dir = root / "red7-historical-sum-and-cargo-prerelease-lock"
        write_file(r7_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r7_dir / "go.mod",
            "module github.com/example/histsum\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.1.0\n",
        )
        write_file(
            r7_dir / "go.sum",
            "github.com/3leaps/canonprims v0.1.0 h1:old=\n"
            "github.com/3leaps/canonprims v0.2.1 h1:historical=\n",
        )
        write_file(
            r7_dir / "verify.go",
            'package histsum\nimport "github.com/3leaps/canonprims/canon"\nvar _ = canon.JCS\n',
        )
        write_file(
            r7_dir / "Cargo.toml",
            '[package]\nname = "prereleaselock"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ncanonprims-json = "=0.2.1"\n',
        )
        write_file(
            r7_dir / "Cargo.lock",
            'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.2.1-beta.1"\n',
        )
        write_file(
            r7_dir / "src/lib.rs",
            "pub fn f() { let _ = canonprims_json::canonicalize; }\n",
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r7_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 7 expected exit 1")
        rep = json.loads(p.stdout)
        require(
            any(
                f["rule"] == "R1"
                and f.get("tree") == "go"
                and "older than registry minimum" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 7 must reject historical go.sum masking old go.mod version: {rep['findings']}",
        )
        require(
            any(
                f["rule"] == "R1"
                and f.get("tree") == "rust"
                and "do not satisfy Cargo.toml requirement" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 7 must reject Cargo.lock prerelease 0.2.1-beta.1 against =0.2.1: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 8: Non-code decoys across Go raw string, Rust array-return cfg(test), Python docstring/CLI string, TS regex/string, and CLI comment ---
        r8_dir = root / "red8-non-code-decoys"
        write_file(r8_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r8_dir / "Makefile",
            "# canondocs jcs --from yaml config.yaml\n"
            "X := $(shell echo '$$(canondocs jcs input.json)')\n"
            "check:\n"
            "\t@echo canondocs\n"
            "\t@echo '$(canondocs jcs input.json)'\n"
            "\t@echo '`canondocs jcs input.json`'\n",
        )
        write_file(
            r8_dir / "scripts/print_note.sh",
            "#!/bin/sh\n"
            "echo '$(canondocs jcs input.json)'\n"
            "echo '`canondocs jcs input.json`'\n"
            "echo \\$(canondocs jcs input.json)\n"
            "echo '\n$(canondocs jcs input.json)\n'\n",
        )
        write_file(
            r8_dir / ".github/workflows/ci.yml",
            "name: canondocs\njobs:\n  lint:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - name: canondocs note\n        run: echo canondocs\n"
            "      - name: folded print\n        run: >\n          echo\n          canondocs\n"
            "      - run: >2-\n          echo\n          canondocs jcs input.json\n",
        )
        write_file(
            r8_dir / "scripts/note.py",
            "import logging\nimport os\nimport subprocess\n"
            'NOTE = "please run canondocs later"\n'
            'logging.info("please run canondocs later")\n'
            'os.system("echo canondocs")\n'
            'subprocess.run(["echo", "canondocs"])\n',
        )
        write_file(
            r8_dir / "go.mod",
            "module github.com/example/godecoy\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            r8_dir / "decoy.go",
            'package godecoy\n\nconst raw = `\nimport "github.com/3leaps/canonprims/canon"\n`\n',
        )
        write_file(
            r8_dir / "Cargo.toml",
            '[package]\nname = "decoy"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ncanonprims-json = "0.2.1"\n',
        )
        write_file(
            r8_dir / "src/lib.rs",
            "/* canonprims_json::canonicalize(b) */\n"
            "pub fn decoy() -> &'static str {\n"
            "    let canonprims_json = 42;\n"
            "    let _ = canonprims_json;\n"
            '    "canonprims_json::canonicalize"\n'
            "}\n"
            "#[cfg(test)]\n"
            "fn helper() -> Array<{ 1 }> {\n"
            "    let _ = canonprims_json::canonicalize;\n"
            "    todo!()\n"
            "}\n",
        )
        write_file(
            r8_dir / "pyproject.toml",
            '[project]\nname = "pydecoy"\nversion = "0.1.0"\ndependencies = ["canonprims>=0.2.1"]\n',
        )
        write_file(
            r8_dir / "src/pydecoy/__init__.py",
            '"""\nimport canonprims\n"""\nVALUE = 1\n',
        )
        write_file(
            r8_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/tsdecoy",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "0.2.1"},
                }
            ),
        )
        write_file(
            r8_dir / "src/index.ts",
            'export {}\n/import "@3leaps\\/canonprims"/.test("x");\n'
            'function foo(){}\nfoo()\n/import "@3leaps\\/canonprims"/;\n'
            'foo()\n/require("@3leaps\\/canonprims")/.test("x");\n'
            'if (1) /import "@3leaps\\/canonprims"/.test("x");\n'
            'if (1) {} else /import "@3leaps\\/canonprims"/.test("x");\n'
            'do /import "@3leaps\\/canonprims"/.test("x"); while (0);\n'
            "export const decoy = 'from \"@3leaps/canonprims\"';\n"
            'export const re1 = /import "@3leaps\\/canonprims"/;\n'
            'export const re2 = /require("@3leaps\\/canonprims")/;\n'
            'export default /import "@3leaps\\/canonprims"/;\n'
            'import type { CanonOptions } from "@3leaps/canonprims";\n'
            'import { type CanonInput, type CanonResult as CR } from "@3leaps/canonprims";\n'
            'export type { CanonOptions as CO } from "@3leaps/canonprims";\n'
            'type T1 = import("@3leaps/canonprims").CanonOptions;\n'
            'type T2 = import("@3leaps/canonprims");\n'
            'type T3 = typeof import("@3leaps/canonprims");\n'
            'type T4 = import("@3leaps/canonprims")["CanonOptions"];\n'
            'type T5 = import("@3leaps/canonprims")?.CanonOptions;\n'
            'let annotOnly: typeof import("@3leaps/canonprims") | undefined;\n'
            'const castOnly = ({} as unknown) as import("@3leaps/canonprims");\n'
            'export function genFn<T = typeof import("@3leaps/canonprims")>() { return 1; }\n'
            'export class GenCls<T = typeof import("@3leaps/canonprims")> {\n'
            '  m<U = typeof import("@3leaps/canonprims")>() { return 1; }\n'
            "}\n"
            'export const genArrow = <T = typeof import("@3leaps/canonprims")>() => 1;\n'
            "export const _unused = [annotOnly, castOnly];\n",
        )
        write_file(
            r8_dir / "src/view.tsx",
            'export const view = <div>require("@3leaps/canonprims")</div>;\n'
            'export const view2 = <>import("@3leaps/canonprims")</>;\n',
        )
        write_file(
            r8_dir / "src/broken_regex_decoy.ts",
            'export {}\n/import("@3leaps/canonprims")\n',
        )
        write_file(
            r8_dir / "src/broken_asi_regex_decoy.ts",
            'function foo(){}\nfoo()\n/import("@3leaps\\/canonprims")\n'
            'foo()\n/import("@3leaps/canonprims")\n/;\n'
            'foo()\n/import("@3leaps/canonprims")/;\n'
            '123\n/require("@3leaps\\/canonprims")\n',
        )
        write_file(
            r8_dir / "src/broken_trailing_slash_eof.ts",
            'function foo(){}\nfoo()\n/import("@3leaps/canonprims")\n/\n',
        )
        write_file(
            r8_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "leaf": False,
                    "capabilities": {
                        "choices": [
                            {
                                "id": "yaml-canonical-cli/jcs-rfc8785",
                                "tree": "cli",
                                "role": "tool",
                                "provider": {
                                    "repo": "3leaps/canondocs",
                                    "package": "canondocs",
                                    "version": "v0.2.0",
                                },
                            }
                        ]
                    },
                }
            ),
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r8_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 8 expected exit 1 across all non-code decoys")
        rep = json.loads(p.stdout)
        r8_r1_trees = {f.get("tree") for f in rep["findings"] if f["rule"] == "R1"}
        require(
            r8_r1_trees == {"go", "rust", "python", "typescript"},
            f"Red 8 must flag R1 on go raw-string, rust array-return cfg(test), python docstring, and typescript regex/string decoys: {rep['findings']}",
        )
        require(
            any(f["rule"] == "R3" and f.get("tree") == "cli" for f in rep["findings"]),
            f"Red 8 must reject Makefile comment and Python non-call string CLI decoys: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 9a: Isolated version rejection (valid imports present; empty Python interval & TS prerelease) ---
        r9a_dir = root / "red9a-version-only-failure"
        write_file(r9a_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r9a_dir / "pyproject.toml",
            '[project]\nname = "pybadver"\nversion = "0.1.0"\ndependencies = ["canonprims>=0.2.0,<0.2.0"]\n',
        )
        write_file(
            r9a_dir / "src/pybadver/__init__.py",
            "import canonprims\n\ndef run():\n    return canonprims\n",
        )
        write_file(
            r9a_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/tsbadver",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "0.2.0-beta.1"},
                }
            ),
        )
        write_file(
            r9a_dir / "src/index.ts",
            'import { canonicalize } from "@3leaps/canonprims";\nexport const fn = canonicalize;\n',
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r9a_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 9a expected exit 1 on unsatisfied versions")
        rep = json.loads(p.stdout)
        require(
            {f.get("tree") for f in rep["findings"] if f["rule"] == "R1"}
            == {"python", "typescript"}
            and all("version specifier" in f["summary"] for f in rep["findings"]),
            f"Red 9a must fail specifically on version specifiers: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 9b: Isolated missing-import rejection (valid >=0.2.1 versions present; imports absent) ---
        r9b_dir = root / "red9b-missing-import-only"
        write_file(r9b_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r9b_dir / "pyproject.toml",
            '[project]\nname = "pynoimp"\nversion = "0.1.0"\ndependencies = ["canonprims==0.2.1"]\n',
        )
        write_file(r9b_dir / "src/pynoimp/__init__.py", "VALUE = 1\n")
        write_file(
            r9b_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/tsnoimp",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "0.2.1"},
                }
            ),
        )
        write_file(r9b_dir / "src/index.ts", "export const x = 1;\n")
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r9b_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 9b expected exit 1 on missing imports")
        rep = json.loads(p.stdout)
        require(
            {f.get("tree") for f in rep["findings"] if f["rule"] == "R1"}
            == {"python", "typescript"}
            and all("module imports" in f["summary"] for f in rep["findings"]),
            f"Red 9b must fail specifically on missing imports: {rep['findings']}",
        )
        cases_run += 1

        # --- Red 10: Additive overlay colliding with foundation ID or omitting registry_kind ---
        bad_overlay = root / "bad-overlay.json"
        write_file(
            bad_overlay,
            json.dumps(
                {
                    "capabilities": ["contract: capability-registry/v0"],
                    "registry_kind": "overlay",
                    "entries": [
                        {
                            "id": "canonical-json/rfc8785",
                            "summary": "Attempted override of foundation entry",
                            "aliases": ["jcs"],
                            "standards": ["RFC 8785"],
                            "do_not_reinvent": "Should be rejected by additive merge.",
                            "provider": {"repo": "example/hijack", "class": "prims"},
                            "implementations": [
                                {
                                    "language": "go",
                                    "package": "github.com/example/hijack",
                                    "availability": "shipped",
                                }
                            ],
                            "replaces": [],
                            "signals": {"references": [], "identifiers": []},
                        }
                    ],
                    "contract_requirements": {},
                }
            ),
        )
        po = run_checker(
            "--registry", str(reg_json), "--overlay", str(bad_overlay), "--list"
        )
        require(
            po.returncode == 2
            and "additive overlay cannot redefine existing capability id" in po.stderr,
            f"Red 10 expected overlay collision exit 2, got rc={po.returncode}: {po.stderr}",
        )
        missing_kind_overlay = root / "missing-kind-overlay.json"
        write_file(
            missing_kind_overlay,
            json.dumps(
                {
                    "capabilities": ["contract: capability-registry/v0"],
                    "entries": [
                        {
                            "id": "custom-cap/v0",
                            "summary": "Overlay missing registry_kind",
                            "aliases": ["custom"],
                            "standards": ["RFC 8785"],
                            "do_not_reinvent": "Must carry registry_kind overlay.",
                            "provider": {"repo": "example/custom", "class": "prims"},
                            "implementations": [
                                {
                                    "language": "go",
                                    "package": "github.com/example/custom",
                                    "availability": "shipped",
                                }
                            ],
                            "replaces": [],
                            "signals": {"references": [], "identifiers": []},
                        }
                    ],
                    "contract_requirements": {},
                }
            ),
        )
        pmk = run_checker(
            "--registry",
            str(reg_json),
            "--overlay",
            str(missing_kind_overlay),
            "--list",
        )
        require(
            pmk.returncode == 2 and "registry_kind" in pmk.stderr,
            f"Red 10b expected missing registry_kind exit 2, got rc={pmk.returncode}: {pmk.stderr}",
        )
        cases_run += 1

        # --- Red 11: Declared provider.version vs package-lock.json & locked all-planned trees ---
        r11_dir = root / "red11-lockfile-pin-mismatch-and-all-planned-locked"
        write_file(
            r11_dir / "go.mod",
            "module github.com/example/pinmismatch\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            r11_dir / "go.sum",
            "github.com/3leaps/canonprims v0.2.1 h1:synthetic=\n",
        )
        write_file(
            r11_dir / "verify.go",
            'package pinmismatch\nimport "github.com/3leaps/canonprims/canon"\nvar _ = canon.JCS\n',
        )
        write_file(
            r11_dir / "Cargo.toml",
            '[package]\nname = "pinmismatch"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ncanonprims-json = "0.2.1"\n',
        )
        write_file(
            r11_dir / "src/lib.rs",
            "pub fn f() { let _ = canonprims_json::canonicalize; }\n",
        )
        write_file(
            r11_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/pinmismatch",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "^0.2.1"},
                }
            ),
        )
        write_file(
            r11_dir / "package-lock.json",
            json.dumps(
                {
                    "name": "@example/pinmismatch",
                    "lockfileVersion": 3,
                    "packages": {
                        "node_modules/@3leaps/canonprims": {"version": "0.2.9"}
                    },
                }
            ),
        )
        write_file(
            r11_dir / "src/index.ts",
            'import { canonicalize } from "@3leaps/canonprims";\nexport const c = canonicalize;\n',
        )
        write_file(
            r11_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "profile": "B",
                    "profile_status": "locked",
                    "leaf": False,
                    "bindings": {
                        "go": "planned",
                        "rust": "planned",
                        "typescript": "shipped",
                    },
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "typescript",
                                "role": "runtime",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "@3leaps/canonprims",
                                    "version": "0.2.1",
                                },
                            }
                        ]
                    },
                }
            ),
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r11_dir), "--format", "json"
        )
        require(p.returncode == 1, "Red 11 expected exit 1")
        rep = json.loads(p.stdout)
        locked_r3_trees = {
            f.get("tree")
            for f in rep["findings"]
            if f["rule"] == "R3" and "profile_status: locked" in f["summary"]
        }
        require(
            locked_r3_trees == {"go", "rust"},
            f"Red 11 must emit R3 for both go and rust when profile_status is locked and both are planned: {rep['findings']}",
        )
        require(
            any(
                f["rule"] == "R3"
                and f.get("tree") == "typescript"
                and "0.2.9" in f["summary"]
                for f in rep["findings"]
            ),
            f"Red 11 must compare declared provider.version against package-lock.json 0.2.9: {rep['findings']}",
        )
        # Also verify all-present-trees-planned under profile_status: locked without typescript
        (r11_dir / "package.json").unlink()
        (r11_dir / "package-lock.json").unlink()
        shutil.rmtree(r11_dir / "src")
        write_file(
            r11_dir / "src/lib.rs",
            "pub fn f() { let _ = canonprims_json::canonicalize; }\n",
        )
        write_file(
            r11_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "profile": "B",
                    "profile_status": "locked",
                    "leaf": False,
                    "bindings": {"go": "planned", "rust": "planned"},
                }
            ),
        )
        p_all_planned = run_checker(
            "--registry", str(reg_json), "--repo", str(r11_dir), "--format", "json"
        )
        require(
            p_all_planned.returncode == 1,
            "All-planned native trees under profile_status: locked must fail R3",
        )
        rep_all = json.loads(p_all_planned.stdout)
        require(
            {
                f.get("tree")
                for f in rep_all["findings"]
                if f["rule"] == "R3" and "profile_status: locked" in f["summary"]
            }
            == {"go", "rust"},
            f"Expected R3 on both go and rust when all present trees are planned under locked: {rep_all['findings']}",
        )
        cases_run += 1

        # --- Red 12: Symlinked go.mod, go.sum, and Cargo.lock refused with blocking R3 ---
        if os.name != "nt":
            outside_go_mod = root / "outside-go.mod"
            write_file(
                outside_go_mod,
                "module github.com/example/sym\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
            )
            r12_dir = root / "red12-symlink-manifest-and-lockfiles"
            write_file(r12_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
            write_file(
                r12_dir / "verify.go",
                'package sym\nimport "github.com/3leaps/canonprims/canon"\nvar _ = canon.JCS\n',
            )
            (r12_dir / "go.mod").symlink_to(outside_go_mod)
            ps = run_checker(
                "--registry", str(reg_json), "--repo", str(r12_dir), "--format", "json"
            )
            require(
                ps.returncode == 1,
                "Red 12 symlinked out-of-repo go.mod must not satisfy R1",
            )

            # Regular go.mod + regular Cargo.toml, but symlinked mismatched go.sum & Cargo.lock
            (r12_dir / "go.mod").unlink()
            write_file(
                r12_dir / "go.mod",
                "module github.com/example/sym\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
            )
            bad_sum = root / "bad-go.sum"
            write_file(bad_sum, "github.com/3leaps/canonprims v0.1.0 h1:bad=\n")
            (r12_dir / "go.sum").symlink_to(bad_sum)

            write_file(
                r12_dir / "Cargo.toml",
                '[package]\nname = "sym"\nversion = "0.1.0"\nedition = "2021"\n\n'
                '[dependencies]\ncanonprims-json = "0.2.1"\n',
            )
            write_file(
                r12_dir / "src/lib.rs",
                "pub fn f() { let _ = canonprims_json::canonicalize; }\n",
            )
            bad_lock = root / "bad-Cargo.lock"
            write_file(
                bad_lock,
                'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.0.1"\n',
            )
            (r12_dir / "Cargo.lock").symlink_to(bad_lock)

            ps_lock = run_checker(
                "--registry", str(reg_json), "--repo", str(r12_dir), "--format", "json"
            )
            require(
                ps_lock.returncode == 1,
                "Symlinked go.sum / Cargo.lock must fail closed rather than skip lock verification",
            )
            rep_lock = json.loads(ps_lock.stdout)
            require(
                any(
                    f["rule"] == "R3" and "go.sum" in f["summary"]
                    for f in rep_lock["findings"]
                )
                and any(
                    f["rule"] == "R3" and "Cargo.lock" in f["summary"]
                    for f in rep_lock["findings"]
                ),
                f"Expected blocking R3 findings on symlinked go.sum and Cargo.lock: {rep_lock['findings']}",
            )
            cases_run += 1

        # --- Green 1: Compliant Go + Rust (Cargo-valid workspace alias + runtime code after #[cfg(test)]) + CLI ---
        g1_dir = root / "green1-compliant"
        write_file(g1_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(r1_dir / "docs/decisions/ADR-0001-local.md", "# Note\n")
        write_file(g1_dir / "docs/decisions/ADR-0001-local.md", "# Local\n")
        write_file(
            g1_dir / "Makefile",
            "CANONDOCS_VERSION := v0.2.0\ncheck:\n\t@echo starting; $(BIN_DIR)/canondocs jcs --from yaml config.yaml\n",
        )
        write_file(
            g1_dir / "go.mod",
            "module github.com/example/goodprims\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            g1_dir / "go.sum",
            "github.com/3leaps/canonprims v0.2.1 h1:synthetic=\n"
            "github.com/3leaps/canonprims v0.2.1/go.mod h1:synthetic=\n",
        )
        write_file(
            g1_dir / "verify.go",
            'package goodprims\n\nimport "github.com/3leaps/canonprims/canon"\n\nvar _ = canon.JCS\n',
        )
        write_file(
            g1_dir / "Cargo.toml",
            '[workspace]\nmembers = ["crates/goodprims"]\nresolver = "2"\n\n'
            '[workspace.dependencies]\njcs_canon = { package = "canonprims-json", version = "0.2.1" }\n',
        )
        write_file(
            g1_dir / "crates/goodprims/Cargo.toml",
            '[package]\nname = "goodprims"\nversion = "0.1.0"\nedition = "2021"\n\n'
            "[dependencies]\njcs_canon.workspace = true\n",
        )
        write_file(
            g1_dir / "Cargo.lock",
            'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.2.1"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
        )
        write_file(
            g1_dir / "crates/goodprims/src/lib.rs",
            "#[cfg(test)]\nmod early_tests {}\n\n"
            "pub fn digest(b: &[u8]) { let _ = jcs_canon::canonicalize(b); }\n",
        )
        g1_baseline_decl = {
            "class": "prims",
            "profile": "B",
            "profile_status": "locked",
            "leaf": False,
            "bindings": {
                "go": "shipped",
                "rust": "shipped",
                "python": "planned",
                "typescript": "planned",
            },
            "capabilities": {
                "choices": [
                    {
                        "id": "canonical-json/rfc8785",
                        "tree": "go",
                        "role": "runtime",
                        "provider": {
                            "repo": "3leaps/canonprims",
                            "package": "github.com/3leaps/canonprims/canon",
                            "version": "v0.2.1",
                        },
                    },
                    {
                        "id": "canonical-json/rfc8785",
                        "tree": "rust",
                        "role": "runtime",
                        "provider": {
                            "repo": "3leaps/canonprims",
                            "package": "canonprims-json",
                            "version": "0.2.1",
                        },
                    },
                    {
                        "id": "yaml-canonical-cli/jcs-rfc8785",
                        "tree": "cli",
                        "role": "tool",
                        "provider": {
                            "repo": "3leaps/canondocs",
                            "package": "canondocs",
                            "version": "v0.2.0",
                        },
                    },
                ]
            },
        }
        write_file(g1_dir / ".fulmen/repo.yaml", json.dumps(g1_baseline_decl))
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(g1_dir), "--format", "json"
        )
        require(
            p.returncode == 0,
            f"Green 1 expected exit 0, got {p.returncode}: {p.stdout}\n{p.stderr}",
        )
        rep = json.loads(p.stdout)
        require(
            rep["passed"] is True and rep["blocking_count"] == 0,
            f"Green 1 unexpected findings: {rep}",
        )

        # Isolated R3 mutation control on Green 1: every repo-cap-*.json reject fails strictly via R3,
        # and restoring Green 1's baseline declaration returns exit 0.
        for rfile in sorted((BUNDLE / "rejects").glob("repo-cap-*.json")):
            mutated_decl = dict(g1_baseline_decl)
            mutated_decl["capabilities"] = json.loads(rfile.read_text(encoding="utf-8"))
            write_file(g1_dir / ".fulmen/repo.yaml", json.dumps(mutated_decl))
            pr = run_checker(
                "--registry", str(reg_json), "--repo", str(g1_dir), "--format", "json"
            )
            require(
                pr.returncode == 1,
                f"Checker must reject schema reject fixture {rfile.name} on otherwise-passing Green 1",
            )
            rep_mut = json.loads(pr.stdout)
            require(
                len(rep_mut["findings"]) >= 1
                and all(f["rule"] == "R3" for f in rep_mut["findings"]),
                f"Reject fixture {rfile.name} on Green 1 must fail strictly via R3, got: {rep_mut['findings']}",
            )
        write_file(g1_dir / ".fulmen/repo.yaml", json.dumps(g1_baseline_decl))
        p_restored = run_checker(
            "--registry", str(reg_json), "--repo", str(g1_dir), "--format", "json"
        )
        require(
            p_restored.returncode == 0,
            "Restoring Green 1 baseline declaration must return exit 0",
        )
        cases_run += 1

        # --- Green 2: Reviewed exception + fixtures_only opt-out + valid additive overlay ---
        good_overlay = root / "good-overlay.json"
        write_file(
            good_overlay,
            json.dumps(
                {
                    "capabilities": ["contract: capability-registry/v0"],
                    "registry_kind": "overlay",
                    "entries": [
                        {
                            "id": "offline-policy-verification/v0",
                            "summary": "Standalone offline policy verification",
                            "aliases": ["policy-verifier"],
                            "standards": ["docs/standards/action-grant-contract.md"],
                            "do_not_reinvent": "Do not implement local policy verifiers.",
                            "provider": {
                                "repo": "example-org/example-policyprims",
                                "class": "prims",
                            },
                            "implementations": [
                                {
                                    "language": "go",
                                    "package": "github.com/example-org/example-policyprims",
                                    "availability": "shipped",
                                    "cgo": False,
                                    "min_version": "v0.1.0",
                                }
                            ],
                            "replaces": [],
                            "signals": {"references": [], "identifiers": []},
                        }
                    ],
                    "contract_requirements": {},
                }
            ),
        )
        g2_dir = root / "green2-exception-and-fixtures"
        write_file(
            g2_dir / "contract/PIN.md", "Pins action-grant/v0 and service-job/v0.\n"
        )
        write_file(g2_dir / "docs/decisions/DDR-0001-oracle.md", "# DDR-0001\n")
        write_file(g2_dir / "go.mod", "module github.com/example/presser\n\ngo 1.24\n")
        write_file(
            g2_dir / "oracle.go",
            "// Independent RFC 8785 witness under DDR-0001\npackage presser\n",
        )
        write_file(
            g2_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "presser",
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "go",
                                "role": "runtime",
                                "exception": {
                                    "kind": "deliberate_independence",
                                    "record": "docs/decisions/DDR-0001-oracle.md",
                                    "reason": "Independent presser oracle cross-checked against 3leaps/canonprims vectors.",
                                },
                            }
                        ],
                        "contract_pins": [
                            {
                                "contract": "service-job/v0",
                                "role": "fixtures_only",
                                "record": "docs/decisions/DDR-0001-oracle.md",
                                "reason": "Vendors canonicalization golden vectors only; implements no service-job runtime.",
                            }
                        ],
                    },
                }
            ),
        )
        p = run_checker(
            "--registry",
            str(reg_json),
            "--overlay",
            str(good_overlay),
            "--repo",
            str(g2_dir),
            "--format",
            "json",
        )
        require(p.returncode == 0, f"Green 2 expected exit 0: {p.stdout}\n{p.stderr}")
        cases_run += 1

        # --- R4 Advisory signal scan on unpinned repo ---
        r4_adv = root / "advisory-signal"
        write_file(r4_adv / "go.mod", "module github.com/example/unpinned\n\ngo 1.24\n")
        write_file(
            r4_adv / "hash.go",
            "// Implements RFC 8785 canonical JSON digest\npackage unpinned\nfunc encode_jcs() {}\n",
        )
        p = run_checker(
            "--registry", str(reg_json), "--repo", str(r4_adv), "--format", "json"
        )
        require(p.returncode == 0, "R4 advisory must not fail exit code in v1")
        rep = json.loads(p.stdout)
        require(
            rep["advisory_count"] == 1 and rep["advisories"][0]["rule"] == "R4",
            f"Expected R4 advisory: {rep}",
        )
        cases_run += 1

        # --- No built-in YAML parser proof: --yaml-cmd none refuses block YAML ---
        no_yaml = run_checker(
            "--registry", str(REGISTRY_YAML), "--yaml-cmd", "none", "--list"
        )
        require(
            no_yaml.returncode == 2
            and "external qualified YAML-to-JSON command" in no_yaml.stderr,
            f"Expected --yaml-cmd none to refuse non-JSON YAML cleanly, got rc={no_yaml.returncode}: {no_yaml.stderr}",
        )
        cases_run += 1

        # --- Path traversal guard on exception.record ---
        outside_doc = root / "outside-secret.md"
        write_file(outside_doc, "# Outside repo\n")
        require(
            cap_check.is_safe_repo_record_file(g2_dir, "../outside-secret.md") is False,
            "is_safe_repo_record_file must refuse ../ traversal outside repo_dir",
        )
        require(
            cap_check.is_safe_repo_record_file(g2_dir, "/etc/passwd") is False,
            "is_safe_repo_record_file must refuse absolute paths",
        )
        cases_run += 1

        # --- Additional SemVer, lockfile, and PyPI optional-extra controls ---
        require(
            cap_check.cargo_req_matches_version(">=0.2.1-beta.1, <0.3", "0.2.1-beta.2")
            is True,
            "Cargo conjunction >=0.2.1-beta.1, <0.3 must match 0.2.1-beta.2",
        )
        require(
            cap_check.cargo_req_matches_version(
                ">=0.2.1-beta.1, <0.2.1", "0.2.1-beta.2"
            )
            is True,
            "Cargo conjunction >=0.2.1-beta.1, <0.2.1 must match 0.2.1-beta.2",
        )
        require(
            cap_check.cargo_req_satisfies_min_without_lock(
                ">=0.2.1-beta.1, <0.2.1", "0.2.0"
            )[0]
            is True,
            "Cargo conjunction >=0.2.1-beta.1, <0.2.1 must satisfy minimum 0.2.0",
        )
        require(
            cap_check.ts_spec_matches_version(">= 0.2.1 < 0.3", "0.2.9") is True
            and cap_check.ts_spec_satisfies_min(">= 0.2.1 < 0.3", "0.2.0")[0] is True,
            "npm spaced comparators '>= 0.2.1 < 0.3' must match 0.2.9 and satisfy minimum 0.2.0",
        )
        require(
            cap_check.ts_spec_matches_version(">=0.2.1-beta.1 <0.2.1", "0.2.1-beta.2")
            is True,
            "npm conjunction >=0.2.1-beta.1 <0.2.1 must match 0.2.1-beta.2",
        )
        require(
            cap_check.cargo_req_matches_version("=0.2.1", "0.2.1-beta.1") is False,
            "Cargo exact stable pin =0.2.1 must reject 0.2.1-beta.1",
        )
        require(
            cap_check.ts_spec_matches_version("0.2.1", "0.2.9") is False,
            "npm bare version 0.2.1 must be exact and reject 0.2.9",
        )
        require(
            cap_check.python_spec_satisfies_min(">0.2.1a1,<0.2.1a3", "0.2.0")[0]
            is True,
            "Python open prerelease interval >0.2.1a1,<0.2.1a3 above 0.2.0 must be satisfiable (0.2.1a2)",
        )

        r13_dir = root / "red13-nested-npm-lock-and-malformed-py-lock"
        write_file(r13_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(r13_dir / "docs/decisions/DDR-0001-test.md", "# Test note\n")
        write_file(
            r13_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/nestedlock",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "^0.2.1"},
                }
            ),
        )
        write_file(
            r13_dir / "package-lock.json",
            json.dumps(
                {
                    "name": "@example/nestedlock",
                    "lockfileVersion": 3,
                    "packages": {
                        "node_modules/@3leaps/canonprims": {"version": "0.2.9"},
                        "node_modules/other-lib/node_modules/@3leaps/canonprims": {
                            "version": "0.2.1"
                        },
                    },
                }
            ),
        )
        write_file(
            r13_dir / "src/index.ts",
            'import { canonicalize } from "@3leaps/canonprims";\nexport const c = canonicalize;\n',
        )
        write_file(
            r13_dir / "pyproject.toml",
            '[project]\nname = "pyextra"\nversion = "0.1.0"\ndependencies = ["canonprims>=0.2.1"]\n\n'
            '[project.optional-dependencies]\ncanon = ["rfc8785>=0.1.0"]\n',
        )
        write_file(
            r13_dir / "src/pyextra/__init__.py",
            "import canonprims\nVALUE = canonprims\n",
        )
        write_file(r13_dir / "uv.lock", "NOT_VALID_TOML {{{\n")
        write_file(
            r13_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "leaf": False,
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "typescript",
                                "role": "runtime",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "@3leaps/canonprims",
                                    "version": "0.2.1",
                                },
                            },
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "python",
                                "role": "test",
                                "exception": {
                                    "kind": "deliberate_independence",
                                    "record": "docs/decisions/DDR-0001-test.md",
                                    "reason": "Test-only exception must not waive a runtime-installable optional extra.",
                                },
                            },
                        ]
                    },
                }
            ),
        )
        p13 = run_checker(
            "--registry", str(reg_json), "--repo", str(r13_dir), "--format", "json"
        )
        require(p13.returncode == 1, "Red 13 expected exit 1")
        rep13 = json.loads(p13.stdout)
        require(
            any(
                f["rule"] == "R3"
                and f.get("tree") == "typescript"
                and "0.2.9" in f["summary"]
                for f in rep13["findings"]
            ),
            f"Red 13 must bind root consumer to direct 0.2.9 rather than nested 0.2.1: {rep13['findings']}",
        )
        require(
            any(
                f["rule"] == "R3" and "uv.lock failed to parse" in f["summary"]
                for f in rep13["findings"]
            )
            and any(
                f["rule"] == "R1" and f.get("tree") == "python"
                for f in rep13["findings"]
            ),
            f"Red 13 malformed uv.lock must fail closed on R3 and R1: {rep13['findings']}",
        )
        require(
            any(
                f["rule"] == "R2" and f.get("package") == "rfc8785"
                for f in rep13["findings"]
            ),
            f"Red 13 non-dev PyPI optional extra must not be waived by role: test exception: {rep13['findings']}",
        )
        cases_run += 1

        # Also verify npm exact pin ("0.2.1") vs mismatched package-lock.json ("0.2.9")
        write_file(
            r13_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/exactmismatch",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "0.2.1"},
                }
            ),
        )
        (r13_dir / "uv.lock").unlink()
        (r13_dir / "pyproject.toml").unlink()
        write_file(
            r13_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "prims",
                    "leaf": False,
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "typescript",
                                "role": "runtime",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "@3leaps/canonprims",
                                    "version": "0.2.9",
                                },
                            }
                        ]
                    },
                }
            ),
        )
        p13b = run_checker(
            "--registry", str(reg_json), "--repo", str(r13_dir), "--format", "json"
        )
        require(
            p13b.returncode == 1,
            "npm bare version 0.2.1 with locked 0.2.9 must fail manifest-lock compatibility",
        )
        cases_run += 1

        # Missing go.sum and PEP 735 / recursive requirements.txt replaced Python package controls
        r14_dir = root / "red14-missing-gosum-and-requirements-txt"
        write_file(r14_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r14_dir / "go.mod",
            "module github.com/example/nogosum\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            r14_dir / "verify.go",
            'package nogosum\nimport "github.com/3leaps/canonprims/canon"\nvar _ = canon.JCS\n',
        )
        write_file(r14_dir / "requirements.txt", "-r deps/prod.txt\n")
        write_file(r14_dir / "deps/prod.txt", "rfc8785>=0.1.0\n")
        p14 = run_checker(
            "--registry", str(reg_json), "--repo", str(r14_dir), "--format", "json"
        )
        require(p14.returncode == 1, "Red 14 expected exit 1")
        rep14 = json.loads(p14.stdout)
        require(
            any(
                f["rule"] == "R1" and "go.sum is missing" in f["summary"]
                for f in rep14["findings"]
            ),
            f"Red 14 must require go.sum for external Go dependency: {rep14['findings']}",
        )
        require(
            any(
                f["rule"] == "R2" and f.get("package") == "rfc8785"
                for f in rep14["findings"]
            ),
            f"Red 14 must detect replaced Python package via nested -r include in requirements.txt: {rep14['findings']}",
        )
        cases_run += 1

        # --- Red 15: Provider substitution via go.mod replace, Cargo [patch], npm overrides, and escaping -r include ---
        r15_dir = root / "red15-provider-substitution-and-req-escape"
        write_file(r15_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(
            r15_dir / "go.mod",
            "module github.com/example/forked\n\ngo 1.24\n\n"
            "require github.com/3leaps/canonprims v0.2.1\n\n"
            "replace github.com/3leaps/canonprims => ./local-canonprims\n",
        )
        write_file(
            r15_dir / "go.sum",
            "github.com/3leaps/canonprims v0.2.1 h1:synthetic=\n",
        )
        write_file(
            r15_dir / "verify.go",
            'package forked\nimport "github.com/3leaps/canonprims/canon"\nvar _ = canon.JCS\n',
        )
        write_file(
            r15_dir / "Cargo.toml",
            '[package]\nname = "forked"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ncanonprims-json = "0.2.1"\n\n'
            '[patch.crates-io]\ncanonprims-json = { path = "local-canonprims" }\n',
        )
        write_file(
            r15_dir / "Cargo.lock",
            'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.2.1"\n',
        )
        write_file(
            r15_dir / "src/lib.rs",
            "pub fn f() { let _ = canonprims_json::canonicalize; }\n",
        )
        write_file(
            r15_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/forked",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "0.2.1"},
                    "resolutions": {"**/@3leaps/canonprims": "file:./local-canonprims"},
                }
            ),
        )
        write_file(
            r15_dir / "src/index.ts",
            'import { canonicalize } from "@3leaps/canonprims";\nexport const fn = canonicalize;\n',
        )
        write_file(
            r15_dir / "requirements.txt",
            "-r ../outside-reqs.txt\ncanonprims==0.2.1\n",
        )
        write_file(r15_dir / "app.py", "import canonprims\nVAL = canonprims\n")
        p15 = run_checker(
            "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
        )
        require(p15.returncode == 1, "Red 15 expected exit 1 on provider substitutions")
        rep15 = json.loads(p15.stdout)
        r15_r1_trees = {f.get("tree") for f in rep15["findings"] if f["rule"] == "R1"}
        require(
            r15_r1_trees == {"go", "rust", "typescript", "python"},
            f"Red 15 must reject go.mod replace, Cargo [patch], npm overrides, and escaping -r include across all 4 trees: {rep15['findings']}",
        )
        require(
            any(
                f["rule"] == "R3" and "outside-reqs.txt" in f["summary"]
                for f in rep15["findings"]
            ),
            f"Red 15 must emit blocking R3 on escaping -r include: {rep15['findings']}",
        )
        # Also verify parent-scoped Yarn/pnpm override selectors and constraint-only Python manifests fail closed
        for selector_doc in (
            {
                "name": "@example/forked",
                "version": "0.1.0",
                "main": "src/index.ts",
                "dependencies": {"@3leaps/canonprims": "0.2.1"},
                "resolutions": {"parent/@3leaps/canonprims": "file:./local"},
            },
            {
                "name": "@example/forked",
                "version": "0.1.0",
                "main": "src/index.ts",
                "dependencies": {"@3leaps/canonprims": "0.2.1"},
                "pnpm": {"overrides": {"**/@3leaps/canonprims": "file:./local"}},
            },
            {
                "name": "@example/forked",
                "version": "0.1.0",
                "main": "src/index.ts",
                "dependencies": {"@3leaps/canonprims": "0.2.1"},
                "overrides": {"parent": {"@3leaps/canonprims": "file:./local"}},
            },
        ):
            write_file(r15_dir / "package.json", json.dumps(selector_doc))
            psel = run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            )
            repsel = json.loads(psel.stdout)
            require(
                any(
                    f["rule"] == "R1" and f.get("tree") == "typescript"
                    for f in repsel["findings"]
                ),
                f"Selector override {selector_doc} must fail TypeScript R1: {repsel['findings']}",
            )

        for con_rel in (
            "deps/constraints.txt",
            "requirements/constraints.txt",
            "requirements-constraints.txt",
        ):
            for stale in (
                r15_dir / "deps/constraints.txt",
                r15_dir / "requirements/constraints.txt",
                r15_dir / "requirements-constraints.txt",
            ):
                if stale.exists():
                    stale.unlink()
            write_file(r15_dir / "requirements.txt", f"-c {con_rel}\n")
            write_file(r15_dir / con_rel, "canonprims==0.2.1\n")
            p_con_only = run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            )
            rep_con_only = json.loads(p_con_only.stdout)
            require(
                any(
                    f["rule"] == "R1"
                    and f.get("tree") == "python"
                    and "does not declare runtime dependency" in f["summary"]
                    for f in rep_con_only["findings"]
                ),
                f"Constraint-only requirements.txt (-c {con_rel}) must NOT satisfy Python R1: {rep_con_only['findings']}",
            )

        # Verify [tool.uv.sources] local/git/index redirection, editable/wheel/index requirement redirects, and contradictory intersections fail closed
        (r15_dir / "requirements.txt").unlink()
        if (r15_dir / "requirements-constraints.txt").exists():
            (r15_dir / "requirements-constraints.txt").unlink()
        for uv_source_cfg in (
            'path = "./local-canonprims"',
            'index = "private-mirror"',
        ):
            write_file(
                r15_dir / "pyproject.toml",
                '[project]\nname = "uvfork"\nversion = "0.1.0"\ndependencies = ["canonprims==0.2.1"]\n\n'
                f"[tool.uv.sources]\ncanonprims = {{ {uv_source_cfg} }}\n",
            )
            p_uv_src = run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            )
            rep_uv_src = json.loads(p_uv_src.stdout)
            require(
                any(
                    f["rule"] == "R1"
                    and f.get("tree") == "python"
                    and "redirects required provider package" in f["summary"]
                    for f in rep_uv_src["findings"]
                ),
                f"[tool.uv.sources] ({uv_source_cfg}) must fail Python R1: {rep_uv_src['findings']}",
            )
        # Verify [tool.uv.pip] in pyproject.toml and project-level uv.toml redirects fail closed
        write_file(
            r15_dir / "pyproject.toml",
            '[project]\nname = "uvpipfork"\nversion = "0.1.0"\ndependencies = ["canonprims==0.2.1"]\n\n'
            '[tool.uv.pip]\nno-index = true\nfind-links = ["./wheels"]\n',
        )
        rep_uv_pip = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1"
                and f.get("tree") == "python"
                and "redirects required provider package" in f["summary"]
                for f in rep_uv_pip["findings"]
            ),
            f"[tool.uv.pip] redirect must fail Python R1: {rep_uv_pip['findings']}",
        )
        write_file(
            r15_dir / "pyproject.toml",
            '[project]\nname = "uvtomlfork"\nversion = "0.1.0"\ndependencies = ["canonprims==0.2.1"]\n',
        )
        write_file(
            r15_dir / "uv.toml",
            'no-index = true\nfind-links = ["./wheels"]\n',
        )
        rep_uv_toml = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1"
                and f.get("tree") == "python"
                and "redirects required provider package" in f["summary"]
                for f in rep_uv_toml["findings"]
            ),
            f"Project uv.toml redirect must fail Python R1: {rep_uv_toml['findings']}",
        )
        (r15_dir / "uv.toml").unlink()
        (r15_dir / "pyproject.toml").unlink()
        for redir_req in (
            "canonprims==0.2.1\n-e ./local-canonprims\n",
            "canonprims==0.2.1\n--editable=./local-canonprims#egg=canonprims\n",
            "canonprims==0.2.1\n-e./local-canonprims#egg=canonprims\n",
            "canonprims==0.2.1\n--find-links ./wheels\n",
            "canonprims==0.2.1\n--index-url https://mirror.example.invalid/simple\n",
            "canonprims==0.2.1\n--extra-index-url https://mirror.example.invalid/simple\n",
        ):
            write_file(r15_dir / "requirements.txt", redir_req)
            p_py_redir = run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            )
            rep_py_redir = json.loads(p_py_redir.stdout)
            require(
                any(
                    f["rule"] == "R1"
                    and f.get("tree") == "python"
                    and "redirects required provider package" in f["summary"]
                    for f in rep_py_redir["findings"]
                ),
                f"Python requirement redirect {redir_req!r} must fail Python R1: {rep_py_redir['findings']}",
            )
        require(
            cap_check.python_spec_satisfies_min(">=0.3.0,==0.2.1", "0.2.0")
            == (False, None),
            "Contradictory Python intersection >=0.3.0,==0.2.1 must fail closed",
        )

        # Verify nested poetry.toml, pip.conf ':' delimiter, pip.ini, pdm.toml, uv.lock source.registry,
        # Cargo.lock git source, .npmrc registry, package-lock.json resolved URL, and go.work use shadowing all fail closed
        (r15_dir / "requirements.txt").unlink()
        write_file(
            r15_dir / "pyproject.toml",
            '[project]\nname = "pycfgfork"\nversion = "0.1.0"\ndependencies = ["canonprims==0.2.1"]\n',
        )
        for cfg_rel_p, cfg_body in (
            (
                "python/poetry.toml",
                '[repositories.private]\nurl = "https://mirror.example.invalid/simple"\n',
            ),
            (
                "bindings/py/poetry.toml",
                '[repositories.private]\nurl = "https://mirror.example.invalid/simple"\n',
            ),
            (
                "pip.conf",
                "[global]\nindex-url: https://mirror.example.invalid/simple\n",
            ),
            ("pip.ini", "[global]\nfind-links = ./wheels\n"),
            ("pdm.toml", '[pypi]\nurl = "https://mirror.example.invalid/simple"\n'),
            (
                "uv.lock",
                'version = 1\n\n[[package]]\nname = "canonprims"\nversion = "0.2.1"\nsource = { registry = "https://mirror.example.invalid/simple" }\n',
            ),
            (
                "packages/app/pyproject.toml",
                '[project]\nname = "subapp"\nversion = "0.1.0"\n\n[tool.uv.sources]\ncanonprims = { path = "../local" }\n',
            ),
            (
                "lib/pyproject.toml",
                '[tool.poetry]\nname = "sublib"\nversion = "0.1.0"\n\n[[tool.poetry.source]]\nname = "priv"\nurl = "https://mirror.example.invalid/simple"\n',
            ),
            (
                "packages/test/uv.toml",
                "no-index = true\n",
            ),
            (
                "fixtures/uv.toml",
                "no-index = true\n",
            ),
            (
                "packages/fixtures/uv.toml",
                "no-index = true\n",
            ),
            (
                "packages/app/requirements.txt",
                "--index-url https://mirror.example.invalid/simple\n",
            ),
            (
                "setup.cfg",
                "[easy_install]\nindex-url = https://mirror.example.invalid/simple\n",
            ),
            (
                "Pipfile",
                '[[source]]\nname = "private"\nurl = "https://mirror.example.invalid/simple"\nverify_ssl = true\n\n[packages]\ncanonprims = "==0.2.1"\n',
            ),
            (
                "Pipfile.lock",
                json.dumps(
                    {
                        "_meta": {
                            "sources": [
                                {
                                    "name": "private",
                                    "url": "https://mirror.example.invalid/simple",
                                    "verify_ssl": True,
                                }
                            ]
                        },
                        "default": {"canonprims": {"version": "==0.2.1"}},
                        "develop": {},
                    }
                ),
            ),
        ):
            write_file(r15_dir / cfg_rel_p, cfg_body)
            rep_py_cfg = json.loads(
                run_checker(
                    "--registry",
                    str(reg_json),
                    "--repo",
                    str(r15_dir),
                    "--format",
                    "json",
                ).stdout
            )
            require(
                any(
                    f["rule"] == "R1"
                    and f.get("tree") == "python"
                    and "redirects required provider package" in f["summary"]
                    for f in rep_py_cfg["findings"]
                ),
                f"Python redirect config {cfg_rel_p} must fail Python R1: {rep_py_cfg['findings']}",
            )
            (r15_dir / cfg_rel_p).unlink()

        # Cargo.lock non-crates.io source without [patch] in Cargo.toml
        write_file(
            r15_dir / "Cargo.toml",
            '[package]\nname = "lockfork"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ncanonprims-json = "0.2.1"\n',
        )
        write_file(
            r15_dir / "Cargo.lock",
            'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.2.1"\nsource = "git+https://github.com/example/canonprims-fork#0123456789abcdef"\n',
        )
        rep_cargo_lock = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1"
                and f.get("tree") == "rust"
                and "non-crates.io source" in f["summary"]
                for f in rep_cargo_lock["findings"]
            ),
            f"Cargo.lock git source must fail Rust R1: {rep_cargo_lock['findings']}",
        )
        write_file(
            r15_dir / "Cargo.lock",
            'version = 3\n\n[[package]]\nname = "canonprims-json"\nversion = "0.2.1"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
        )
        write_file(
            r15_dir / "fixtures/.cargo/config.toml",
            '[source.crates-io]\nreplace-with = "vendored"\n',
        )
        rep_fix_cargo = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1" and f.get("tree") == "rust"
                for f in rep_fix_cargo["findings"]
            ),
            f"fixtures/.cargo/config.toml source replacement must fail Rust R1: {rep_fix_cargo['findings']}",
        )
        shutil.rmtree(r15_dir / "fixtures")

        # Clean package.json redirected by .npmrc or package-lock.json resolved URL
        write_file(
            r15_dir / "package.json",
            json.dumps(
                {
                    "name": "@example/npmfork",
                    "version": "0.1.0",
                    "main": "src/index.ts",
                    "dependencies": {"@3leaps/canonprims": "0.2.1"},
                }
            ),
        )
        write_file(r15_dir / ".npmrc", "registry=https://mirror.example.invalid/\n")
        rep_npmrc = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1" and f.get("tree") == "typescript"
                for f in rep_npmrc["findings"]
            ),
            f".npmrc non-npmjs registry must fail TypeScript R1: {rep_npmrc['findings']}",
        )
        (r15_dir / ".npmrc").unlink()
        for yarnrc_body in (
            'registry "https://mirror.example.invalid"\n',
            "registry https://mirror.example.invalid\n",
            '"registry" "https://mirror.example.invalid"\n',
            '"@3leaps:registry" "https://mirror.example.invalid"\n',
        ):
            write_file(r15_dir / ".yarnrc", yarnrc_body)
            rep_yarnrc = json.loads(
                run_checker(
                    "--registry",
                    str(reg_json),
                    "--repo",
                    str(r15_dir),
                    "--format",
                    "json",
                ).stdout
            )
            require(
                any(
                    f["rule"] == "R1" and f.get("tree") == "typescript"
                    for f in rep_yarnrc["findings"]
                ),
                f"Yarn Classic .yarnrc ({yarnrc_body!r}) must fail TypeScript R1: {rep_yarnrc['findings']}",
            )
            (r15_dir / ".yarnrc").unlink()
        write_file(
            r15_dir / "fixtures/.npmrc",
            "registry=https://mirror.example.invalid/\n",
        )
        rep_fix_npmrc = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1" and f.get("tree") == "typescript"
                for f in rep_fix_npmrc["findings"]
            ),
            f"fixtures/.npmrc redirect must fail TypeScript R1: {rep_fix_npmrc['findings']}",
        )
        shutil.rmtree(r15_dir / "fixtures")
        write_file(
            r15_dir / "package-lock.json",
            json.dumps(
                {
                    "name": "@example/npmfork",
                    "lockfileVersion": 3,
                    "packages": {
                        "node_modules/@3leaps/canonprims": {
                            "version": "0.2.1",
                            "resolved": "https://mirror.example.invalid/@3leaps/canonprims/-/canonprims-0.2.1.tgz",
                        }
                    },
                }
            ),
        )
        rep_pkglock = json.loads(
            run_checker(
                "--registry", str(reg_json), "--repo", str(r15_dir), "--format", "json"
            ).stdout
        )
        require(
            any(
                f["rule"] == "R1"
                and f.get("tree") == "typescript"
                and "non-npmjs" in f["summary"]
                for f in rep_pkglock["findings"]
            ),
            f"package-lock.json private resolved tarball must fail TypeScript R1: {rep_pkglock['findings']}",
        )
        (r15_dir / "package-lock.json").unlink()

        # go.work `use ./local-canonprims` and `use\t./local-canonprims` shadowing without `replace`
        write_file(
            r15_dir / "go.mod",
            "module example.com/goworkshadow\n\ngo 1.24\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            r15_dir / "local-canonprims/go.mod",
            "module github.com/3leaps/canonprims\n\ngo 1.24\n",
        )
        for gowork_body in (
            "go 1.24\n\nuse (\n\t.\n\t./local-canonprims\n)\n",
            "go 1.24\n\nuse\t./local-canonprims\n",
            "go 1.24\n\nuse\t(\n\t.\n\t./local-canonprims\n)\n",
        ):
            write_file(r15_dir / "go.work", gowork_body)
            rep_gowork = json.loads(
                run_checker(
                    "--registry",
                    str(reg_json),
                    "--repo",
                    str(r15_dir),
                    "--format",
                    "json",
                ).stdout
            )
            require(
                any(
                    f["rule"] == "R1" and f.get("tree") == "go"
                    for f in rep_gowork["findings"]
                ),
                f"go.work use shadowing ({gowork_body!r}) must fail Go R1: {rep_gowork['findings']}",
            )
        cases_run += 1

        # --- Green 3: Contained ../ -r include, order-invariant >= + == constraint intersection, JS grammar forms, & CLI edge controls ---
        g3_dir = root / "green3-requirements-txt-and-compound-cli"
        write_file(g3_dir / "contract/PIN.md", "Implements action-grant/v0.\n")
        write_file(g3_dir / "requirements.txt", "-r deps/prod.txt\n")
        write_file(
            g3_dir / "deps/prod.txt",
            "canonprims>=0.2.0\n-r ../pins/prod.txt\n",
        )
        write_file(
            g3_dir / "pins/prod.txt",
            "-c ../requirements/constraints.txt\n",
        )
        write_file(
            g3_dir / "requirements/constraints.txt",
            "canonprims==0.2.1 \\\n    --hash=sha256:0000000000000000000000000000000000000000000000000000000000000000\n",
        )
        write_file(g3_dir / "service.py", "import canonprims\nUSE = canonprims\n")
        write_file(
            g3_dir / "Makefile",
            "check:\n\t @(echo starting; canondocs jcs config.yaml)\n",
        )
        write_file(
            g3_dir / "scripts/run_canon.sh",
            '#!/bin/sh\nout="$(canondocs jcs input.json)"\nprintf "%s" "$out"\n',
        )
        write_file(
            g3_dir / ".github/workflows/verify.yml",
            "name: verify\njobs:\n  canon:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: |2-\n          echo\n          canondocs jcs config.yaml\n",
        )
        write_file(
            g3_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "class": "app",
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "python",
                                "role": "runtime",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "canonprims",
                                    "version": "0.2.1",
                                },
                            },
                            {
                                "id": "yaml-canonical-cli/jcs-rfc8785",
                                "tree": "cli",
                                "role": "tool",
                                "provider": {
                                    "repo": "3leaps/canondocs",
                                    "package": "canondocs",
                                    "version": "v0.2.0",
                                },
                            },
                        ]
                    },
                }
            ),
        )
        pg3 = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3.returncode == 0,
            f"Green 3 contained ../ -r + >=0.2.0 constrained to ==0.2.1 + spaced @(subshell) CLI expected exit 0, got {pg3.returncode}: {pg3.stdout}\n{pg3.stderr}",
        )
        # Verify reversed constraint-then-requirement order ALSO exits 0 with provider.version 0.2.1
        write_file(
            g3_dir / "deps/prod.txt",
            "-c ../requirements/constraints.txt\ncanonprims>=0.2.0\n",
        )
        pg3_rev = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_rev.returncode == 0,
            f"Green 3 constraint-then-requirement order expected exit 0, got {pg3_rev.returncode}: {pg3_rev.stdout}",
        )
        # Verify isolated CLI forms: spaced @(subshell), nested $(shell echo $$(canondocs ...)), and literal |2- block
        (g3_dir / ".github/workflows/verify.yml").unlink()
        (g3_dir / "scripts/run_canon.sh").unlink()
        write_file(
            g3_dir / "Makefile",
            "check:\n\t @(echo starting; canondocs jcs config.yaml)\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 0,
            "Tab-space-@ prefixed Makefile subshell must satisfy CLI check in isolation",
        )
        write_file(
            g3_dir / "Makefile",
            "CANON := canondocs\nX := $(shell $(CANON) jcs input.json)\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 0,
            "Make $(shell $(CANON) ...) executable alias must satisfy CLI check in isolation",
        )
        write_file(
            g3_dir / "Makefile",
            "CANON := canondocs\nX := $(shell ${CANON} jcs input.json)\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 0,
            "Make $(shell ${CANON} ...) executable alias must satisfy CLI check in isolation",
        )
        write_file(
            g3_dir / "Makefile",
            "CANON := canondocs\nCANON := echo\nX := $(shell $(CANON) jcs input.json)\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Overwritten Make variable (CANON := echo) must NOT satisfy CLI check",
        )
        write_file(
            g3_dir / "Makefile",
            "ALIAS := $(CANON)\nCANON := canondocs\nX := $(shell $(ALIAS) jcs input.json)\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Prematurely expanded simple Make variable (ALIAS := $(CANON) before CANON := canondocs) must NOT satisfy CLI check",
        )
        write_file(
            g3_dir / "Makefile",
            "CANON = canondocs\ncheck: CANON = echo\ncheck:\n\t@$(CANON) input.json\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Target-specific Make variable override (check: CANON = echo) must NOT satisfy CLI check",
        )
        write_file(
            g3_dir / "Makefile",
            "check: UNUSED = $(shell canondocs jcs input.json)\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Unused target-specific recursive Make variable (check: UNUSED = $(shell ...)) must NOT satisfy CLI check",
        )
        for bad_make in (
            "CANON = echo\ncheck: CMD := $(CANON)\nCANON = canondocs\ncheck:\n\t@$(CMD) input.json\n",
            "check: CANON = echo\n%: CANON = canondocs\ncheck:\n\t@$(CANON) input.json\n",
            "%: CANON = canondocs\ncheck: CANON = echo\ncheck:\n\t@$(CANON) input.json\n",
            "CANON = echo\n%: CANON = canondocs\ncheck: CMD := $(CANON)\ncheck:\n\t@$(CMD) input.json\n",
            "CANON = echo\n%: CANON = canondocs\n%: CMD := $(CANON)\ncheck:\n\t@$(CMD) input.json\n",
            "CMD = canondocs\ncheck: CMD += jcs\nCMD = echo\ncheck:\n\t@$(CMD) input.json\n",
            "CMD := canondocs\ncheck: CMD += jcs\nCMD := echo\ncheck:\n\t@$(CMD) input.json\n",
        ):
            write_file(g3_dir / "Makefile", bad_make)
            require(
                run_checker(
                    "--registry",
                    str(reg_json),
                    "--repo",
                    str(g3_dir),
                    "--format",
                    "json",
                ).returncode
                == 1,
                f"Make target-specific definition-point := or exact-over-pattern precedence must reject: {bad_make!r}",
            )
        # Positive control: locally defined simple target variable `check: CMD := canondocs` + `check: CMD += $(EXTRA)` retains immediate expansion
        write_file(
            g3_dir / "Makefile",
            "check: CMD := canondocs\ncheck: CMD += $(EXTRA)\nEXTRA = jcs\ncheck:\n\t@$(CMD) input.json\n",
        )
        require(
            run_checker(
                "--registry",
                str(reg_json),
                "--repo",
                str(g3_dir),
                "--format",
                "json",
            ).returncode
            == 0,
            "Locally defined simple target variable with += must retain canondocs and pass CLI check",
        )
        write_file(
            g3_dir / "Makefile",
            "X := $(shell echo $$(canondocs jcs input.json))\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 0,
            "Nested $(shell echo $$(canondocs ...)) must satisfy CLI check in isolation",
        )
        write_file(
            g3_dir / "Makefile",
            "X := $(shell echo '$$(canondocs jcs input.json)')\ncheck:\n\t@true\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Single-quoted '$$(canondocs ...)' inside Make $(shell ...) must fail CLI check",
        )
        (g3_dir / "Makefile").unlink()
        write_file(
            g3_dir / "scripts/multiline_quote.sh",
            "#!/bin/sh\necho '\n$(canondocs jcs input.json)\n'\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Multiline single-quoted shell literal must fail CLI check in isolation",
        )
        (g3_dir / "scripts/multiline_quote.sh").unlink()
        write_file(
            g3_dir / ".github/workflows/verify.yml",
            "name: verify\njobs:\n  canon:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: >2\n          echo\n          canondocs jcs config.yaml\n",
        )
        require(
            run_checker(
                "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
            ).returncode
            == 1,
            "Folded sequence step '- run: >2' printing echo canondocs must fail CLI check in isolation",
        )
        write_file(
            g3_dir / ".github/workflows/verify.yml",
            "name: verify\njobs:\n  canon:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - run: |2-\n          echo\n          canondocs jcs config.yaml\n",
        )
        if cap_check.resolve_yaml_command(None) is not None:
            require(
                run_checker(
                    "--registry",
                    str(reg_json),
                    "--repo",
                    str(g3_dir),
                    "--format",
                    "json",
                ).returncode
                == 0,
                "Literal sequence step '- run: |2-' must satisfy CLI check via external YAML loader",
            )
            # Quoted `"run":` key in workflow YAML must also be extracted via the external YAML loader
            write_file(
                g3_dir / ".github/workflows/verify.yml",
                'name: verify\njobs:\n  canon:\n    runs-on: ubuntu-latest\n    steps:\n      - "run": canondocs jcs config.yaml\n',
            )
            require(
                run_checker(
                    "--registry",
                    str(reg_json),
                    "--repo",
                    str(g3_dir),
                    "--format",
                    "json",
                ).returncode
                == 0,
                'Quoted "- \\"run\\":" key in workflow YAML must satisfy CLI check via external YAML loader',
            )
        # With --yaml-cmd none (or when no external YAML loader is on PATH), workflow YAML is not hand-parsed
        p_wf_no_yaml = run_checker(
            "--registry",
            str(reg_json),
            "--yaml-cmd",
            "none",
            "--repo",
            str(g3_dir),
            "--format",
            "json",
        )
        require(
            p_wf_no_yaml.returncode == 1 and "not evaluated" in p_wf_no_yaml.stdout,
            f"Workflow YAML with --yaml-cmd none must report not evaluated (never hand-parsed): {p_wf_no_yaml.stdout}",
        )
        # Restore a non-YAML shell surface so subsequent non-YAML controls pass even without yq on PATH
        write_file(
            g3_dir / "scripts/run_canon.sh",
            '#!/bin/sh\nout="$(canondocs jcs input.json)"\nprintf "%s" "$out"\n',
        )

        # Verify explicit -r nested inside a -c constraint file resets constraint=False (matching pip)
        write_file(g3_dir / "requirements.txt", "-c requirements/constraints.txt\n")
        write_file(g3_dir / "requirements/constraints.txt", "-r packages.txt\n")
        write_file(g3_dir / "requirements/packages.txt", "canonprims==0.2.1\n")
        pg3_nested_r = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_nested_r.returncode == 0,
            f"Nested -r inside -c must install runtime dependency and exit 0: {pg3_nested_r.stdout}",
        )
        # Verify pip.conf with disabled no-index=false and public PyPI extra-index-url passes
        write_file(
            g3_dir / "pip.conf",
            "[global]\nno-index = false\nindex-url = https://pypi.org/simple\nextra-index-url = https://pypi.org/simple/\n",
        )
        pg3_pip_ok = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_pip_ok.returncode == 0,
            f"pip.conf with no-index=false and public PyPI URLs must pass: {pg3_pip_ok.stdout}",
        )
        (g3_dir / "pip.conf").unlink()

        # Verify valid JS/TS runtime import forms vs. TypeScript type-query and TSX text decoys
        for js_src in (
            'const n = 1\nimport { canonicalize } from "@3leaps/canonprims";\nexport const v = [n, canonicalize];\n',
            'export const mod = import("@3leaps/canonprims", {});\n',
            'export const mod = import("@3leaps/canonprims",);\n',
            'export const ratio = 1 / require("@3leaps/canonprims") / 2;\n',
            'const g = 2;\nexport const ratioG = 1 / require("@3leaps/canonprims") / g;\n',
            'export const escDiv = 1 / require("@3leaps\\/canonprims");\n',
            'const v = 1\n/require("@3leaps/canonprims");\n',
            'const vEsc = 1\n/require("@3leaps\\/canonprims");\n',
            'export const q = 1 / import("@3leaps/canonprims");\n',
            'export const cmp = a < (import("@3leaps/canonprims")) > b;\n',
            'export const moduleKind = typeof import("@3leaps/canonprims");\n',
            'export const nested = import("other", { with: require("@3leaps/canonprims") });\n',
            'export const nestedDyn = import("other", { with: await import("@3leaps/canonprims") });\n',
            'const objAs = {as: import("@3leaps/canonprims")};\n',
            'const objSat = {satisfies: import("@3leaps/canonprims")};\n',
            'label: import("@3leaps/canonprims");\n',
            '(() => { load: import("@3leaps/canonprims"); })();\n',
            'if (1) load: import("@3leaps/canonprims");\n',
            'const method = "then";\nexport const dynMethod = import("@3leaps/canonprims")[method](m => m);\n',
        ):
            require(
                "@3leaps/canonprims" in cap_check.extract_ts_lexer_imports(js_src),
                f"Valid JS/TS runtime import form was missed: {js_src!r}",
            )
        require(
            "@3leaps/canonprims"
            in cap_check.extract_ts_lexer_imports(
                'export const view = <div>{require("@3leaps/canonprims")}</div>;\n',
                is_jsx=True,
            ),
            "TSX executable expression container {require(...)} must count as a runtime import",
        )
        require(
            "@3leaps/canonprims"
            in cap_check.extract_ts_lexer_imports(
                'const V = <Component<string> />;\nexport const p = import("@3leaps/canonprims");\n',
                is_jsx=True,
            ),
            "TSX component type argument <Component<string> /> must not swallow subsequent runtime import",
        )
        require(
            "@3leaps/canonprims"
            in cap_check.extract_ts_lexer_imports(
                'const V = <Component<{ /* { */ a: string }> />;\nexport const p = import("@3leaps/canonprims");\n',
                is_jsx=True,
            ),
            "TSX component type literal with unmatched brace inside /* { */ comment must preserve subsequent runtime import",
        )
        require(
            "@3leaps/canonprims"
            in cap_check.extract_ts_lexer_imports(
                'const V = <Component<{ // {\n a: string }> />;\nexport const p = import("@3leaps/canonprims");\n',
                is_jsx=True,
            ),
            "TSX component type literal with unmatched brace inside // { comment must preserve subsequent runtime import",
        )
        require(
            "@3leaps/canonprims"
            not in cap_check.extract_ts_lexer_imports(
                'export const view = <div>require("@3leaps/canonprims")</div>;\n',
                is_jsx=True,
            ),
            "TSX literal child text <div>require(...)</div> must NOT count as a runtime import",
        )
        for ts_decoy_src in (
            'type T = typeof import("@3leaps/canonprims");\n',
            'type T = import("@3leaps/canonprims");\n',
            'type T = import("@3leaps/canonprims")["CanonOptions"];\n',
            'type T = import("@3leaps/canonprims")?.CanonOptions;\n',
            'type TR1 = require("@3leaps/canonprims");\n',
            'type TR2 = typeof require("@3leaps/canonprims");\n',
            'import type CanonAlias = require("@3leaps/canonprims");\n',
            'export function f<T = typeof import("@3leaps/canonprims")>() {}\n',
            'export function fr<T = require("@3leaps/canonprims")>() {}\n',
            'export class C<T = typeof import("@3leaps/canonprims")> {}\n',
            'export class C { m<T = typeof import("@3leaps/canonprims")>() { return 1; } }\n',
            'export class C { ["m"]<T = typeof import("@3leaps/canonprims")>() { return 1; } }\n',
            'export const genStar = function*<T = typeof import("@3leaps/canonprims")>() {};\n',
            'fn?.<typeof import("@3leaps/canonprims")>();\n',
            'function fn<T>() {}\nexport const inst1 = fn<typeof import("@3leaps/canonprims")> instanceof Function;\n',
            'function fn<T>() {}\nexport const inst2 = fn<typeof import("@3leaps/canonprims")> in ({} as Record<string, unknown>);\n',
            'function fn<T>() {}\nexport const inst3 = fn<typeof import("@3leaps/canonprims")> * 2;\n',
            'function fn<T>() {}\nexport const inst4 = fn<typeof import("@3leaps/canonprims")> / 2;\n',
            'function fn<T>() {}\nexport const inst5 = fn<typeof import("@3leaps/canonprims")> % 2;\n',
            'function fn<T>() {}\nexport const inst6 = fn<typeof import("@3leaps/canonprims")> & 1;\n',
            'function fn<T>() {}\nexport const inst7 = fn<typeof import("@3leaps/canonprims")> | 1;\n',
            'function fn<T>() {}\nexport const inst8 = fn<typeof import("@3leaps/canonprims")> ^ 1;\n',
            'function fn<T>() {}\nexport const inst9 = fn<typeof import("@3leaps/canonprims")> << 1;\n',
            'function fn<T>() {}\nexport const inst10 = fn<typeof import("@3leaps/canonprims")> as unknown;\n',
            'export const load = <T = typeof import("@3leaps/canonprims")>() => 1;\n',
            'export const nestedDecoy = import("other", { note: \'require("@3leaps/canonprims")\' });\n',
        ):
            require(
                "@3leaps/canonprims"
                not in cap_check.extract_ts_lexer_imports(ts_decoy_src),
                f"Type-only or string-literal decoy should NOT count as runtime import: {ts_decoy_src!r}",
            )

        # Verify dev-only requirements-dev.txt and dev-requirements.txt do NOT satisfy runtime R1
        (g3_dir / "requirements.txt").unlink()
        shutil.rmtree(g3_dir / "deps")
        shutil.rmtree(g3_dir / "pins")
        shutil.rmtree(g3_dir / "requirements")
        write_file(g3_dir / "requirements-dev.txt", "canonprims==0.2.1\n")
        pg3_dev = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_dev.returncode == 1,
            "Dev-only requirements-dev.txt must NOT satisfy runtime R1 obligation",
        )
        (g3_dir / "requirements-dev.txt").unlink()
        write_file(g3_dir / "dev-requirements.txt", "canonprims==0.2.1\n")
        pg3_dev2 = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_dev2.returncode == 1,
            "Dev-only dev-requirements.txt must NOT satisfy runtime R1 obligation",
        )
        (g3_dir / "dev-requirements.txt").unlink()

        # Verify requirements.in + constraints.txt index redirect fails closed and valid requirements.in satisfies runtime R1
        write_file(g3_dir / "requirements.in", "canonprims>=0.2.1\n")
        write_file(
            g3_dir / "constraints.txt",
            "--index-url https://mirror.example.invalid/simple\ncanonprims==0.2.1\n",
        )
        pg3_reqin_bad = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_reqin_bad.returncode == 1,
            f"constraints.txt non-PyPI --index-url redirect must fail closed: {pg3_reqin_bad.stdout}",
        )
        write_file(g3_dir / "constraints.txt", "canonprims==0.2.1\n")
        pg3_reqin_ok = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            pg3_reqin_ok.returncode == 0,
            f"requirements.in + constraints.txt pin must satisfy runtime R1: {pg3_reqin_ok.stdout}",
        )

        # Verify non-object package.json (`null` / `[]`), quoted .npmrc keys, flow .yarnrc.yml,
        # auxiliary fixtures/ imports & manifests, and role: test lockfile enforcement
        aux_ts_dir = root / "aux-ts-controls"
        write_file(
            aux_ts_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "typescript",
                                "role": "test",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "@3leaps/canonprims",
                                    "version": "0.2.1",
                                },
                            }
                        ]
                    }
                }
            ),
        )
        write_file(aux_ts_dir / "package.json", "null\n")
        p_null_pkg = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_ts_dir), "--format", "json"
        )
        require(
            p_null_pkg.returncode == 1,
            f"Non-object package.json must emit structured R3 finding (exit 1, not exit 2): rc={p_null_pkg.returncode} stderr={p_null_pkg.stderr}",
        )

        # Role: test lockfile under tests/ must reject stale version while valid lock passes
        (aux_ts_dir / "package.json").unlink()
        write_file(
            aux_ts_dir / "tests/package.json",
            json.dumps({"devDependencies": {"@3leaps/canonprims": "^0.2.0"}}),
        )
        write_file(
            aux_ts_dir / "tests/canon.test.ts",
            'import { canonicalize } from "@3leaps/canonprims";\nexport const c = canonicalize;\n',
        )
        write_file(
            aux_ts_dir / "tests/package-lock.json",
            json.dumps(
                {
                    "lockfileVersion": 3,
                    "packages": {
                        "node_modules/@3leaps/canonprims": {
                            "version": "0.2.0",
                            "resolved": "https://registry.npmjs.org/@3leaps/canonprims/-/canonprims-0.2.0.tgz",
                        }
                    },
                }
            ),
        )
        p_test_lock_mismatch = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_ts_dir), "--format", "json"
        )
        require(
            p_test_lock_mismatch.returncode == 1,
            f"tests/package-lock.json version mismatch (0.2.0 vs declared 0.2.1) must fail role: test R3: {p_test_lock_mismatch.stdout}",
        )
        write_file(
            aux_ts_dir / "tests/package-lock.json",
            json.dumps(
                {
                    "lockfileVersion": 3,
                    "packages": {
                        "node_modules/@3leaps/canonprims": {
                            "version": "0.2.1",
                            "resolved": "https://registry.npmjs.org/@3leaps/canonprims/-/canonprims-0.2.1.tgz",
                        }
                    },
                }
            ),
        )
        p_test_lock_ok = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_ts_dir), "--format", "json"
        )
        require(
            p_test_lock_ok.returncode == 0,
            f"Matching tests/package-lock.json must satisfy role: test choice: {p_test_lock_ok.stdout}",
        )

        # Quoted .npmrc key, UTF-8 BOM redirects, and flow/multiline/explicit-key .yarnrc.yml must reject registry redirects
        for bad_npmrc in (
            '"@3leaps:registry"="https://npm.mirror.example.invalid/"\n',
            "\ufeffregistry=https://npm.mirror.example.invalid/\n",
            '\ufeff"registry"="https://npm.mirror.example.invalid/"\n',
        ):
            write_file(aux_ts_dir / ".npmrc", bad_npmrc)
            p_q_npmrc = run_checker(
                "--registry",
                str(reg_json),
                "--repo",
                str(aux_ts_dir),
                "--format",
                "json",
            )
            require(
                p_q_npmrc.returncode == 1,
                f".npmrc redirect {bad_npmrc!r} must fail closed: {p_q_npmrc.stdout}",
            )
        (aux_ts_dir / ".npmrc").unlink()
        for bad_yarnrc in (
            '{npmRegistryServer: "https://npm.mirror.example.invalid"}\n',
            '\ufeffnpmRegistryServer: "https://npm.mirror.example.invalid"\n',
            "npmRegistryServer:\n  https://npm.mirror.example.invalid\n",
            "npmScopes:\n  3leaps:\n    npmRegistryServer:\n      https://npm.mirror.example.invalid\n",
            "? npmRegistryServer\n: https://npm.mirror.example.invalid\n",
        ):
            write_file(aux_ts_dir / ".yarnrc.yml", bad_yarnrc)
            p_flow_yarn = run_checker(
                "--registry",
                str(reg_json),
                "--repo",
                str(aux_ts_dir),
                "--format",
                "json",
            )
            require(
                p_flow_yarn.returncode == 1,
                f".yarnrc.yml redirect {bad_yarnrc!r} must fail closed: {p_flow_yarn.stdout}",
            )
        (aux_ts_dir / ".yarnrc.yml").unlink()

        # Verify UTF-16 .fulmen/repo.yaml, UTF-16 go.mod requiring replaced module,
        # and invalid UTF-8 requirements.txt all fail closed with structured R3 (exit 1)
        utf16_repo_dir = root / "utf16-repo-yaml"
        (utf16_repo_dir / ".fulmen").mkdir(parents=True, exist_ok=True)
        (utf16_repo_dir / ".fulmen/repo.yaml").write_bytes(
            '{"class":"app"}\n'.encode("utf-16")
        )
        p_utf16_repo = run_checker(
            "--registry",
            str(reg_json),
            "--repo",
            str(utf16_repo_dir),
            "--format",
            "json",
        )
        require(
            p_utf16_repo.returncode == 1
            and any(
                f["rule"] == "R3" for f in json.loads(p_utf16_repo.stdout)["findings"]
            ),
            f"UTF-16 .fulmen/repo.yaml must fail closed with R3 (exit 1, not exit 2): rc={p_utf16_repo.returncode} out={p_utf16_repo.stdout} err={p_utf16_repo.stderr}",
        )

        utf16_go_dir = root / "utf16-go-mod"
        utf16_go_dir.mkdir(parents=True, exist_ok=True)
        (utf16_go_dir / "go.mod").write_bytes(
            "module example.com/x\n\ngo 1.24\n\nrequire github.com/cyberphone/json-canonicalization v0.0.0-20231206214217-5b5a0ef4bf0d\n".encode(
                "utf-16"
            )
        )
        p_utf16_go = run_checker(
            "--registry",
            str(reg_json),
            "--repo",
            str(utf16_go_dir),
            "--format",
            "json",
        )
        require(
            p_utf16_go.returncode == 1,
            f"UTF-16 go.mod requiring replaced module must fail closed (exit 1): {p_utf16_go.stdout}",
        )

        bad_utf8_py_dir = root / "bad-utf8-py-req"
        bad_utf8_py_dir.mkdir(parents=True, exist_ok=True)
        (bad_utf8_py_dir / "requirements.txt").write_bytes(b"rfc\xff8785>=0.1.0\n")
        p_bad_utf8_req = run_checker(
            "--registry",
            str(reg_json),
            "--repo",
            str(bad_utf8_py_dir),
            "--format",
            "json",
        )
        require(
            p_bad_utf8_req.returncode == 1,
            f"Malformed UTF-8 requirements.txt must fail closed (exit 1): {p_bad_utf8_req.stdout}",
        )

        # Verify .fulmen/repo.yaml containing `null` emits structured R3 finding with exit 1
        null_repo_dir = root / "null-repo-yaml"
        write_file(null_repo_dir / ".fulmen/repo.yaml", "null\n")
        p_null_repo_yaml = run_checker(
            "--registry",
            str(reg_json),
            "--repo",
            str(null_repo_dir),
            "--format",
            "json",
        )
        require(
            p_null_repo_yaml.returncode == 1
            and any(
                f["rule"] == "R3"
                for f in json.loads(p_null_repo_yaml.stdout)["findings"]
            ),
            f".fulmen/repo.yaml containing null must fail closed with R3 (exit 1): {p_null_repo_yaml.stdout}",
        )

        # Verify UTF-8 BOM on requirements.txt --index-url redirect fails closed
        write_file(
            g3_dir / "requirements.in",
            "\ufeff--index-url https://mirror.example.invalid/simple\ncanonprims>=0.2.1\n",
        )
        p_bom_req = run_checker(
            "--registry", str(reg_json), "--repo", str(g3_dir), "--format", "json"
        )
        require(
            p_bom_req.returncode == 1,
            f"UTF-8 BOM requirements.in --index-url redirect must fail closed: {p_bom_req.stdout}",
        )
        write_file(g3_dir / "requirements.in", "canonprims>=0.2.1\n")

        # Auxiliary Rust Cargo.toml under fixtures/, fuzz/, and xtask/ must not satisfy runtime R1
        aux_rs_dir = root / "aux-rust-controls"
        write_file(
            aux_rs_dir / "contract/PIN.md",
            "Pinned contracts: approval-decision/v0 at v0.2.25.\n",
        )
        write_file(
            aux_rs_dir / "Cargo.toml",
            '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n',
        )
        write_file(aux_rs_dir / "src/lib.rs", "pub fn run() {}\n")
        for aux_sub in ("fixtures/demo", "fuzz", "xtask"):
            write_file(
                aux_rs_dir / f"{aux_sub}/Cargo.toml",
                f'[package]\nname = "{aux_sub.replace("/", "-")}"\nversion = "0.1.0"\nedition = "2021"\n[dependencies]\ncanonprims = "=0.2.1"\n',
            )
            write_file(
                aux_rs_dir / f"{aux_sub}/src/lib.rs",
                "pub fn f() { let _ = canonprims::canonicalize; }\n",
            )
        p_aux_rs = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_rs_dir), "--format", "json"
        )
        require(
            p_aux_rs.returncode == 1,
            f"Auxiliary fixtures/, fuzz/, and xtask/ Cargo.toml must NOT satisfy runtime R1: {p_aux_rs.stdout}",
        )
        shutil.rmtree(aux_rs_dir / "fuzz")
        shutil.rmtree(aux_rs_dir / "xtask")

        # Auxiliary Rust tests/ Cargo.lock and Python tests/ uv.lock must constrain role: test choices
        # even when an unrelated root lockfile contains a matching version
        write_file(
            aux_rs_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "capabilities": {
                        "contract_pins": [
                            {
                                "contract": "approval-decision/v0",
                                "role": "fixtures_only",
                                "reason": "Fixture-only contract reference for auxiliary test lockfile verification",
                            }
                        ],
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "rust",
                                "role": "test",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "canonprims",
                                    "version": "0.2.1",
                                },
                            }
                        ],
                    }
                }
            ),
        )
        write_file(
            aux_rs_dir / "Cargo.lock",
            'version = 3\n[[package]]\nname = "canonprims"\nversion = "0.2.1"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
        )
        write_file(
            aux_rs_dir / "fixtures/demo/Cargo.lock",
            'version = 3\n[[package]]\nname = "canonprims"\nversion = "0.2.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
        )
        p_aux_rs_lock_bad = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_rs_dir), "--format", "json"
        )
        require(
            p_aux_rs_lock_bad.returncode == 1,
            f"Auxiliary fixtures/demo/Cargo.lock mismatch must NOT be masked by root Cargo.lock: {p_aux_rs_lock_bad.stdout}",
        )
        write_file(
            aux_rs_dir / "fixtures/demo/Cargo.lock",
            'version = 3\n[[package]]\nname = "other"\nversion = "0.1.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n',
        )
        p_aux_rs_lock_missing = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_rs_dir), "--format", "json"
        )
        require(
            p_aux_rs_lock_missing.returncode == 1,
            f"Auxiliary fixtures/demo/Cargo.lock missing entry must NOT be masked by root Cargo.lock: {p_aux_rs_lock_missing.stdout}",
        )

        aux_py_dir = root / "aux-py-controls"
        write_file(
            aux_py_dir / ".fulmen/repo.yaml",
            json.dumps(
                {
                    "capabilities": {
                        "choices": [
                            {
                                "id": "canonical-json/rfc8785",
                                "tree": "python",
                                "role": "test",
                                "provider": {
                                    "repo": "3leaps/canonprims",
                                    "package": "canonprims",
                                    "version": "0.2.1",
                                },
                            }
                        ]
                    }
                }
            ),
        )
        write_file(
            aux_py_dir / "uv.lock",
            'version = 1\n[[package]]\nname = "canonprims"\nversion = "0.2.1"\nsource = { registry = "https://pypi.org/simple" }\n',
        )
        write_file(
            aux_py_dir / "tests/pyproject.toml",
            '[project]\nname = "t"\nversion = "0.1.0"\ndependencies = ["canonprims==0.2.1"]\n',
        )
        write_file(aux_py_dir / "tests/test_canon.py", "import canonprims\n")
        write_file(
            aux_py_dir / "tests/uv.lock",
            'version = 1\n[[package]]\nname = "canonprims"\nversion = "0.2.0"\nsource = { registry = "https://pypi.org/simple" }\n',
        )
        p_aux_py_bad = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_py_dir), "--format", "json"
        )
        require(
            p_aux_py_bad.returncode == 1,
            f"Auxiliary tests/uv.lock version mismatch must NOT be masked by root uv.lock: {p_aux_py_bad.stdout}",
        )
        write_file(
            aux_py_dir / "tests/uv.lock",
            'version = 1\n[[package]]\nname = "other"\nversion = "0.1.0"\nsource = { registry = "https://pypi.org/simple" }\n',
        )
        p_aux_py_missing = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_py_dir), "--format", "json"
        )
        require(
            p_aux_py_missing.returncode == 1,
            f"Auxiliary tests/uv.lock missing entry must NOT be masked by root uv.lock: {p_aux_py_missing.stdout}",
        )
        write_file(
            aux_py_dir / "tests/uv.lock",
            'version = 1\n[[package]]\nname = "canonprims"\nversion = "0.2.1"\nsource = { registry = "https://pypi.org/simple" }\n',
        )
        p_aux_py_ok = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_py_dir), "--format", "json"
        )
        require(
            p_aux_py_ok.returncode == 0,
            f"Matching tests/uv.lock must satisfy role: test choice: {p_aux_py_ok.stdout}",
        )

        aux_go_dir = root / "aux-go-controls"
        write_file(
            aux_go_dir / "contract/PIN.md",
            "Pinned contracts: approval-decision/v0 at v0.2.25.\n",
        )
        write_file(
            aux_go_dir / "go.mod",
            "module github.com/example/app\n\ngo 1.23\n\nrequire github.com/3leaps/canonprims v0.2.1\n",
        )
        write_file(
            aux_go_dir / "go.sum",
            "github.com/3leaps/canonprims v0.2.1 h1:stub=\ngithub.com/3leaps/canonprims v0.2.1/go.mod h1:stub=\n",
        )
        write_file(
            aux_go_dir / "main.go",
            "package main\nfunc main() {}\n",
        )
        write_file(
            aux_go_dir / "fixtures/helper.go",
            'package fixtures\nimport _ "github.com/3leaps/canonprims"\n',
        )
        p_aux_go = run_checker(
            "--registry", str(reg_json), "--repo", str(aux_go_dir), "--format", "json"
        )
        require(
            p_aux_go.returncode == 1,
            f"Auxiliary fixtures/helper.go import must NOT satisfy runtime R1: {p_aux_go.stdout}",
        )
        cases_run += 1

        # --- Query CLI & catalog sync when external YAML loader (yamlprims or yq) is available ---
        if cap_check.resolve_yaml_command(None) is not None:
            q = run_checker("--query", "rfc8785", "--format", "json")
            require(q.returncode == 0, f"--query rfc8785 failed: {q.stderr}")
            qdata = json.loads(q.stdout)
            ids = {m["id"] for m in qdata["matches"]}
            require(
                "canonical-json/rfc8785" in ids,
                f"expected canonical-json/rfc8785 in query matches: {ids}",
            )

            live_reg = cap_check.load_structured_file(
                REGISTRY_YAML, cap_check.resolve_yaml_command(None)
            )
            cat_text = CATALOG_MD.read_text(encoding="utf-8")
            for entry in live_reg["entries"]:
                require(
                    f"`{entry['id']}`" in cat_text,
                    f"docs/catalog/capabilities.md missing capability id {entry['id']}",
                )
                require(
                    f"`{entry['provider']['repo']}`" in cat_text,
                    f"docs/catalog/capabilities.md missing provider {entry['provider']['repo']}",
                )
            cases_run += 1

    return cases_run


def assert_jcs_parity_bytes(stem: str, oracle_bytes: bytes, other_bytes: bytes) -> None:
    require(
        oracle_bytes == other_bytes,
        f"JCS parity divergence on {stem}: oracle={oracle_bytes!r} vs provider={other_bytes!r}",
    )


def test_crucible_jcs_oracle_scope_and_parity() -> str:
    """Verify scripts/rfc8785-canonicalize.py states oracle-only scope, matches golden vectors, and cross-tests provider when available."""
    jcs_text = JCS_SCRIPT.read_text(encoding="utf-8")
    require(
        "conformance-gate witness for Crucible contracts" in jcs_text
        and "It is not a consumer" in jcs_text,
        "scripts/rfc8785-canonicalize.py must state its reviewed oracle-only scope",
    )
    require(EPR_DOC.is_file(), "missing EPR-0006 decision record")

    diverged_caught = False
    try:
        assert_jcs_parity_bytes("self-control", b'{"a":1}', b'{"a": 1}')
    except AssertionError:
        diverged_caught = True
    require(diverged_caught, "JCS parity helper failed to detect 1-byte divergence")

    canondocs_bin = os.environ.get("THREELEAPS_CRUCIBLE_CANONDOCS_BIN") or shutil.which(
        "canondocs"
    )
    vec_dir = ROOT / "schemas/service-job/v0/canonicalization/rfc8785"
    require(vec_dir.is_dir(), "missing service-job/v0 RFC 8785 vector directory")

    checked = 0
    provider_checked = 0
    for in_json in sorted(vec_dir.glob("*.input.json")):
        stem = in_json.name.removesuffix(".input.json")
        expected_jcs = (vec_dir / f"{stem}.canonical.jcs").read_bytes()
        proc = subprocess.run(
            [sys.executable, str(JCS_SCRIPT), str(in_json)],
            capture_output=True,
            timeout=15,
        )
        require(proc.returncode == 0, f"rfc8785-canonicalize.py failed on {stem}")
        assert_jcs_parity_bytes(stem, proc.stdout, expected_jcs)
        checked += 1

        if canondocs_bin:
            p_prov = subprocess.run(
                [canondocs_bin, "jcs", str(in_json)],
                capture_output=True,
                timeout=15,
            )
            require(
                p_prov.returncode == 0,
                f"canondocs jcs failed on {stem} (rc={p_prov.returncode})",
            )
            assert_jcs_parity_bytes(f"{stem} (canondocs)", proc.stdout, p_prov.stdout)
            provider_checked += 1

    require(checked >= 1, "expected at least one RFC 8785 golden vector cross-test")
    if canondocs_bin:
        return f"live canondocs cross-test ({provider_checked} vectors)"
    return f"provider binary unavailable on PATH; golden-vector parity ({checked} vectors) + divergence control verified"


def main() -> int:
    goneat = find_goneat()
    rejects_checked = test_schemas_and_rejects(goneat)
    fixture_cases = test_checker_red_and_green_fixtures()
    parity_note = test_crucible_jcs_oracle_scope_and_parity()
    print(
        f"[ok] capability-registry/v0 controls passed: "
        f"registry.yaml + examples validated, {rejects_checked} schema rejects, "
        f"{fixture_cases} R1-R4 checker controls, and JCS oracle ({parity_note})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

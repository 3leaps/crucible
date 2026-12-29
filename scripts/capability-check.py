#!/usr/bin/env python3
"""Reference capability-reuse checker and query tool (EPR-0006).

Standard-library Python 3.11+ only. Contains NO custom YAML parser: structured
YAML files (registry.yaml, additive overlays, .fulmen/repo.yaml) are either
parsed as JSON-compatible text or converted to JSON via an external qualified
YAML-to-JSON command (--yaml-cmd, defaulting to `yamlprims dump --ijson --` or
`yq -o=json --` when available on PATH).

Rules evaluated on a target repository (--repo PATH):
  R1 (blocking): Contract-derived capability need without provider in any active
     language tree (even when .fulmen/repo.yaml has no capabilities block).
     Verifies non-test imports and SemVer/lockfile resolution across Go, Rust,
     Python, and TypeScript. A contract pin marks the repo as an implementer by
     default unless declared fixtures_only with a reason.
  R2 (blocking): Manifest depends on a third-party package listed under an
     entry's `replaces` without a valid role-matching reviewed exception.
  R3 (blocking): .fulmen/repo.yaml declaration or repository symlink layout
     violates schema/enum rules or disagrees with manifests, lockfiles,
     imports, or files on disk.
  R4 (advisory): Source signal scan for references/identifiers when provider is
     absent and no valid exception covers the capability, plus bootstrap notes
     when a physically present tree is skipped as planned.
"""

from __future__ import annotations

import argparse
import ast
import configparser
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY = ROOT / "config/capabilities/registry.yaml"

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE_OR_TOOL = 2

CONTRACT_TOKEN_RE = re.compile(r"\b([a-z0-9]+(?:-[a-z0-9]+)*/v[0-9]+)\b")
CAP_ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*/[a-z0-9][a-z0-9._-]*$")
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PROV_VER_RE = re.compile(r"^(v?[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?|[0-9a-f]{40})$")
CONTRACT_ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*/v[0-9]+$")
FULL_SEMVER_RE = re.compile(
    r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
PARTIAL_SEMVER_RE = re.compile(
    r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+.*)?$"
)
PY_PRE_RE = re.compile(
    r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[._-]?(a|alpha|b|beta|rc|c|pre|preview|dev)(\d*))?$",
    re.IGNORECASE,
)
GO_IMPORT_SINGLE_RE = re.compile(r'^\s*import\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"')
GO_QUOTED_STR_RE = re.compile(r'"([^"]+)"')

VALID_TREES = frozenset({"go", "rust", "python", "typescript", "cli"})
VALID_ROLES = frozenset({"runtime", "tool", "test"})
VALID_EXCEPTION_KINDS = frozenset(
    {
        "missing_language",
        "cgo_boundary",
        "provider_unreleased",
        "deliberate_independence",
    }
)
VALID_PIN_ROLES = frozenset({"implementer", "fixtures_only"})

KNOWN_NON_CONTRACTS = frozenset(
    {
        "taxonomy/v0",
        "capability-registry/v0",
        "agentic/v0",
        "ailink/v0",
        "auth/v0",
        "classifiers/v0",
        "foundation/v0",
        "no-links/v0",
        "containment/v0",
        "canonical-json/v0",
    }
)

SKIP_WALK_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "target",
        "node_modules",
        "vendor",
        ".venv",
        "venv",
        "dist",
        "build",
        ".build",
        ".next",
        ".turbo",
        ".svelte-kit",
        ".tox",
        ".nox",
        ".cache",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
    }
)


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: tuple[int | str, ...] = ()

    @property
    def core(self) -> tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    @property
    def is_prerelease(self) -> bool:
        return len(self.prerelease) > 0

    def _cmp(self, other: SemVer) -> int:
        if self.core != other.core:
            return -1 if self.core < other.core else 1
        if not self.prerelease and not other.prerelease:
            return 0
        if not self.prerelease:
            return 1
        if not other.prerelease:
            return -1
        for a, b in zip(self.prerelease, other.prerelease):
            if a == b:
                continue
            a_int = isinstance(a, int)
            b_int = isinstance(b, int)
            if a_int and b_int:
                return -1 if int(a) < int(b) else 1
            if a_int != b_int:
                return -1 if a_int else 1
            return -1 if str(a) < str(b) else 1
        if len(self.prerelease) == len(other.prerelease):
            return 0
        return -1 if len(self.prerelease) < len(other.prerelease) else 1

    def __lt__(self, other: SemVer) -> bool:
        return self._cmp(other) < 0

    def __le__(self, other: SemVer) -> bool:
        return self._cmp(other) <= 0

    def __gt__(self, other: SemVer) -> bool:
        return self._cmp(other) > 0

    def __ge__(self, other: SemVer) -> bool:
        return self._cmp(other) >= 0


def _parse_prerelease_parts(raw_pre: str | None) -> tuple[int | str, ...]:
    if not raw_pre:
        return ()
    parts: list[int | str] = []
    for seg in raw_pre.split("."):
        if seg.isdigit():
            parts.append(int(seg))
        else:
            parts.append(seg)
    return tuple(parts)


def parse_full_semver(raw: str | None) -> SemVer | None:
    if not raw:
        return None
    s = raw.strip()
    m = FULL_SEMVER_RE.match(s)
    if m:
        return SemVer(
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            _parse_prerelease_parts(m.group(4)),
        )
    mp = PY_PRE_RE.match(s)
    if mp:
        pre_tag = mp.group(4)
        pre_num = mp.group(5)
        pre_tuple: tuple[int | str, ...] = ()
        if pre_tag:
            pre_tuple = (
                (pre_tag.lower(), int(pre_num)) if pre_num else (pre_tag.lower(), 0)
            )
        return SemVer(
            int(mp.group(1)),
            int(mp.group(2) or 0),
            int(mp.group(3) or 0),
            pre_tuple,
        )
    return None


def is_go_pseudoversion(raw: str | None) -> bool:
    if not raw:
        return False
    return bool(
        re.match(r"^v?\d+\.\d+\.\d+-(?:0\.)?\d{14}-[0-9a-f]{12,}$", raw.strip())
    )


def version_satisfies_min(found: str | None, min_ver: str | None) -> bool:
    if not min_ver:
        return True
    if not found:
        return False
    want_sv = parse_full_semver(min_ver)
    got_sv = parse_full_semver(found)
    if want_sv is None or got_sv is None:
        return False
    if is_go_pseudoversion(found) and got_sv.core <= want_sv.core:
        return False
    return got_sv >= want_sv


def _parse_partial_semver(
    raw: str,
) -> tuple[int, int | None, int | None, tuple[int | str, ...]] | None:
    s = raw.strip()
    m = PARTIAL_SEMVER_RE.match(s)
    if m:
        return (
            int(m.group(1)),
            int(m.group(2)) if m.group(2) is not None else None,
            int(m.group(3)) if m.group(3) is not None else None,
            _parse_prerelease_parts(m.group(4)),
        )
    mp = PY_PRE_RE.match(s)
    if mp:
        pre_tag = mp.group(4)
        pre_num = mp.group(5)
        pre_tuple: tuple[int | str, ...] = ()
        if pre_tag:
            pre_tuple = (
                (pre_tag.lower(), int(pre_num)) if pre_num else (pre_tag.lower(), 0)
            )
        return (
            int(mp.group(1)),
            int(mp.group(2)) if mp.group(2) is not None else None,
            int(mp.group(3)) if mp.group(3) is not None else None,
            pre_tuple,
        )
    return None


def _cargo_pred_info(
    pred: str, *, bare_is_exact: bool = False
) -> tuple[str, int, int | None, int | None, tuple[int | str, ...]] | None:
    s = pred.strip()
    if not s or s in ("*", "x", "X"):
        return ("*", 0, None, None, ())
    op = "=" if bare_is_exact else "^"
    explicit_op = False
    for prefix in (">=", "<=", "=", ">", "<", "~", "^"):
        if s.startswith(prefix):
            op = prefix
            s = s[len(prefix) :].strip()
            explicit_op = True
            break
    # Handle npm wildcard segments like 0.2.x or 0.*
    s_clean = re.sub(r"\.[xX*](?:\.[xX*])?$", "", s)
    parsed = _parse_partial_semver(s_clean)
    if parsed is None:
        return None
    maj, min_opt, pat_opt, pre = parsed
    if bare_is_exact and not explicit_op and (min_opt is None or pat_opt is None):
        # Partial bare version in npm (e.g. "0.2" or "0.2.x") behaves as tilde/prefix range
        op = "~" if min_opt is not None else "="
    return (op, maj, min_opt, pat_opt, pre)


def _semver_pred_matches_numeric(
    info: tuple[str, int, int | None, int | None, tuple[int | str, ...]],
    ver: SemVer,
) -> bool:
    op, maj, min_opt, pat_opt, pre = info
    if op == "*":
        return True
    minor = min_opt if min_opt is not None else 0
    patch = pat_opt if pat_opt is not None else 0
    bound = SemVer(maj, minor, patch, pre)

    if op == "=":
        if min_opt is None:
            return ver.major == maj
        if pat_opt is None:
            return ver.major == maj and ver.minor == minor
        return ver == bound
    if op == ">=":
        return ver >= bound
    if op == ">":
        if min_opt is None:
            return ver.core >= (maj + 1, 0, 0)
        if pat_opt is None:
            return ver.core >= (maj, minor + 1, 0)
        return ver > bound
    if op == "<=":
        if min_opt is None:
            return ver.core < (maj + 1, 0, 0)
        if pat_opt is None:
            return ver.core < (maj, minor + 1, 0)
        return ver <= bound
    if op == "<":
        if pat_opt is None:
            upper_core = (maj, 0, 0) if min_opt is None else (maj, minor, 0)
            return ver.core < upper_core
        return ver < bound
    if op == "~":
        upper_core = (maj + 1, 0, 0) if min_opt is None else (maj, minor + 1, 0)
        return ver >= bound and ver.core < upper_core
    # Caret (^)
    if maj > 0:
        upper_core = (maj + 1, 0, 0)
    elif min_opt is None:
        upper_core = (1, 0, 0)
    elif minor > 0:
        upper_core = (0, minor + 1, 0)
    elif pat_opt is None:
        upper_core = (0, 1, 0)
    else:
        upper_core = (0, 0, patch + 1)
    return ver >= bound and ver.core < upper_core


def _conjunction_matches_semver(
    infos: list[tuple[str, int, int | None, int | None, tuple[int | str, ...]]],
    ver: SemVer,
) -> bool:
    if not infos:
        return False
    if not all(_semver_pred_matches_numeric(inf, ver) for inf in infos):
        return False
    if ver.is_prerelease:
        # Cargo & npm prerelease eligibility operates at the conjunction level:
        # at least one comparator in the conjunction must specify a prerelease tag
        # on the exact same (major, minor, patch) tuple.
        has_matching_pre = any(
            bool(inf[4]) and (inf[1], inf[2] or 0, inf[3] or 0) == ver.core
            for inf in infos
        )
        if not has_matching_pre:
            return False
    return True


def _generate_dense_semver_witnesses(
    boundaries: list[SemVer], extra_steps: int = 4
) -> set[SemVer]:
    """Generate boundary, successor, and midpoint SemVer/PEP440 witnesses across all intervals."""
    cands: set[SemVer] = {
        SemVer(0, 0, 0),
        SemVer(0, 0, 0, (0,)),
        SemVer(0, 0, 0, ("a", 0)),
    }
    sorted_b = sorted(set(boundaries))
    for b in sorted_b:
        cands.add(b)
        cands.add(SemVer(b.major, b.minor, b.patch))
        cands.add(SemVer(b.major, b.minor, b.patch, (0,)))
        cands.add(SemVer(b.major, b.minor, b.patch, ("a", 0)))
        cands.add(SemVer(b.major, b.minor, max(0, b.patch - 1)))
        cands.add(SemVer(b.major, max(0, b.minor - 1), 999))
        cands.add(SemVer(max(0, b.major - 1), 999, 999))
        for d in range(1, extra_steps + 1):
            cands.add(SemVer(b.major, b.minor, b.patch + d))
            cands.add(SemVer(b.major, b.minor, b.patch, (*b.prerelease, d - 1)))
            if b.prerelease:
                last = b.prerelease[-1]
                prefix = b.prerelease[:-1]
                if isinstance(last, int):
                    cands.add(SemVer(b.major, b.minor, b.patch, (*prefix, last + d)))
                else:
                    cands.add(
                        SemVer(b.major, b.minor, b.patch, (*prefix, f"{last}0", d))
                    )
        cands.add(SemVer(b.major, b.minor + 1, 0))
        cands.add(SemVer(b.major + 1, 0, 0))

    # Also generate explicit in-between witnesses for every adjacent pair sharing core
    for left, right in zip(sorted_b, sorted_b[1:]):
        if left.core == right.core and left.prerelease and left < right:
            lp = left.prerelease
            rp = right.prerelease
            # Increment trailing integer or step tag ('a' -> 'b' -> 'rc')
            if isinstance(lp[-1], int):
                for step in range(1, extra_steps + 2):
                    cands.add(
                        SemVer(
                            left.major,
                            left.minor,
                            left.patch,
                            (*lp[:-1], lp[-1] + step),
                        )
                    )
            for tag in ("a", "b", "rc"):
                for num in range(0, extra_steps + 2):
                    cands.add(SemVer(left.major, left.minor, left.patch, (tag, num)))
            # Appending .0/.1 after lp lies strictly between lp and rp whenever lp is not a prefix of rp ending in 0
            for d in range(0, extra_steps + 1):
                cands.add(SemVer(left.major, left.minor, left.patch, (*lp, d)))
            if rp and len(rp) > len(lp) and rp[: len(lp)] == lp:
                nxt = rp[len(lp)]
                if isinstance(nxt, int) and nxt > 0:
                    cands.add(
                        SemVer(left.major, left.minor, left.patch, (*lp, nxt - 1))
                    )
                elif isinstance(nxt, str):
                    cands.add(SemVer(left.major, left.minor, left.patch, (*lp, 0)))
    return cands


def cargo_req_matches_version(req_str: str, ver_str: str) -> bool:
    if req_str.startswith(("path:", "git:")):
        return False
    sv = parse_full_semver(ver_str)
    if sv is None:
        return False
    parts = [p.strip() for p in req_str.split(",") if p.strip()]
    if not parts:
        return False
    infos = [_cargo_pred_info(p, bare_is_exact=False) for p in parts]
    if any(inf is None for inf in infos):
        return False
    return _conjunction_matches_semver([inf for inf in infos if inf is not None], sv)


def _conjunction_satisfies_min(
    infos: list[tuple[str, int, int | None, int | None, tuple[int | str, ...]]],
    min_ver: str | None,
) -> bool:
    min_sv = parse_full_semver(min_ver) if min_ver else SemVer(0, 0, 0)
    if min_ver and min_sv is None:
        return False
    assert min_sv is not None

    boundaries: list[SemVer] = [min_sv]
    for _, maj, min_opt, pat_opt, pre in infos:
        mn = min_opt or 0
        pt = pat_opt or 0
        boundaries.append(SemVer(maj, mn, pt, pre))
        boundaries.append(SemVer(maj, mn, pt))

    probes = _generate_dense_semver_witnesses(boundaries, extra_steps=len(infos) + 3)
    if min_ver:
        if any(
            cand < min_sv and _conjunction_matches_semver(infos, cand)
            for cand in probes
        ):
            return False
    return any(
        (cand >= min_sv if min_ver else True)
        and _conjunction_matches_semver(infos, cand)
        for cand in probes
    )


def cargo_req_satisfies_min_without_lock(
    req_str: str, min_ver: str | None
) -> tuple[bool, str | None]:
    """Validate Cargo requirement range against min_ver and return (ok, exact_pin_if_any)."""
    if req_str.startswith(("path:", "git:", "registry:")):
        return False, None
    parts = [p.strip() for p in req_str.split(",") if p.strip()]
    if not parts:
        return False, None

    exact_pin: str | None = None
    if len(parts) == 1 and parts[0].startswith("="):
        raw_eq = parts[0][1:].strip()
        if parse_full_semver(raw_eq) is not None:
            exact_pin = raw_eq

    infos_raw = [_cargo_pred_info(p, bare_is_exact=False) for p in parts]
    if any(inf is None for inf in infos_raw):
        return False, exact_pin
    infos = [inf for inf in infos_raw if inf is not None]
    return _conjunction_satisfies_min(infos, min_ver), exact_pin


def _py_single_pred_matches(clause: str, ver: SemVer) -> bool:
    c = clause.strip()
    if not c:
        return True
    for op in ("===", "==", "!=", "~=", ">=", "<=", ">", "<"):
        if c.startswith(op):
            rhs = c[len(op) :].strip()
            parsed = _parse_partial_semver(rhs)
            if parsed is None:
                return False
            maj, min_opt, pat_opt, pre = parsed
            mn = min_opt or 0
            pt = pat_opt or 0
            bound = SemVer(maj, mn, pt, pre)
            if op in ("==", "==="):
                return ver == bound
            if op == "!=":
                return ver != bound
            if op == ">=":
                return ver >= bound
            if op == "<=":
                return ver <= bound
            if op == ">":
                return ver > bound
            if op == "<":
                return ver < bound
            if op == "~=":
                upper = (
                    SemVer(maj + 1, 0, 0) if pat_opt is None else SemVer(maj, mn + 1, 0)
                )
                return bound <= ver < upper
    return False


def python_spec_satisfies_min(
    spec_str: str, min_ver: str | None
) -> tuple[bool, str | None]:
    """Validate PEP 508 version specifier interval and return (ok, exact_pin_if_any)."""
    s = spec_str.strip().split(";", 1)[0].strip()
    if s.startswith("[") and "]" in s:
        s = s.split("]", 1)[1].strip()

    if not s or s == "any":
        return (min_ver is None), None

    clauses = [c.strip() for c in s.split(",") if c.strip()]
    if not clauses:
        return (min_ver is None), None

    min_sv = parse_full_semver(min_ver) if min_ver else SemVer(0, 0, 0)
    if min_ver and min_sv is None:
        return False, None
    assert min_sv is not None

    boundaries: list[SemVer] = [min_sv]
    neq_count = 0
    eq_pins: list[tuple[str, SemVer]] = []
    for c in clauses:
        for op in ("===", "==", "!=", "~=", ">=", "<=", ">", "<"):
            if c.startswith(op):
                rhs = c[len(op) :].strip()
                if op == "!=":
                    neq_count += 1
                if op in ("===", "==") and "*" not in rhs:
                    full_eq = parse_full_semver(rhs)
                    if full_eq is not None:
                        eq_pins.append((rhs, full_eq))
                parsed = _parse_partial_semver(rhs)
                if parsed is None:
                    return False, None
                maj, min_opt, pat_opt, pre = parsed
                mn = min_opt or 0
                pt = pat_opt or 0
                boundaries.append(SemVer(maj, mn, pt, pre))
                boundaries.append(SemVer(maj, mn, pt))
                break
        else:
            return False, None

    if eq_pins:
        raw_eq, eq_sv = eq_pins[0]
        if not all(_py_single_pred_matches(c, eq_sv) for c in clauses):
            return False, None
        return ((eq_sv >= min_sv) if min_ver else True), raw_eq

    exact_pin: str | None = None
    probes = _generate_dense_semver_witnesses(boundaries, extra_steps=neq_count + 4)
    if min_ver:
        below_admitted = any(
            cand < min_sv and all(_py_single_pred_matches(c, cand) for c in clauses)
            for cand in probes
        )
        if below_admitted:
            return False, exact_pin
    satisfiable = any(
        (cand >= min_sv if min_ver else True)
        and all(_py_single_pred_matches(c, cand) for c in clauses)
        for cand in probes
    )
    return satisfiable, exact_pin


def _npm_branch_to_infos(
    branch: str,
) -> list[tuple[str, int, int | None, int | None, tuple[int | str, ...]]] | None:
    # Expand npm hyphen range `A - B` -> `>=A <=B` and normalize whitespace after comparator operators
    expanded = re.sub(
        r"(\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.-]+)?)\s+-\s+(\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.-]+)?)",
        r">=\1 <=\2",
        branch.strip(),
    )
    expanded = re.sub(r"([><=~^]+)\s+", r"\1", expanded)
    tokens = [
        t.strip()
        for t in re.split(r"(?:,|\s+)(?=[>=<~^0-9*xX])", expanded)
        if t.strip()
    ]
    if not tokens:
        return None
    infos: list[tuple[str, int, int | None, int | None, tuple[int | str, ...]]] = []
    for tok in tokens:
        inf = _cargo_pred_info(tok, bare_is_exact=True)
        if inf is None:
            return None
        infos.append(inf)
    return infos


def ts_spec_matches_version(spec_str: str, ver_str: str) -> bool:
    """Check if npm semver range spec_str admits ver_str (bare X.Y.Z is exact =X.Y.Z)."""
    sv = parse_full_semver(ver_str)
    if sv is None:
        return False
    branches = [b.strip() for b in spec_str.split("||") if b.strip()]
    if not branches:
        return False
    for branch in branches:
        infos = _npm_branch_to_infos(branch)
        if infos is not None and _conjunction_matches_semver(infos, sv):
            return True
    return False


def ts_spec_satisfies_min(
    spec_str: str, min_ver: str | None
) -> tuple[bool, str | None]:
    """Validate npm dependency range against min_ver and return (ok, exact_pin_if_any)."""
    s = spec_str.strip()
    if s.startswith(
        (
            "workspace:",
            "file:",
            "link:",
            "portal:",
            "patch:",
            "npm:",
            "git+",
            "git:",
            "http:",
            "https:",
            "github:",
        )
    ):
        return False, None
    if not s or s in ("*", "latest", "x", "X"):
        return (min_ver is None), None

    branches = [b.strip() for b in s.split("||") if b.strip()]
    if not branches:
        return False, None

    exact_pin: str | None = None
    if len(branches) == 1:
        b0 = branches[0]
        raw_exact = (
            b0[1:].strip() if b0.startswith("=") and not b0.startswith("==") else b0
        )
        if (
            not b0.startswith(("^", "~", ">", "<"))
            and " " not in raw_exact
            and "," not in raw_exact
            and parse_full_semver(raw_exact) is not None
        ):
            exact_pin = raw_exact

    for branch in branches:
        infos = _npm_branch_to_infos(branch)
        if infos is None or not _conjunction_satisfies_min(infos, min_ver):
            return False, exact_pin
    return True, exact_pin


def declared_version_matches_actual(declared: str, actual: str | None) -> bool:
    if not actual:
        return False
    d = declared.strip()
    a = actual.strip()
    if re.fullmatch(r"[0-9a-f]{40}", d):
        return d in a or a.endswith(f"-{d[:12]}")
    d_sv = parse_full_semver(d)
    a_sv = parse_full_semver(a)
    if d_sv is not None and a_sv is not None:
        return d_sv == a_sv and d.lstrip("v") == a.lstrip("v")
    return d.lstrip("v") == a.lstrip("v")


def is_in_repo_regular_file(repo_dir: Path, candidate: Path) -> bool:
    """Return True iff candidate is a regular file inside repo_dir with zero symlink hops."""
    try:
        repo_resolved = repo_dir.resolve()
        rel = candidate.relative_to(repo_dir)
    except ValueError:
        try:
            repo_resolved = repo_dir.resolve()
            rel = candidate.relative_to(repo_resolved)
            repo_dir = repo_resolved
        except ValueError:
            return False

    cur = repo_dir
    for part in rel.parts:
        if part in ("", ".", ".."):
            return False
        cur = cur / part
        if os.path.islink(cur):
            return False
    if not cur.is_file():
        return False
    try:
        return cur.resolve().is_relative_to(repo_resolved)
    except ValueError:
        return False


def resolve_in_repo_relative_file(
    repo_dir: Path, base_dir: Path, rel_target: str
) -> Path | None:
    """Resolve a relative include path from base_dir inside repo_dir, allowing contained '..' while refusing any symlink hop or escape."""
    raw = rel_target.strip()
    if (
        not raw
        or "://" in raw
        or raw.startswith(("/", "\\"))
        or "\\" in raw
        or Path(raw).is_absolute()
    ):
        return None
    repo_resolved = repo_dir.resolve()
    try:
        base_rel = base_dir.resolve().relative_to(repo_resolved)
    except ValueError:
        return None
    cur = repo_resolved
    for bpart in base_rel.parts:
        cur = cur / bpart
        if os.path.islink(cur) or not cur.is_dir():
            return None

    for seg in raw.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if cur == repo_resolved:
                return None
            cur = cur.parent
            if not cur.is_relative_to(repo_resolved):
                return None
        else:
            cur = cur / seg
            if os.path.islink(cur):
                return None
    return cur if is_in_repo_regular_file(repo_resolved, cur) else None


AUX_NON_RUNTIME_DIRS = frozenset(
    {
        "test",
        "tests",
        "__tests__",
        "fixtures",
        "examples",
        "benches",
        "fuzz",
        "xtask",
    }
)


def _read_text_bom_aware(
    path: Path,
    rel_label: str,
    symlink_errors: list[str],
) -> str | None:
    """Read well-formed UTF-8 text stripping a leading UTF-8 BOM; fail closed on non-UTF-8 BOMs or invalid UTF-8."""
    raw_b = path.read_bytes()
    if raw_b.startswith(
        (b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00", b"\xfe\xff", b"\xff\xfe")
    ):
        err = f"{rel_label} uses non-UTF-8 BOM encoding (refused)"
        if err not in symlink_errors:
            symlink_errors.append(err)
        return None
    if raw_b.startswith(b"\xef\xbb\xbf"):
        raw_b = raw_b[3:]
    try:
        return raw_b.decode("utf-8")
    except UnicodeDecodeError:
        err = f"{rel_label} contains invalid UTF-8 bytes (refused)"
        if err not in symlink_errors:
            symlink_errors.append(err)
        return None


def _resolve_nearest_ancestor_locks(
    consumer_rel_dir: str,
    locks_by_dir: dict[str, list[tuple[str, dict[str, set[str]]]]],
) -> list[tuple[str, dict[str, set[str]]]]:
    """Return lockfiles at consumer_rel_dir or its nearest locked ancestor up to repository root."""
    cur = consumer_rel_dir.strip("/")
    while cur:
        if cur in locks_by_dir:
            return locks_by_dir[cur]
        cur = cur.rsplit("/", 1)[0] if "/" in cur else ""
    return locks_by_dir.get("", [])


def _is_py_requirements_filename(fn: str, parent_name: str) -> bool:
    """Match pip/pip-tools requirement and constraint files (.txt / .in)."""
    fn_low = fn.lower()
    p_low = parent_name.lower()
    if not fn_low.endswith((".txt", ".in")):
        return False
    if p_low in ("requirements", "constraints"):
        return True
    stem = fn_low.rsplit(".", 1)[0]
    tokens = [t for t in re.split(r"[._-]+", stem) if t]
    return any(t in ("requirements", "constraints") for t in tokens)


def _find_repo_named_files(
    repo_dir: Path,
    target_names: set[str],
    symlink_errors: list[str],
    *,
    skip_test_dirs: bool = False,
    include_py_requirements: bool = False,
) -> list[tuple[Path, str]]:
    """Discover in-repo regular files matching target_names anywhere in repo_dir, failing closed on symlinks."""
    extra_skip = (
        frozenset({"testdata", "tests", "test", "__tests__"})
        if skip_test_dirs
        else frozenset({"testdata"})
    )
    skip = SKIP_WALK_DIRS | extra_skip
    found: list[tuple[Path, str]] = []
    root_str = str(repo_dir)
    for dirpath, dirnames, filenames in os.walk(root_str, followlinks=False):
        parent_name = Path(dirpath).name
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d in skip:
                continue
            full_d = Path(dirpath) / d
            if os.path.islink(full_d):
                rel_d = full_d.relative_to(repo_dir).as_posix()
                err_d = f"{rel_d} directory symlink is refused"
                if err_d not in symlink_errors:
                    symlink_errors.append(err_d)
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fn in sorted(filenames):
            is_req_match = include_py_requirements and _is_py_requirements_filename(
                fn, parent_name
            )
            if fn not in target_names and not is_req_match:
                continue
            full_f = Path(dirpath) / fn
            rel_f = full_f.relative_to(repo_dir).as_posix()
            if not is_in_repo_regular_file(repo_dir, full_f):
                err_f = (
                    f"{rel_f} must be an in-repository regular file (symlink refused)"
                )
                if err_f not in symlink_errors:
                    symlink_errors.append(err_f)
            else:
                found.append((full_f, rel_f))
    return found


def iter_repo_files(
    repo_dir: Path,
    *,
    suffixes: set[str] | None = None,
    filename: str | None = None,
    extra_skip_dirs: frozenset[str] = frozenset(),
) -> Iterator[Path]:
    """Walk repo_dir without following directory or file symlinks, pruning build/cache trees."""
    skip = SKIP_WALK_DIRS | extra_skip_dirs
    root_str = str(repo_dir)
    for dirpath, dirnames, filenames in os.walk(root_str, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in skip and not os.path.islink(os.path.join(dirpath, d))
        )
        for fn in sorted(filenames):
            if filename is not None and fn != filename:
                continue
            full = Path(dirpath) / fn
            if os.path.islink(full):
                continue
            if suffixes is not None and full.suffix not in suffixes:
                continue
            if is_in_repo_regular_file(repo_dir, full):
                yield full


def is_safe_repo_record_file(repo_dir: Path, record_rel: str) -> bool:
    """Verify record_rel is a clean relative .md regular file strictly inside repo_dir."""
    rec = record_rel.strip()
    if not rec or rec.startswith(("/", "\\")) or "\\" in rec or not rec.endswith(".md"):
        return False
    parts = rec.split("/")
    if any(
        not p or p in (".", "..") or not re.match(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$", p)
        for p in parts
    ):
        return False
    return is_in_repo_regular_file(repo_dir, repo_dir / rec)


def resolve_yaml_command(yaml_cmd_opt: str | None) -> list[str] | None:
    if yaml_cmd_opt == "none":
        return None
    if yaml_cmd_opt:
        return shlex.split(yaml_cmd_opt)
    yp = shutil.which("yamlprims")
    if yp:
        return [yp, "dump", "--ijson", "--"]
    yq = shutil.which("yq")
    if yq:
        return [yq, "-o=json", "--"]
    return None


def load_structured_file(path: Path, yaml_cmd: list[str] | None) -> Any:
    """Load JSON or YAML using stdlib json or an external qualified YAML command."""
    resolved_path = path.resolve()
    raw = resolved_path.read_text(encoding="utf-8")
    stripped = raw.strip()
    if (
        resolved_path.suffix.lower() == ".json"
        or stripped.startswith(("{", "["))
        or stripped in ("null", "true", "false")
    ):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            if resolved_path.suffix.lower() == ".json":
                raise
    if yaml_cmd is None:
        raise RuntimeError(
            f"cannot parse non-JSON YAML file {resolved_path} without an external qualified "
            f"YAML-to-JSON command (install yamlprims or pass --yaml-cmd)"
        )
    proc = subprocess.run(
        [*yaml_cmd, str(resolved_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"external YAML loader failed on {resolved_path} (rc={proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return json.loads(proc.stdout)


def _validate_registry_envelope(reg: Any, expected_kind: str) -> None:
    if not isinstance(reg, dict):
        raise ValueError("registry document must be an object")
    req_keys = {"capabilities", "registry_kind", "entries", "contract_requirements"}
    missing = req_keys - set(reg.keys())
    extra = set(reg.keys()) - req_keys
    if missing:
        raise ValueError(f"registry missing required properties: {sorted(missing)}")
    if extra:
        raise ValueError(f"registry contains unknown properties: {sorted(extra)}")
    if reg.get("capabilities") != ["contract: capability-registry/v0"]:
        raise ValueError(
            "registry capabilities must equal ['contract: capability-registry/v0']"
        )
    if reg.get("registry_kind") != expected_kind:
        raise ValueError(
            f"registry must have registry_kind {expected_kind!r}, got {reg.get('registry_kind')!r}"
        )
    if not isinstance(reg.get("entries"), list) or len(reg["entries"]) < 1:
        raise ValueError("registry entries must be a non-empty array")
    if not isinstance(reg.get("contract_requirements"), dict):
        raise ValueError("registry contract_requirements must be an object")


def merge_registries(
    base: dict[str, Any], overlays: list[dict[str, Any]]
) -> dict[str, Any]:
    """Merge additive overlays onto base; enforce schema envelopes and reject ID collisions."""
    _validate_registry_envelope(base, "foundation")
    entries_by_id: dict[str, dict[str, Any]] = {}
    for e in base["entries"]:
        cid = e["id"]
        if cid in entries_by_id:
            raise ValueError(f"duplicate capability id {cid!r} in foundation registry")
        entries_by_id[cid] = dict(e)

    contract_reqs: dict[str, list[str]] = {
        k: list(v) for k, v in base["contract_requirements"].items()
    }
    for ov in overlays:
        _validate_registry_envelope(ov, "overlay")
        for e in ov["entries"]:
            cid = e["id"]
            if cid in entries_by_id:
                raise ValueError(
                    f"additive overlay cannot redefine existing capability id {cid!r}"
                )
            entries_by_id[cid] = dict(e)
        for contract_id, reqs in ov["contract_requirements"].items():
            merged = list(contract_reqs.get(contract_id, []))
            for r in reqs:
                if r not in merged:
                    merged.append(r)
            contract_reqs[contract_id] = merged
    return {
        "entries": list(entries_by_id.values()),
        "entries_by_id": entries_by_id,
        "contract_requirements": contract_reqs,
    }


def _collect_go_replaces(raw_text: str, replaced_modules: set[str]) -> None:
    in_rep_block = False
    for raw_line in raw_text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        m_rep_blk = re.match(r"^replace\s*\((.*)$", line)
        if m_rep_blk:
            rest = m_rep_blk.group(1).strip()
            if rest.endswith(")"):
                rest = rest[:-1].strip()
            else:
                in_rep_block = True
            if "=>" in rest:
                lhs = rest.split("=>", 1)[0].strip()
                parts = lhs.split()
                if parts:
                    replaced_modules.add(parts[0].strip('"'))
            continue
        if in_rep_block and line == ")":
            in_rep_block = False
            continue
        m_rep_one = re.match(r"^replace\s+(.+)$", line)
        if m_rep_one:
            lhs = m_rep_one.group(1).split("=>", 1)[0].strip()
            parts = lhs.split()
            if parts:
                replaced_modules.add(parts[0].strip('"'))
        elif in_rep_block and "=>" in line:
            lhs = line.split("=>", 1)[0].strip()
            parts = lhs.split()
            if parts:
                replaced_modules.add(parts[0].strip('"'))


def _collect_go_work_uses(
    repo_dir: Path,
    work_dir: Path,
    raw_text: str,
    replaced_modules: set[str],
    symlink_errors: list[str],
) -> None:
    in_use_block = False
    use_dirs: list[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        m_use_blk = re.match(r"^use\s*\((.*)$", line)
        if m_use_blk:
            rest = m_use_blk.group(1).strip()
            if rest.endswith(")"):
                rest = rest[:-1].strip()
            else:
                in_use_block = True
            for tok in rest.split():
                clean_tok = tok.strip('"')
                if clean_tok:
                    use_dirs.append(clean_tok)
            continue
        if in_use_block and line == ")":
            in_use_block = False
            continue
        m_use_one = re.match(r"^use\s+(.+)$", line)
        if m_use_one:
            arg = m_use_one.group(1).strip().strip('"')
            if arg:
                use_dirs.append(arg)
        elif in_use_block:
            arg = line.strip().strip('"')
            if arg:
                use_dirs.append(arg)
    root_mod = (
        (repo_dir / "go.mod").resolve() if (repo_dir / "go.mod").exists() else None
    )
    for udir in use_dirs:
        cand_mod = resolve_in_repo_relative_file(
            repo_dir,
            work_dir,
            f"{udir.rstrip('/')}/go.mod" if udir != "." else "go.mod",
        )
        if cand_mod is None:
            replaced_modules.add("*")
            continue
        if root_mod is not None and cand_mod.resolve() == root_mod:
            continue
        cand_rel = cand_mod.resolve().relative_to(repo_dir.resolve()).as_posix()
        cand_txt = _read_text_bom_aware(cand_mod, cand_rel, symlink_errors)
        if cand_txt is None:
            replaced_modules.add("*")
            continue
        umod_name = ""
        for uline in cand_txt.splitlines():
            ul = uline.split("//", 1)[0].strip()
            m_umod = re.match(r"^module\s+(\S+)", ul)
            if m_umod:
                umod_name = m_umod.group(1).strip('"')
                break
        replaced_modules.add(umod_name or "*")


def parse_go_mod(repo_dir: Path, symlink_errors: list[str]) -> dict[str, Any]:
    go_mod_path = repo_dir / "go.mod"
    go_sum_path = repo_dir / "go.sum"
    sum_symlink_err: str | None = None
    replaced_modules: set[str] = set()
    pre_errs = len(symlink_errors)
    go_work_files = _find_repo_named_files(repo_dir, {"go.work"}, symlink_errors)
    for gw_path, gw_rel in go_work_files:
        gw_txt = _read_text_bom_aware(gw_path, gw_rel, symlink_errors)
        if gw_txt is None:
            replaced_modules.add("*")
            continue
        _collect_go_replaces(gw_txt, replaced_modules)
        _collect_go_work_uses(
            repo_dir, gw_path.parent, gw_txt, replaced_modules, symlink_errors
        )
    if len(symlink_errors) > pre_errs:
        sum_symlink_err = symlink_errors[pre_errs]
    if os.path.lexists(go_mod_path) and not is_in_repo_regular_file(
        repo_dir, go_mod_path
    ):
        symlink_errors.append(
            "go.mod must be an in-repository regular file (symlink refused)"
        )
        return {
            "present": False,
            "module": "",
            "requires": {},
            "replaced_modules": replaced_modules,
            "go_sum": {},
            "lock_error": "go.mod symlink refused",
        }
    if os.path.lexists(go_sum_path) and not is_in_repo_regular_file(
        repo_dir, go_sum_path
    ):
        sum_symlink_err = (
            "go.sum must be an in-repository regular file (symlink refused)"
        )
        symlink_errors.append(sum_symlink_err)

    module_name = ""
    requires: dict[str, str] = {}
    if not is_in_repo_regular_file(repo_dir, go_mod_path):
        return {
            "present": False,
            "module": "",
            "requires": requires,
            "replaced_modules": replaced_modules,
            "go_sum": {},
            "lock_error": sum_symlink_err,
        }

    go_mod_text = _read_text_bom_aware(go_mod_path, "go.mod", symlink_errors)
    if go_mod_text is None:
        sum_symlink_err = sum_symlink_err or symlink_errors[-1]
        return {
            "present": True,
            "module": "",
            "requires": requires,
            "replaced_modules": replaced_modules,
            "sum_present": False,
            "go_sum": {},
            "lock_error": sum_symlink_err,
        }
    _collect_go_replaces(go_mod_text, replaced_modules)
    in_req_block = False
    for raw_line in go_mod_text.splitlines():
        line = raw_line.split("//", 1)[0].strip()
        if not line:
            continue
        m_mod = re.match(r"^module\s+(\S+)", line)
        if m_mod:
            module_name = m_mod.group(1).strip('"')
        elif re.match(r"^require\s*\(\s*$", line):
            in_req_block = True
        elif in_req_block and line == ")":
            in_req_block = False
        elif m_req := re.match(r"^require\s+(.+)$", line):
            parts = m_req.group(1).strip().split()
            if len(parts) >= 2:
                requires[parts[0]] = parts[1]
        elif in_req_block:
            parts = line.split()
            if len(parts) >= 2:
                requires[parts[0]] = parts[1]

    go_sum: dict[str, set[str]] = {}
    sum_present = False
    if sum_symlink_err is None and is_in_repo_regular_file(repo_dir, go_sum_path):
        go_sum_txt = _read_text_bom_aware(go_sum_path, "go.sum", symlink_errors)
        if go_sum_txt is None:
            sum_symlink_err = symlink_errors[-1]
        else:
            sum_present = True
            for raw_line in go_sum_txt.splitlines():
                parts = raw_line.strip().split()
                if len(parts) >= 2:
                    mod = parts[0]
                    ver = parts[1].removesuffix("/go.mod")
                    go_sum.setdefault(mod, set()).add(ver)

    return {
        "present": True,
        "module": module_name,
        "requires": requires,
        "replaced_modules": replaced_modules,
        "sum_present": sum_present,
        "go_sum": go_sum,
        "lock_error": sum_symlink_err,
    }


def extract_go_lexer_imports(src: str) -> set[str]:
    """Tokenize Go file header (package + imports only) so raw/interpreted strings in declarations cannot spoof imports."""
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            i += 1
            continue
        if src.startswith("//", i):
            nl = src.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        if src.startswith("/*", i):
            end_c = src.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch == "`":
            end_raw = src.find("`", i + 1)
            val = src[i + 1 : end_raw] if end_raw != -1 else src[i + 1 :]
            tokens.append(("STR", val))
            i = n if end_raw == -1 else end_raw + 1
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                if src[i] == "\\":
                    if i + 1 < n:
                        buf.append(src[i + 1])
                    i += 2
                    continue
                if src[i] == '"':
                    i += 1
                    break
                buf.append(src[i])
                i += 1
            tokens.append(("STR", "".join(buf)))
            continue
        if ch == "'":
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == "'":
                    i += 1
                    break
                i += 1
            tokens.append(("RUNE", ""))
            continue
        m_id = re.match(r"[A-Za-z_][A-Za-z0-9_]*", src[i:])
        if m_id:
            tokens.append(("ID", m_id.group(0)))
            i += len(m_id.group(0))
            continue
        tokens.append(("SYM", ch))
        i += 1

    imports: set[str] = set()
    tlen = len(tokens)
    idx = 0
    # Go grammar: `package <ident>` must appear before any `import` declarations.
    if (
        idx + 1 >= tlen
        or tokens[idx] != ("ID", "package")
        or tokens[idx + 1][0] != "ID"
    ):
        return imports
    idx += 2
    while idx < tlen and tokens[idx] == ("SYM", ";"):
        idx += 1

    # After `package <ident>`, only `import` declarations may precede top-level decls.
    while idx < tlen:
        if tokens[idx] == ("SYM", ";"):
            idx += 1
            continue
        if tokens[idx] != ("ID", "import"):
            break
        idx += 1
        if idx < tlen and tokens[idx] == ("SYM", "("):
            idx += 1
            while idx < tlen and tokens[idx] != ("SYM", ")"):
                tk, tv = tokens[idx]
                if tk == "STR":
                    imports.add(tv)
                idx += 1
            if idx < tlen and tokens[idx] == ("SYM", ")"):
                idx += 1
        else:
            # Optional package alias (`_`, `.`, or identifier) before import path string
            if idx < tlen and (tokens[idx][0] == "ID" or tokens[idx] == ("SYM", ".")):
                idx += 1
            if idx < tlen and tokens[idx][0] == "STR":
                imports.add(tokens[idx][1])
                idx += 1
    return imports


def scan_go_imports(repo_dir: Path) -> dict[str, set[str]]:
    runtime_imports: set[str] = set()
    test_imports: set[str] = set()
    for go_file in iter_repo_files(
        repo_dir, suffixes={".go"}, extra_skip_dirs=frozenset({"testdata"})
    ):
        rel_parts = go_file.relative_to(repo_dir).parts
        is_test_go = go_file.name.endswith("_test.go") or any(
            p in ("tests", "test", "__tests__", "fixtures", "fuzz")
            for p in rel_parts[:-1]
        )
        target_set = test_imports if is_test_go else runtime_imports
        raw_text = go_file.read_text(encoding="utf-8", errors="replace")
        target_set.update(extract_go_lexer_imports(raw_text))
    return {"runtime": runtime_imports, "test": test_imports}


def strip_rust_comments_and_strings(src: str) -> str:
    """Strip Rust // line comments, nested /* ... */ block comments, and string literals."""
    out: list[str] = []
    i = 0
    n = len(src)
    block_depth = 0
    while i < n:
        ch = src[i]
        if block_depth > 0:
            if src.startswith("/*", i):
                block_depth += 1
                out.append("  ")
                i += 2
            elif src.startswith("*/", i):
                block_depth -= 1
                out.append("  ")
                i += 2
            else:
                out.append("\n" if ch == "\n" else " ")
                i += 1
            continue

        if src.startswith("//", i):
            nl = src.find("\n", i)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
            continue
        if src.startswith("/*", i):
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch in ("r", "b"):
            m_raw = re.match(r"b?r(#*)\"", src[i:])
            if m_raw:
                hashes = m_raw.group(1)
                ender = '"' + hashes
                start_body = i + len(m_raw.group(0))
                end_idx = src.find(ender, start_body)
                if end_idx == -1:
                    break
                out.append(" ")
                i = end_idx + len(ender)
                continue
        if ch == '"':
            out.append(" ")
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == '"':
                    i += 1
                    break
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def rust_code_uses_crate(stripped_code: str, crate_ident: str) -> bool:
    esc = re.escape(crate_ident)
    if re.search(rf"\b(?:use\s+(?:::)?|extern\s+crate\s+){esc}\b", stripped_code):
        return True
    if re.search(rf"\b{esc}\s*::", stripped_code):
        return True
    return False


def split_rust_cfg_test(stripped_code: str) -> tuple[str, str]:
    """Extract only brace-balanced or semicolon-terminated items attributed with #[cfg(test)]."""
    attr_re = re.compile(r"#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]")
    rt_parts: list[str] = []
    test_parts: list[str] = []
    pos = 0
    n = len(stripped_code)

    while pos < n:
        m = attr_re.search(stripped_code, pos)
        if not m:
            rt_parts.append(stripped_code[pos:])
            break
        rt_parts.append(stripped_code[pos : m.start()])
        cur = m.end()
        # Skip whitespace and any stacked #[...] outer attributes on the same item.
        while cur < n:
            while cur < n and stripped_code[cur].isspace():
                cur += 1
            if stripped_code.startswith("#[", cur):
                bracket_depth = 0
                cur += 1
                while cur < n:
                    if stripped_code[cur] == "[":
                        bracket_depth += 1
                    elif stripped_code[cur] == "]":
                        bracket_depth -= 1
                        if bracket_depth == 0:
                            cur += 1
                            break
                    cur += 1
            else:
                break

        # Determine whether the attributed item is always semicolon-terminated
        # (`use`, `type`, `static`, or `const` not followed by `fn`/`unsafe`).
        header_tail = stripped_code[cur:]
        m_kw = re.match(
            r"(?:pub(?:\s*\([^)]*\))?\s+)?"
            r"(?:default\s+)?"
            r"(const|static|type|use)\b(\s+(?:unsafe\s+)?fn\b)?",
            header_tail,
        )
        semi_only_item = bool(m_kw and not m_kw.group(2))

        # Advance to the attributed item's terminator while tracking nested `()`, `[]`, `<>`, `{}`.
        item_end = n
        paren_depth = 0
        bracket_depth = 0
        angle_depth = 0
        brace_depth = 0
        while cur < n:
            if stripped_code.startswith("->", cur):
                cur += 2
                continue
            ch = stripped_code[cur]
            if ch == "(":
                paren_depth += 1
            elif ch == ")":
                paren_depth = max(0, paren_depth - 1)
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]":
                bracket_depth = max(0, bracket_depth - 1)
            elif paren_depth == 0 and bracket_depth == 0:
                if semi_only_item:
                    if ch == "{":
                        brace_depth += 1
                    elif ch == "}":
                        brace_depth = max(0, brace_depth - 1)
                    elif ch == ";" and brace_depth == 0:
                        item_end = cur + 1
                        break
                else:
                    if ch == "<":
                        angle_depth += 1
                    elif ch == ">" and angle_depth > 0:
                        angle_depth -= 1
                    elif angle_depth > 0 and ch == "{":
                        # Const-generic block expression inside `<{ ... }>`: skip balanced braces
                        cg_depth = 1
                        cur += 1
                        while cur < n and cg_depth > 0:
                            if stripped_code[cur] == "{":
                                cg_depth += 1
                            elif stripped_code[cur] == "}":
                                cg_depth -= 1
                            cur += 1
                        continue
                    elif angle_depth == 0:
                        if ch == ";":
                            item_end = cur + 1
                            break
                        if ch == "{":
                            brace_depth = 1
                            cur += 1
                            while cur < n and brace_depth > 0:
                                if stripped_code[cur] == "{":
                                    brace_depth += 1
                                elif stripped_code[cur] == "}":
                                    brace_depth -= 1
                                cur += 1
                            item_end = cur
                            break
            cur += 1
        test_parts.append(stripped_code[m.start() : item_end])
        pos = item_end

    return "\n".join(rt_parts), "\n".join(test_parts)


def _extract_cargo_dep_version(spec: Any) -> str:
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        if spec.get("workspace") is True:
            if "package" in spec:
                return "@workspace-invalid-package"
            return "@workspace"
        if "path" in spec:
            return f"path:{spec['path']}"
        if "git" in spec:
            return f"git:{spec.get('tag') or spec.get('rev') or 'unpinned'}"
        if "registry" in spec and spec.get("registry") not in (None, "crates-io"):
            return f"registry:{spec['registry']}"
        if "version" in spec and isinstance(spec["version"], str):
            return spec["version"]
    return "present"


def _collect_cargo_section_deps(
    data: dict[str, Any], sections: tuple[str, ...]
) -> list[tuple[str, str, str, str]]:
    """Return list of (toml_key, explicit_package_or_key, version_req, local_crate_ident)."""
    items: list[tuple[str, str, str, str]] = []
    for sec in sections:
        tbl = data.get(sec)
        if isinstance(tbl, dict):
            for key, spec in tbl.items():
                pkg_name = (
                    spec.get("package", key)
                    if isinstance(spec, dict) and isinstance(spec.get("package"), str)
                    else key
                )
                local_ident = key.replace("-", "_")
                items.append(
                    (key, pkg_name, _extract_cargo_dep_version(spec), local_ident)
                )
    targets = data.get("target")
    if isinstance(targets, dict):
        for tdata in targets.values():
            if isinstance(tdata, dict):
                items.extend(_collect_cargo_section_deps(tdata, sections))
    return items


def _collect_cargo_patched_crates(data: dict[str, Any], out: set[str]) -> None:
    patch_tbl = data.get("patch")
    if isinstance(patch_tbl, dict):
        for src_patches in patch_tbl.values():
            if isinstance(src_patches, dict):
                for key, spec in src_patches.items():
                    pkg_name = (
                        spec.get("package", key)
                        if isinstance(spec, dict)
                        and isinstance(spec.get("package"), str)
                        else key
                    )
                    out.add(str(pkg_name))
    replace_tbl = data.get("replace")
    if isinstance(replace_tbl, dict):
        for rep_key in replace_tbl:
            crate_part = str(rep_key).split(":", 1)[0].strip()
            if crate_part:
                out.add(crate_part)
    source_tbl = data.get("source")
    if isinstance(source_tbl, dict):
        for src_cfg in source_tbl.values():
            if isinstance(src_cfg, dict) and any(
                k in src_cfg
                for k in (
                    "replace-with",
                    "directory",
                    "local-registry",
                    "registry",
                    "git",
                )
            ):
                out.add("*")
    if data.get("registries"):
        out.add("*")
    reg_tbl = data.get("registry")
    if isinstance(reg_tbl, dict) and reg_tbl.get("default") not in (None, "crates-io"):
        out.add("*")


CRATES_IO_LOCK_SOURCES = frozenset(
    {
        "registry+https://github.com/rust-lang/crates.io-index",
        "sparse+https://index.crates.io",
    }
)


def parse_rust_tree(repo_dir: Path, symlink_errors: list[str]) -> dict[str, Any]:
    root_toml_path = repo_dir / "Cargo.toml"
    lock_path = repo_dir / "Cargo.lock"
    lock_symlink_err: str | None = None
    patched_crates: set[str] = set()
    pre_cargo_errs = len(symlink_errors)
    for cfg_p, cfg_rel in _find_repo_named_files(
        repo_dir, {"config.toml", "config"}, symlink_errors
    ):
        if cfg_p.parent.name != ".cargo":
            continue
        try:
            cfg_data = tomllib.loads(cfg_p.read_text(encoding="utf-8"))
            _collect_cargo_patched_crates(cfg_data, patched_crates)
        except Exception as exc:
            lock_symlink_err = f"{cfg_rel} failed to parse: {exc}"
            symlink_errors.append(lock_symlink_err)
    if lock_symlink_err is None and len(symlink_errors) > pre_cargo_errs:
        lock_symlink_err = symlink_errors[pre_cargo_errs]

    if os.path.lexists(root_toml_path) and not is_in_repo_regular_file(
        repo_dir, root_toml_path
    ):
        symlink_errors.append(
            "Cargo.toml must be an in-repository regular file (symlink refused)"
        )
    if os.path.lexists(lock_path) and not is_in_repo_regular_file(repo_dir, lock_path):
        lock_symlink_err = (
            "Cargo.lock must be an in-repository regular file (symlink refused)"
        )
        symlink_errors.append(lock_symlink_err)

    has_root_toml = is_in_repo_regular_file(repo_dir, root_toml_path)
    member_tomls = [
        p
        for p in iter_repo_files(
            repo_dir, filename="Cargo.toml", extra_skip_dirs=frozenset({"testdata"})
        )
        if p != root_toml_path
    ]
    if not has_root_toml and not member_tomls:
        return {
            "present": False,
            "repository_url": "",
            "workspace_deps": {},
            "runtime_member_deps": {},
            "dev_member_deps": {},
            "member_deps": {},
            "patched_crates": patched_crates,
            "crates": [],
            "lock_present": False,
            "any_lock_present": False,
            "lock_versions": {},
            "all_lock_versions": {},
            "locks_by_dir": {},
            "lock_non_registry_crates": set(),
            "lock_error": lock_symlink_err,
        }

    workspace_deps_by_key: dict[str, tuple[str, str]] = {}
    runtime_member_deps: dict[str, str] = {}
    dev_member_deps: dict[str, str] = {}
    repository_url = ""
    crate_manifests: list[tuple[Path, dict[str, Any]]] = []

    if has_root_toml:
        try:
            root_data = tomllib.loads(root_toml_path.read_text(encoding="utf-8"))
        except Exception as exc:
            lock_symlink_err = f"Cargo.toml failed to parse: {exc}"
            symlink_errors.append(lock_symlink_err)
            root_data = {}
        _collect_cargo_patched_crates(root_data, patched_crates)
        ws = root_data.get("workspace")
        if isinstance(ws, dict):
            ws_pkg = ws.get("package")
            if isinstance(ws_pkg, dict) and isinstance(ws_pkg.get("repository"), str):
                repository_url = ws_pkg["repository"]
            if isinstance(ws.get("dependencies"), dict):
                for key, spec in ws["dependencies"].items():
                    pkg_name = (
                        spec.get("package", key)
                        if isinstance(spec, dict)
                        and isinstance(spec.get("package"), str)
                        else key
                    )
                    workspace_deps_by_key[key] = (
                        pkg_name,
                        _extract_cargo_dep_version(spec),
                    )
        if isinstance(root_data.get("package"), dict):
            if not repository_url and isinstance(
                root_data["package"].get("repository"), str
            ):
                repository_url = root_data["package"]["repository"]
            crate_manifests.append((root_toml_path, root_data))

    for mt in member_tomls:
        try:
            mdata = tomllib.loads(mt.read_text(encoding="utf-8"))
        except Exception as exc:
            mt_rel = mt.relative_to(repo_dir).as_posix()
            err_mt = f"{mt_rel} failed to parse: {exc}"
            symlink_errors.append(err_mt)
            lock_symlink_err = lock_symlink_err or err_mt
            continue
        _collect_cargo_patched_crates(mdata, patched_crates)
        if (
            not repository_url
            and isinstance(mdata.get("package"), dict)
            and isinstance(mdata["package"].get("repository"), str)
        ):
            repository_url = mdata["package"]["repository"]
        if isinstance(mdata.get("package"), dict):
            crate_manifests.append((mt, mdata))

    other_crate_dirs = {cm[0].parent for cm in crate_manifests}
    crates: list[dict[str, Any]] = []

    for toml_path, cdata in crate_manifests:
        cdir = toml_path.parent
        rel_toml_parts = toml_path.relative_to(repo_dir).parts[:-1]
        is_aux_crate = any(part in AUX_NON_RUNTIME_DIRS for part in rel_toml_parts)
        nested_dirs = {
            od for od in other_crate_dirs if od != cdir and od.is_relative_to(cdir)
        }

        def resolve_dep_list(
            raw_items: list[tuple[str, str, str, str]], target_acc: dict[str, str]
        ) -> list[dict[str, str]]:
            resolved: list[dict[str, str]] = []
            for toml_key, pkg_or_key, ver, local_ident in raw_items:
                pkg_name = pkg_or_key
                if ver == "@workspace-invalid-package":
                    ver = "workspace-invalid-package"
                elif ver == "@workspace":
                    # Cargo workspace inheritance strictly resolves by the member's TOML key.
                    if toml_key in workspace_deps_by_key:
                        pkg_name, ver = workspace_deps_by_key[toml_key]
                    else:
                        ver = "workspace-unresolved"
                target_acc.setdefault(pkg_name, ver)
                resolved.append({"package": pkg_name, "req": ver, "ident": local_ident})
            return resolved

        if is_aux_crate:
            rt_deps = []
            dev_deps = resolve_dep_list(
                _collect_cargo_section_deps(
                    cdata, ("dependencies", "dev-dependencies", "build-dependencies")
                ),
                dev_member_deps,
            )
        else:
            rt_deps = resolve_dep_list(
                _collect_cargo_section_deps(cdata, ("dependencies",)),
                runtime_member_deps,
            )
            dev_deps = resolve_dep_list(
                _collect_cargo_section_deps(
                    cdata, ("dev-dependencies", "build-dependencies")
                ),
                dev_member_deps,
            )

        rt_chunks: list[str] = []
        test_chunks: list[str] = []
        for rs_file in iter_repo_files(cdir, suffixes={".rs"}):
            if any(rs_file.is_relative_to(nd) for nd in nested_dirs):
                continue
            rel_parts = rs_file.relative_to(cdir).parts
            stripped = strip_rust_comments_and_strings(
                rs_file.read_text(encoding="utf-8", errors="replace")
            )
            if is_aux_crate or (
                rel_parts
                and rel_parts[0] in ("tests", "benches", "examples", "fuzz", "xtask")
            ):
                test_chunks.append(stripped)
            else:
                rt_part, cfg_test_part = split_rust_cfg_test(stripped)
                rt_chunks.append(rt_part)
                if cfg_test_part:
                    test_chunks.append(cfg_test_part)

        c_rel_dir = "" if cdir == repo_dir else cdir.relative_to(repo_dir).as_posix()
        crates.append(
            {
                "name": str(cdata.get("package", {}).get("name", cdir.name)),
                "dir": str(cdir),
                "rel_dir": c_rel_dir,
                "runtime_deps": rt_deps,
                "dev_deps": dev_deps,
                "runtime_code": "\n".join(rt_chunks),
                "test_code": "\n".join(test_chunks),
            }
        )

    lock_versions: dict[str, set[str]] = {}
    all_lock_versions: dict[str, set[str]] = {}
    locks_by_dir: dict[str, list[tuple[str, dict[str, set[str]]]]] = {}
    lock_non_registry_crates: set[str] = set()
    workspace_crate_names = {c["name"] for c in crates}
    lock_present = False
    any_lock_present = False
    pre_rlock_errs = len(symlink_errors)
    cargo_locks = _find_repo_named_files(repo_dir, {"Cargo.lock"}, symlink_errors)
    if lock_symlink_err is None and len(symlink_errors) > pre_rlock_errs:
        lock_symlink_err = symlink_errors[pre_rlock_errs]
    if lock_symlink_err is None and cargo_locks:
        for cl_path, cl_rel in cargo_locks:
            is_aux_lock = any(
                part in AUX_NON_RUNTIME_DIRS for part in Path(cl_rel).parts[:-1]
            )
            any_lock_present = True
            if not is_aux_lock:
                lock_present = True
            cl_dir = (
                "" if cl_path.parent == repo_dir else Path(cl_rel).parent.as_posix()
            )
            if cl_dir == ".":
                cl_dir = ""
            try:
                lock_data = tomllib.loads(cl_path.read_text(encoding="utf-8"))
                if not isinstance(lock_data.get("package"), list):
                    raise ValueError("missing [[package]] array")
                this_cl_map: dict[str, set[str]] = {}
                for pkg in lock_data["package"]:
                    if isinstance(pkg, dict) and "name" in pkg and "version" in pkg:
                        p_name = str(pkg["name"])
                        p_ver = str(pkg["version"])
                        this_cl_map.setdefault(p_name, set()).add(p_ver)
                        all_lock_versions.setdefault(p_name, set()).add(p_ver)
                        if not is_aux_lock:
                            lock_versions.setdefault(p_name, set()).add(p_ver)
                        if p_name not in workspace_crate_names:
                            p_src = pkg.get("source")
                            if (
                                not isinstance(p_src, str)
                                or p_src.strip().rstrip("/")
                                not in CRATES_IO_LOCK_SOURCES
                            ):
                                lock_non_registry_crates.add(p_name)
                locks_by_dir.setdefault(cl_dir, []).append((cl_rel, this_cl_map))
            except Exception as exc:
                lock_symlink_err = f"{cl_rel} failed to parse: {exc}"
                symlink_errors.append(lock_symlink_err)

    ws_dep_pkgs = {pkg_name: ver for (pkg_name, ver) in workspace_deps_by_key.values()}
    all_member_deps = {**dev_member_deps, **runtime_member_deps}
    return {
        "present": True,
        "repository_url": repository_url,
        "workspace_deps": ws_dep_pkgs,
        "runtime_member_deps": runtime_member_deps,
        "dev_member_deps": dev_member_deps,
        "member_deps": all_member_deps,
        "patched_crates": patched_crates,
        "crates": crates,
        "lock_present": lock_present,
        "any_lock_present": any_lock_present,
        "lock_versions": lock_versions,
        "all_lock_versions": all_lock_versions,
        "locks_by_dir": locks_by_dir,
        "lock_non_registry_crates": lock_non_registry_crates,
        "lock_error": lock_symlink_err,
    }


def extract_python_ast_imports(source: str) -> set[str]:
    """Extract top-level absolute imported package names via Python's AST (ignores docstrings/comments)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0].strip().lower()
                if top:
                    mods.add(top)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                top = node.module.split(".", 1)[0].strip().lower()
                if top:
                    mods.add(top)
    return mods


DEV_EXTRA_GROUPS = frozenset(
    {
        "dev",
        "test",
        "tests",
        "testing",
        "fixtures",
        "lint",
        "docs",
        "doc",
        "typecheck",
        "typing",
        "bench",
        "benchmark",
    }
)


def _is_dev_requirements_path(rel_posix: str) -> bool:
    tokens = re.split(r"[/._-]+", rel_posix.lower())
    return any(t in DEV_EXTRA_GROUPS for t in tokens)


def _is_constraint_requirements_path(rel_posix: str) -> bool:
    tokens = re.split(r"[/._-]+", rel_posix.lower())
    return any(t in ("constraint", "constraints") for t in tokens)


def _is_public_pypi_index(url_str: str) -> bool:
    norm = url_str.strip().rstrip("/").lower()
    return norm in ("https://pypi.org/simple", "https://pypi.org/pypi")


def _norm_py_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _record_py_override(overridden: set[str], pkg_name: str) -> None:
    low = pkg_name.strip().lower()
    if low:
        overridden.add(low)
        overridden.add(_norm_py_pkg_name(low))


def _scan_uv_config_table(
    uv_cfg: dict[str, Any],
    overridden_packages: set[str],
    dep_re: re.Pattern[str],
) -> None:
    """Record package/index redirects from [tool.uv], [tool.uv.pip], or project uv.toml."""
    if uv_cfg.get("no-index") is True or uv_cfg.get("find-links"):
        overridden_packages.add("*")
    for url_key in ("index-url", "extra-index-url"):
        uval = uv_cfg.get(url_key)
        if isinstance(uval, str) and not _is_public_pypi_index(uval):
            overridden_packages.add("*")
        elif isinstance(uval, list) and any(
            not isinstance(u, str) or not _is_public_pypi_index(u) for u in uval
        ):
            overridden_packages.add("*")
    uv_indexes = uv_cfg.get("index")
    if isinstance(uv_indexes, list):
        for idx_ent in uv_indexes:
            if isinstance(idx_ent, dict) and idx_ent.get("explicit") is not True:
                iurl = idx_ent.get("url")
                if not isinstance(iurl, str) or not _is_public_pypi_index(iurl):
                    overridden_packages.add("*")
    uv_sources = uv_cfg.get("sources")
    if isinstance(uv_sources, dict):
        for sk, sval in uv_sources.items():
            s_entries = sval if isinstance(sval, list) else [sval]
            for sent in s_entries:
                if isinstance(sent, dict) and any(
                    k in sent for k in ("path", "git", "url", "workspace", "index")
                ):
                    _record_py_override(overridden_packages, str(sk))
    uv_ov = uv_cfg.get("override-dependencies")
    if isinstance(uv_ov, list):
        for ov_item in uv_ov:
            if isinstance(ov_item, str):
                m_ov = dep_re.match(ov_item.strip())
                if m_ov:
                    _record_py_override(overridden_packages, m_ov.group(1))
    uv_pip = uv_cfg.get("pip")
    if isinstance(uv_pip, dict):
        _scan_uv_config_table(uv_pip, overridden_packages, dep_re)


def _scan_pip_config_file(raw_pip: str, overridden_packages: set[str]) -> None:
    """Parse pip.conf / pip.ini (both '=' and ':' delimiters) and flag active non-PyPI redirects."""
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    first_non_comment = ""
    for ln in raw_pip.splitlines():
        s = ln.strip()
        if s and not s.startswith(("#", ";")):
            first_non_comment = s
            break
    if not first_non_comment:
        return
    cfg_text = raw_pip if first_non_comment.startswith("[") else f"[global]\n{raw_pip}"
    try:
        cp.read_string(cfg_text)
    except configparser.Error:
        overridden_packages.add("*")
        return
    falsy_vals = {"", "0", "false", "no", "off"}
    for sec in cp.sections():
        for raw_key, raw_val in cp.items(sec):
            norm_k = raw_key.strip().lower().replace("_", "-")
            val = raw_val.strip()
            if norm_k == "no-index":
                if val.lower() not in falsy_vals:
                    overridden_packages.add("*")
            elif norm_k in ("find-links", "f"):
                if any(tok for tok in val.split() if tok):
                    overridden_packages.add("*")
            elif norm_k in ("index-url", "extra-index-url", "i"):
                urls = [u for u in val.split() if u]
                if not urls or any(not _is_public_pypi_index(u) for u in urls):
                    overridden_packages.add("*")


def _scan_pdm_config_doc(
    pdm_doc: dict[str, Any], overridden_packages: set[str]
) -> None:
    pypi_tbl = pdm_doc.get("pypi")
    if isinstance(pypi_tbl, dict):
        if pypi_tbl.get("verify_ssl") is False:
            overridden_packages.add("*")
        if "url" in pypi_tbl and (
            not isinstance(pypi_tbl.get("url"), str)
            or not _is_public_pypi_index(pypi_tbl["url"])
        ):
            overridden_packages.add("*")
        for sub_v in pypi_tbl.values():
            if isinstance(sub_v, dict):
                if sub_v.get("verify_ssl") is False or (
                    not isinstance(sub_v.get("url"), str)
                    or not _is_public_pypi_index(sub_v["url"])
                ):
                    overridden_packages.add("*")
    src_list = pdm_doc.get("source")
    if isinstance(src_list, list):
        for sent in src_list:
            if isinstance(sent, dict):
                surl = sent.get("url")
                if not isinstance(surl, str) or not _is_public_pypi_index(surl):
                    overridden_packages.add("*")


def parse_python_tree(repo_dir: Path, symlink_errors: list[str]) -> dict[str, Any]:
    root_py = repo_dir / "pyproject.toml"
    if os.path.lexists(root_py) and not is_in_repo_regular_file(repo_dir, root_py):
        symlink_errors.append(
            "pyproject.toml must be an in-repository regular file (symlink refused)"
        )
    for sub_py_dir in ("bindings", "python", "requirements"):
        sub_p = repo_dir / sub_py_dir
        if os.path.lexists(sub_p) and os.path.islink(sub_p):
            err_sd = f"{sub_py_dir} directory symlink is refused"
            if err_sd not in symlink_errors:
                symlink_errors.append(err_sd)

    pre_py_disc_errs = len(symlink_errors)
    py_all_found = _find_repo_named_files(
        repo_dir,
        {
            "pyproject.toml",
            "setup.cfg",
            "Pipfile",
            "Pipfile.lock",
            "uv.toml",
            ".uv.toml",
            "poetry.toml",
            ".poetry.toml",
            "pdm.toml",
            ".pdm.toml",
            "pip.conf",
            "pip.ini",
            "uv.lock",
            "poetry.lock",
            "pdm.lock",
        },
        symlink_errors,
        skip_test_dirs=False,
        include_py_requirements=True,
    )
    pyproj_files = [p for p, _ in py_all_found if p.name == "pyproject.toml"]
    pipfiles = [p for p, _ in py_all_found if p.name in ("Pipfile", "Pipfile.lock")]
    req_files = [
        p
        for p, _ in py_all_found
        if _is_py_requirements_filename(p.name, p.parent.name)
    ]
    req_set = set(req_files)
    py_cfg_and_locks = [
        (p, rel)
        for p, rel in py_all_found
        if p.name != "pyproject.toml" and p not in req_set
    ]
    req_include_err: str | None = (
        symlink_errors[pre_py_disc_errs]
        if len(symlink_errors) > pre_py_disc_errs
        else None
    )

    if not pyproj_files and not req_files and not pipfiles:
        return {
            "present": False,
            "runtime_deps": {},
            "runtime_extra_deps": {},
            "dev_optional_deps": {},
            "optional_deps": {},
            "deps": {},
            "runtime_dep_sources": {},
            "dev_dep_sources": {},
            "overridden_packages": set(),
            "lock_present": False,
            "any_lock_present": False,
            "lock_versions": {},
            "all_lock_versions": {},
            "locks_by_dir": {},
            "lock_error": None,
            "runtime_imports": set(),
            "test_imports": set(),
        }

    lock_err: str | None = req_include_err
    lock_present = False
    any_lock_present = False
    lock_versions: dict[str, set[str]] = {}
    all_lock_versions: dict[str, set[str]] = {}
    locks_by_dir: dict[str, list[tuple[str, dict[str, set[str]]]]] = {}
    overridden_packages: set[str] = set()
    dep_re = re.compile(r"^([A-Za-z0-9_.-]+)\s*(.*)$")
    runtime_deps: dict[str, str] = {}
    runtime_extra_deps: dict[str, str] = {}
    dev_optional_deps: dict[str, str] = {}
    optional_deps: dict[str, str] = {}
    runtime_dep_sources: dict[str, list[tuple[str, str]]] = {}
    dev_dep_sources: dict[str, list[tuple[str, str]]] = {}

    for cfg_path, cfg_rel in py_cfg_and_locks:
        fname = cfg_path.name
        cfg_dir = "" if cfg_path.parent == repo_dir else Path(cfg_rel).parent.as_posix()
        if cfg_dir == ".":
            cfg_dir = ""
        is_test_cfg_dir = any(
            part in ("test", "tests", "__tests__", "fixtures", "fuzz")
            for part in Path(cfg_rel).parts[:-1]
        )
        if fname in ("uv.toml", ".uv.toml"):
            try:
                uv_doc = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(uv_doc, dict):
                    _scan_uv_config_table(uv_doc, overridden_packages, dep_re)
            except Exception as exc:
                err_uv = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(err_uv)
                lock_err = lock_err or err_uv
        elif fname in ("poetry.toml", ".poetry.toml"):
            try:
                pt_doc = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(pt_doc, dict):
                    repos_tbl = pt_doc.get("repositories")
                    if isinstance(repos_tbl, dict):
                        for r_ent in repos_tbl.values():
                            if (
                                not isinstance(r_ent, dict)
                                or not isinstance(r_ent.get("url"), str)
                                or not _is_public_pypi_index(r_ent["url"])
                            ):
                                overridden_packages.add("*")
                    elif repos_tbl:
                        overridden_packages.add("*")
            except Exception as exc:
                err_pt = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(err_pt)
                lock_err = lock_err or err_pt
        elif fname in ("pdm.toml", ".pdm.toml"):
            try:
                pdm_doc = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(pdm_doc, dict):
                    _scan_pdm_config_doc(pdm_doc, overridden_packages)
            except Exception as exc:
                err_pdm = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(err_pdm)
                lock_err = lock_err or err_pdm
        elif fname in ("pip.conf", "pip.ini", "setup.cfg"):
            pip_txt = _read_text_bom_aware(cfg_path, cfg_rel, symlink_errors)
            if pip_txt is None:
                overridden_packages.add("*")
                lock_err = lock_err or symlink_errors[-1]
            else:
                _scan_pip_config_file(pip_txt, overridden_packages)
        elif fname == "Pipfile":
            try:
                pf_raw = _read_text_bom_aware(cfg_path, cfg_rel, symlink_errors)
                if pf_raw is None:
                    raise ValueError("non-UTF-8 BOM encoding refused")
                pf_doc = tomllib.loads(pf_raw)
                pub_pf_sources: set[str] = set()
                if isinstance(pf_doc, dict):
                    pf_sources = pf_doc.get("source")
                    if isinstance(pf_sources, list):
                        for pf_s in pf_sources:
                            if isinstance(pf_s, dict):
                                pf_u = pf_s.get("url")
                                pf_n = str(pf_s.get("name", ""))
                                if (
                                    pf_s.get("verify_ssl") is False
                                    or not isinstance(pf_u, str)
                                    or not _is_public_pypi_index(pf_u)
                                ):
                                    overridden_packages.add("*")
                                elif pf_n:
                                    pub_pf_sources.add(pf_n)
                    for pf_sec, pf_is_dev in (
                        ("packages", False),
                        ("dev-packages", True),
                    ):
                        pf_tbl = pf_doc.get(pf_sec)
                        if not isinstance(pf_tbl, dict):
                            continue
                        for pk, pv in pf_tbl.items():
                            pname = str(pk).lower()
                            if isinstance(pv, dict):
                                if any(
                                    fk in pv
                                    for fk in ("path", "file", "git", "uri", "editable")
                                ):
                                    _record_py_override(overridden_packages, pname)
                                p_idx = pv.get("index")
                                if (
                                    isinstance(p_idx, str)
                                    and p_idx not in pub_pf_sources
                                ):
                                    _record_py_override(overridden_packages, pname)
                                raw_v = str(pv.get("version", "*")).strip()
                            elif isinstance(pv, str):
                                raw_v = pv.strip()
                            else:
                                raw_v = "*"
                            pspec = "any" if raw_v in ("*", "") else raw_v
                            if pf_is_dev or is_test_cfg_dir:
                                optional_deps.setdefault(pname, pspec)
                                dev_optional_deps.setdefault(pname, pspec)
                                dev_dep_sources.setdefault(pname, []).append(
                                    (cfg_dir, pspec)
                                )
                            else:
                                runtime_deps.setdefault(pname, pspec)
                                runtime_dep_sources.setdefault(pname, []).append(
                                    (cfg_dir, pspec)
                                )
            except Exception as exc:
                err_pf = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(err_pf)
                lock_err = lock_err or err_pf
        elif fname == "Pipfile.lock":
            any_lock_present = True
            if not is_test_cfg_dir:
                lock_present = True
            try:
                pl_doc = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
                if not isinstance(pl_doc, dict):
                    raise ValueError("Pipfile.lock root must be an object")
                this_pl_map: dict[str, set[str]] = {}
                pub_pl_sources: set[str] = set()
                pl_meta = pl_doc.get("_meta")
                if isinstance(pl_meta, dict) and isinstance(
                    pl_meta.get("sources"), list
                ):
                    for pl_s in pl_meta["sources"]:
                        if isinstance(pl_s, dict):
                            pl_u = pl_s.get("url")
                            pl_n = str(pl_s.get("name", ""))
                            if (
                                pl_s.get("verify_ssl") is False
                                or not isinstance(pl_u, str)
                                or not _is_public_pypi_index(pl_u)
                            ):
                                overridden_packages.add("*")
                            elif pl_n:
                                pub_pl_sources.add(pl_n)
                for pl_sec in ("default", "develop"):
                    pl_tbl = pl_doc.get(pl_sec)
                    if not isinstance(pl_tbl, dict):
                        continue
                    for pk, pv in pl_tbl.items():
                        lp_name = str(pk).lower()
                        if isinstance(pv, dict):
                            v_raw = pv.get("version")
                            if isinstance(v_raw, str) and v_raw.startswith("=="):
                                clean_pl_ver = v_raw[2:].strip()
                                this_pl_map.setdefault(lp_name, set()).add(clean_pl_ver)
                                all_lock_versions.setdefault(lp_name, set()).add(
                                    clean_pl_ver
                                )
                                if not is_test_cfg_dir:
                                    lock_versions.setdefault(lp_name, set()).add(
                                        clean_pl_ver
                                    )
                            if any(
                                fk in pv
                                for fk in ("path", "file", "git", "uri", "editable")
                            ):
                                _record_py_override(overridden_packages, lp_name)
                            p_idx = pv.get("index")
                            if isinstance(p_idx, str) and p_idx not in pub_pl_sources:
                                _record_py_override(overridden_packages, lp_name)
                locks_by_dir.setdefault(cfg_dir, []).append((cfg_rel, this_pl_map))
            except Exception as exc:
                lock_err = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(lock_err)
        elif fname in ("uv.lock", "poetry.lock", "pdm.lock"):
            any_lock_present = True
            if not is_test_cfg_dir:
                lock_present = True
            try:
                ldata = tomllib.loads(cfg_path.read_text(encoding="utf-8-sig"))
                if not isinstance(ldata.get("package"), list):
                    raise ValueError("missing [[package]] array")
                this_uv_map: dict[str, set[str]] = {}
                for pkg in ldata["package"]:
                    if isinstance(pkg, dict) and "name" in pkg and "version" in pkg:
                        lp_name = str(pkg["name"]).lower()
                        lp_ver = str(pkg["version"])
                        this_uv_map.setdefault(lp_name, set()).add(lp_ver)
                        all_lock_versions.setdefault(lp_name, set()).add(lp_ver)
                        if not is_test_cfg_dir:
                            lock_versions.setdefault(lp_name, set()).add(lp_ver)
                        psrc = pkg.get("source")
                        if isinstance(psrc, dict):
                            if any(
                                k in psrc
                                for k in (
                                    "editable",
                                    "directory",
                                    "path",
                                    "git",
                                    "virtual",
                                )
                            ) or psrc.get("type") in (
                                "directory",
                                "file",
                                "git",
                                "url",
                            ):
                                _record_py_override(overridden_packages, lp_name)
                            if "registry" in psrc:
                                reg_u = psrc.get("registry")
                                if not isinstance(
                                    reg_u, str
                                ) or not _is_public_pypi_index(reg_u):
                                    _record_py_override(overridden_packages, lp_name)
                            if "url" in psrc:
                                u_val = psrc.get("url")
                                if not (
                                    psrc.get("type") in (None, "legacy")
                                    and isinstance(u_val, str)
                                    and _is_public_pypi_index(u_val)
                                ):
                                    _record_py_override(overridden_packages, lp_name)
                        elif isinstance(psrc, str) and psrc.strip():
                            _record_py_override(overridden_packages, lp_name)
                locks_by_dir.setdefault(cfg_dir, []).append((cfg_rel, this_uv_map))
            except Exception as exc:
                lock_err = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(lock_err)

    direct_url_re = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?\s*@")
    for pp in pyproj_files:
        pp_rel = pp.relative_to(repo_dir)
        pp_dir = (
            "" if pp.parent == repo_dir else pp.parent.relative_to(repo_dir).as_posix()
        )
        is_test_pp = any(
            part in ("test", "tests", "__tests__", "fixtures", "fuzz")
            for part in pp_rel.parts[:-1]
        )
        try:
            pdata = tomllib.loads(pp.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            err_pp = f"{pp_rel.as_posix()} failed to parse: {exc}"
            symlink_errors.append(err_pp)
            lock_err = lock_err or err_pp
            continue
        proj = pdata.get("project", {})
        if isinstance(proj, dict):
            for item in proj.get("dependencies", []):
                if isinstance(item, str):
                    if direct_url_re.match(item.strip()):
                        _record_py_override(
                            overridden_packages,
                            direct_url_re.match(item.strip()).group(1),  # type: ignore[union-attr]
                        )
                    m = dep_re.match(item.strip())
                    if m:
                        pname = m.group(1).lower()
                        pspec = m.group(2).strip() or "any"
                        if is_test_pp:
                            optional_deps[pname] = pspec
                            dev_optional_deps[pname] = pspec
                            dev_dep_sources.setdefault(pname, []).append(
                                (pp_dir, pspec)
                            )
                        else:
                            runtime_deps[pname] = pspec
                            runtime_dep_sources.setdefault(pname, []).append(
                                (pp_dir, pspec)
                            )
            opt = proj.get("optional-dependencies", {})
            if isinstance(opt, dict):
                for group_name, extra_list in opt.items():
                    is_dev_group = str(group_name).strip().lower() in DEV_EXTRA_GROUPS
                    for item in extra_list:
                        if isinstance(item, str):
                            if direct_url_re.match(item.strip()):
                                overridden_packages.add(
                                    direct_url_re.match(item.strip()).group(1).lower()  # type: ignore[union-attr]
                                )
                            m = dep_re.match(item.strip())
                            if m:
                                pname = m.group(1).lower()
                                pspec = m.group(2).strip() or "any"
                                optional_deps[pname] = pspec
                                dev_dep_sources.setdefault(pname, []).append(
                                    (pp_dir, pspec)
                                )
                                if is_dev_group:
                                    dev_optional_deps[pname] = pspec
                                else:
                                    runtime_extra_deps[pname] = pspec
        # PEP 735 [dependency-groups]
        dep_groups = pdata.get("dependency-groups")
        if isinstance(dep_groups, dict):
            for group_name, grp_list in dep_groups.items():
                if not isinstance(grp_list, list):
                    continue
                is_dev_group = str(group_name).strip().lower() in DEV_EXTRA_GROUPS
                for item in grp_list:
                    if isinstance(item, str):
                        if direct_url_re.match(item.strip()):
                            overridden_packages.add(
                                direct_url_re.match(item.strip()).group(1).lower()  # type: ignore[union-attr]
                            )
                        m = dep_re.match(item.strip())
                        if m:
                            pname = m.group(1).lower()
                            pspec = m.group(2).strip() or "any"
                            optional_deps[pname] = pspec
                            dev_dep_sources.setdefault(pname, []).append(
                                (pp_dir, pspec)
                            )
                            if is_dev_group:
                                dev_optional_deps[pname] = pspec
                            else:
                                runtime_extra_deps[pname] = pspec
        # uv [tool.uv], [tool.uv.pip], [tool.uv.sources], [tool.uv.override-dependencies], and index redirects
        uv_cfg = (
            pdata.get("tool", {}).get("uv")
            if isinstance(pdata.get("tool"), dict)
            else None
        )
        if isinstance(uv_cfg, dict):
            _scan_uv_config_table(uv_cfg, overridden_packages, dep_re)
        pdm_cfg = (
            pdata.get("tool", {}).get("pdm")
            if isinstance(pdata.get("tool"), dict)
            else None
        )
        if isinstance(pdm_cfg, dict):
            pdm_sources = pdm_cfg.get("source")
            if isinstance(pdm_sources, list):
                for pdm_src in pdm_sources:
                    if isinstance(pdm_src, dict):
                        purl = pdm_src.get("url")
                        if not isinstance(purl, str) or not _is_public_pypi_index(purl):
                            overridden_packages.add("*")
            pdm_ov = (
                pdm_cfg.get("resolution", {}).get("overrides")
                if isinstance(pdm_cfg.get("resolution"), dict)
                else None
            )
            if isinstance(pdm_ov, dict):
                for pok in pdm_ov:
                    _record_py_override(overridden_packages, str(pok))
        # Poetry [tool.poetry.dependencies], [tool.poetry.dev-dependencies], [tool.poetry.group.*.dependencies], [[tool.poetry.source]]
        poetry = (
            pdata.get("tool", {}).get("poetry")
            if isinstance(pdata.get("tool"), dict)
            else None
        )
        if isinstance(poetry, dict):
            p_sources = poetry.get("source")
            if isinstance(p_sources, list):
                for psrc_ent in p_sources:
                    if (
                        isinstance(psrc_ent, dict)
                        and str(psrc_ent.get("priority", "")).lower() != "explicit"
                    ):
                        surl = psrc_ent.get("url")
                        if not isinstance(surl, str) or not _is_public_pypi_index(surl):
                            overridden_packages.add("*")
            p_deps = poetry.get("dependencies")
            if isinstance(p_deps, dict):
                for k, v in p_deps.items():
                    if k.lower() == "python":
                        continue
                    if isinstance(v, dict) and any(
                        fk in v for fk in ("path", "git", "url", "develop", "source")
                    ):
                        _record_py_override(overridden_packages, k)
                    v_str = (
                        v
                        if isinstance(v, str)
                        else (
                            v.get("version", "any")
                            if isinstance(v, dict) and isinstance(v.get("version"), str)
                            else "any"
                        )
                    )
                    if is_test_pp:
                        optional_deps.setdefault(k.lower(), v_str)
                        dev_optional_deps.setdefault(k.lower(), v_str)
                        dev_dep_sources.setdefault(k.lower(), []).append(
                            (pp_dir, v_str)
                        )
                    else:
                        runtime_deps.setdefault(k.lower(), v_str)
                        runtime_dep_sources.setdefault(k.lower(), []).append(
                            (pp_dir, v_str)
                        )
            p_dev = poetry.get("dev-dependencies")
            if isinstance(p_dev, dict):
                for k, v in p_dev.items():
                    pname = k.lower()
                    if isinstance(v, dict) and any(
                        fk in v for fk in ("path", "git", "url", "develop", "source")
                    ):
                        _record_py_override(overridden_packages, pname)
                    pspec = str(v) if isinstance(v, str) else "any"
                    optional_deps[pname] = pspec
                    dev_optional_deps[pname] = pspec
                    dev_dep_sources.setdefault(pname, []).append((pp_dir, pspec))
            p_groups = poetry.get("group")
            if isinstance(p_groups, dict):
                for gname, gobj in p_groups.items():
                    if not isinstance(gobj, dict) or not isinstance(
                        gobj.get("dependencies"), dict
                    ):
                        continue
                    is_dev_group = str(gname).strip().lower() in DEV_EXTRA_GROUPS
                    for k, v in gobj["dependencies"].items():
                        if k.lower() == "python":
                            continue
                        pname = k.lower()
                        if isinstance(v, dict) and any(
                            fk in v
                            for fk in ("path", "git", "url", "develop", "source")
                        ):
                            _record_py_override(overridden_packages, pname)
                        pspec = str(v) if isinstance(v, str) else "any"
                        optional_deps[pname] = pspec
                        dev_dep_sources.setdefault(pname, []).append((pp_dir, pspec))
                        if is_dev_group:
                            dev_optional_deps[pname] = pspec
                        else:
                            runtime_extra_deps[pname] = pspec

    req_line_re = re.compile(r"^([A-Za-z0-9_.-]+)\s*(.*)$")
    repo_resolved = repo_dir.resolve()
    visited_reqs: set[tuple[Path, bool, bool]] = set()
    req_runtime_specs: dict[str, list[str]] = {}
    req_dev_specs: dict[str, list[str]] = {}
    req_rt_dir_specs: dict[tuple[str, str], list[str]] = {}
    req_dev_dir_specs: dict[tuple[str, str], list[str]] = {}
    runtime_constraints: dict[str, list[str]] = {}
    dev_constraints: dict[str, list[str]] = {}

    def _clean_py_spec_clauses(raw_spec: str) -> list[str]:
        s = raw_spec.strip().split(";", 1)[0].strip()
        if s.startswith("[") and "]" in s:
            s = s.split("]", 1)[1].strip()
        if not s or s == "any":
            return []
        return [c.strip() for c in s.split(",") if c.strip()]

    def _merge_py_specs(declared_specs: list[str], constraint_specs: list[str]) -> str:
        if "editable" in declared_specs:
            return "editable"
        clauses: list[str] = []
        for sp in [*declared_specs, *constraint_specs]:
            for cl in _clean_py_spec_clauses(sp):
                if cl not in clauses:
                    clauses.append(cl)
        return ",".join(clauses) if clauses else "any"

    def _load_requirements_file(
        rf_path: Path, inherited_dev: bool, is_constraint: bool
    ) -> None:
        nonlocal lock_err
        resolved_rf = rf_path.resolve()
        rel_posix = resolved_rf.relative_to(repo_resolved).as_posix()
        is_dev_req = inherited_dev or _is_dev_requirements_path(rel_posix)
        visit_key = (resolved_rf, is_dev_req, is_constraint)
        if visit_key in visited_reqs:
            return
        visited_reqs.add(visit_key)

        rf_dir = (
            ""
            if resolved_rf.parent == repo_resolved
            else resolved_rf.parent.relative_to(repo_resolved).as_posix()
        )
        raw_req_txt = _read_text_bom_aware(rf_path, rel_posix, symlink_errors)
        if raw_req_txt is None:
            overridden_packages.add("*")
            lock_err = lock_err or symlink_errors[-1]
            return
        joined_lines: list[str] = []
        cont_buf = ""
        for rl in raw_req_txt.splitlines():
            no_comment = re.sub(r"(?:^|\s)#.*$", "", rl)
            if no_comment.endswith("\\"):
                cont_buf += no_comment[:-1].strip() + " "
            else:
                joined_lines.append((cont_buf + no_comment).strip())
                cont_buf = ""
        if cont_buf.strip():
            joined_lines.append(cont_buf.strip())

        def _handle_editable_target(ed_target: str) -> None:
            m_egg = re.search(r"#egg=([A-Za-z0-9_.-]+)", ed_target)
            if m_egg:
                ename = m_egg.group(1).lower()
                _record_py_override(overridden_packages, ename)
                if not is_constraint:
                    t_map = req_dev_specs if is_dev_req else req_runtime_specs
                    t_map.setdefault(ename, []).append("editable")
            raw_loc = ed_target.split("#", 1)[0].strip()
            if raw_loc.startswith("file://"):
                raw_loc = raw_loc[len("file://") :]
            if not raw_loc or "://" in raw_loc or raw_loc.startswith("git+"):
                overridden_packages.add("*")
                return
            clean_dir = raw_loc.rstrip("/")
            pyproj_rel = (
                "pyproject.toml"
                if clean_dir in ("", ".")
                else f"{clean_dir}/pyproject.toml"
            )
            setup_py_rel = (
                "setup.py" if clean_dir in ("", ".") else f"{clean_dir}/setup.py"
            )
            setup_cfg_rel = (
                "setup.cfg" if clean_dir in ("", ".") else f"{clean_dir}/setup.cfg"
            )
            cand_pp = resolve_in_repo_relative_file(
                repo_dir, rf_path.parent, pyproj_rel
            )
            if cand_pp is None:
                overridden_packages.add("*")
                return
            try:
                ed_toml = tomllib.loads(cand_pp.read_text(encoding="utf-8"))
                ed_name = ed_toml.get("project", {}).get("name") or (
                    ed_toml.get("tool", {}).get("poetry", {}).get("name")
                    if isinstance(ed_toml.get("tool"), dict)
                    and isinstance(ed_toml["tool"].get("poetry"), dict)
                    else None
                )
            except Exception:
                ed_name = None
            if (
                not isinstance(ed_name, str)
                or not ed_name.strip()
                or resolve_in_repo_relative_file(repo_dir, rf_path.parent, setup_py_rel)
                is not None
                or resolve_in_repo_relative_file(
                    repo_dir, rf_path.parent, setup_cfg_rel
                )
                is not None
            ):
                overridden_packages.add("*")
                return
            _record_py_override(overridden_packages, ed_name)

        for line in joined_lines:
            if not line:
                continue
            if line.startswith("-"):
                try:
                    parts = shlex.split(line)
                except ValueError:
                    parts = line.split()
                idx_p = 0
                while idx_p < len(parts):
                    tok = parts[idx_p]
                    inc_target: str | None = None
                    inc_is_constraint = is_constraint
                    if tok in ("-r", "--requirement", "-c", "--constraint"):
                        inc_is_constraint = tok in ("-c", "--constraint")
                        if idx_p + 1 < len(parts):
                            inc_target = parts[idx_p + 1]
                            idx_p += 1
                        else:
                            err = (
                                f"{rel_posix} has incomplete include directive {tok!r}"
                            )
                            symlink_errors.append(err)
                            lock_err = lock_err or err
                    elif tok.startswith(("--requirement=", "--constraint=")):
                        inc_is_constraint = tok.startswith("--constraint=")
                        inc_target = tok.split("=", 1)[1]
                    elif (
                        (tok.startswith("-r") or tok.startswith("-c"))
                        and len(tok) > 2
                        and not tok.startswith("--")
                    ):
                        inc_is_constraint = tok.startswith("-c")
                        inc_target = tok[2:]
                    elif tok in ("-e", "--editable"):
                        if idx_p + 1 < len(parts):
                            _handle_editable_target(parts[idx_p + 1])
                            idx_p += 1
                        else:
                            overridden_packages.add("*")
                    elif tok.startswith("--editable="):
                        _handle_editable_target(tok.split("=", 1)[1])
                    elif (
                        tok.startswith("-e")
                        and len(tok) > 2
                        and not tok.startswith("--")
                    ):
                        _handle_editable_target(tok[2:])
                    elif (
                        tok in ("-f", "--find-links", "--no-index")
                        or tok.startswith("--find-links=")
                        or (
                            tok.startswith("-f")
                            and len(tok) > 2
                            and not tok.startswith("--")
                        )
                    ):
                        if tok in ("-f", "--find-links") and idx_p + 1 < len(parts):
                            idx_p += 1
                        overridden_packages.add("*")
                    elif tok in ("-i", "--index-url", "--extra-index-url"):
                        if idx_p + 1 < len(parts):
                            idx_url = parts[idx_p + 1]
                            idx_p += 1
                            if not _is_public_pypi_index(idx_url):
                                overridden_packages.add("*")
                        else:
                            overridden_packages.add("*")
                    elif tok.startswith(("--index-url=", "--extra-index-url=")):
                        if not _is_public_pypi_index(tok.split("=", 1)[1]):
                            overridden_packages.add("*")
                    elif (
                        tok.startswith("-i")
                        and len(tok) > 2
                        and not tok.startswith("--")
                    ):
                        if not _is_public_pypi_index(tok[2:]):
                            overridden_packages.add("*")
                    if inc_target is not None:
                        if "://" in inc_target or Path(inc_target).is_absolute():
                            err = f"{rel_posix} includes non-local or absolute requirement path {inc_target!r} (refused)"
                            symlink_errors.append(err)
                            lock_err = lock_err or err
                        else:
                            cand_inc = resolve_in_repo_relative_file(
                                repo_dir, rf_path.parent, inc_target
                            )
                            if cand_inc is None:
                                err = f"{rel_posix} includes missing, symlinked, or out-of-repository file {inc_target!r}"
                                symlink_errors.append(err)
                                lock_err = lock_err or err
                            else:
                                _load_requirements_file(
                                    cand_inc, is_dev_req, inc_is_constraint
                                )
                    idx_p += 1
                continue

            if re.search(
                r"(?:^|\s)(?:(?:--find-links|--no-index|--extra-index-url|--index-url)(?:=|\s|$)|-[fi](?:\S|$))",
                line,
            ):
                overridden_packages.add("*")
            if line.startswith(("./", "../", "/", "file:", "git+", "http:", "https:")):
                overridden_packages.add("*")
                continue
            req_part = line.split(" --", 1)[0].split("\t--", 1)[0].strip()
            if direct_url_re.match(req_part):
                _record_py_override(
                    overridden_packages,
                    direct_url_re.match(req_part).group(1),  # type: ignore[union-attr]
                )
            m = req_line_re.match(req_part)
            if m:
                pname = m.group(1).lower()
                pspec = m.group(2).strip() or "any"
                if is_constraint:
                    c_map = dev_constraints if is_dev_req else runtime_constraints
                    c_map.setdefault(pname, []).append(pspec)
                elif is_dev_req:
                    req_dev_specs.setdefault(pname, []).append(pspec)
                    req_dev_dir_specs.setdefault((rf_dir, pname), []).append(pspec)
                else:
                    req_runtime_specs.setdefault(pname, []).append(pspec)
                    req_rt_dir_specs.setdefault((rf_dir, pname), []).append(pspec)

    def _prescan_req_references(
        rf_path: Path,
        parent_is_constraint: bool,
        seen: set[tuple[Path, bool]],
        ref_by_r: set[Path],
        ref_by_c: set[Path],
    ) -> None:
        res_p = rf_path.resolve()
        skey = (res_p, parent_is_constraint)
        if skey in seen:
            return
        seen.add(skey)
        joined_l: list[str] = []
        cbuf = ""
        for rl in (
            _read_text_bom_aware(rf_path, rf_path.name, symlink_errors) or ""
        ).splitlines():
            nc = re.sub(r"(?:^|\s)#.*$", "", rl)
            if nc.endswith("\\"):
                cbuf += nc[:-1].strip() + " "
            else:
                joined_l.append((cbuf + nc).strip())
                cbuf = ""
        if cbuf.strip():
            joined_l.append(cbuf.strip())
        for ln in joined_l:
            if not ln.startswith("-"):
                continue
            try:
                pts = shlex.split(ln)
            except ValueError:
                pts = ln.split()
            ip = 0
            while ip < len(pts):
                tk = pts[ip]
                itgt: str | None = None
                ic = parent_is_constraint
                if tk in ("-r", "--requirement", "-c", "--constraint"):
                    ic = tk in ("-c", "--constraint")
                    if ip + 1 < len(pts):
                        itgt = pts[ip + 1]
                        ip += 1
                elif tk.startswith(("--requirement=", "--constraint=")):
                    ic = tk.startswith("--constraint=")
                    itgt = tk.split("=", 1)[1]
                elif (
                    (tk.startswith("-r") or tk.startswith("-c"))
                    and len(tk) > 2
                    and not tk.startswith("--")
                ):
                    ic = tk.startswith("-c")
                    itgt = tk[2:]
                if itgt is not None:
                    c_inc = resolve_in_repo_relative_file(
                        repo_dir, rf_path.parent, itgt
                    )
                    if c_inc is not None:
                        c_res = c_inc.resolve()
                        if ic:
                            ref_by_c.add(c_res)
                        else:
                            ref_by_r.add(c_res)
                        _prescan_req_references(c_inc, ic, seen, ref_by_r, ref_by_c)
                ip += 1

    # Load non-dev requirement roots first so shared sub-includes classify as runtime when reachable from runtime roots.
    sorted_reqs = sorted(
        set(req_files),
        key=lambda p: (
            _is_dev_requirements_path(
                p.resolve().relative_to(repo_resolved).as_posix()
            ),
            p.as_posix(),
        ),
    )
    ref_by_r: set[Path] = set()
    ref_by_c: set[Path] = set()
    prescan_seen: set[tuple[Path, bool]] = set()
    for rf in sorted_reqs:
        rf_rel = rf.resolve().relative_to(repo_resolved).as_posix()
        _prescan_req_references(
            rf,
            _is_constraint_requirements_path(rf_rel),
            prescan_seen,
            ref_by_r,
            ref_by_c,
        )

    for rf in sorted_reqs:
        rf_res = rf.resolve()
        rf_rel = rf_res.relative_to(repo_resolved).as_posix()
        root_is_constraint = (
            rf_res in ref_by_c or _is_constraint_requirements_path(rf_rel)
        ) and (rf_res not in ref_by_r)
        _load_requirements_file(rf, False, root_is_constraint)

    # Apply collected constraints order-independently only to actually declared dependencies (constraints never install packages).
    for existing_rt in list(runtime_deps.keys()):
        if existing_rt in runtime_constraints:
            runtime_deps[existing_rt] = _merge_py_specs(
                [runtime_deps[existing_rt]], runtime_constraints[existing_rt]
            )
            if existing_rt in runtime_dep_sources:
                runtime_dep_sources[existing_rt] = [
                    (
                        mdir,
                        _merge_py_specs([mspec], runtime_constraints[existing_rt]),
                    )
                    for mdir, mspec in runtime_dep_sources[existing_rt]
                ]
    for existing_dev in list(dev_dep_sources.keys()):
        c_list = [
            *runtime_constraints.get(existing_dev, []),
            *dev_constraints.get(existing_dev, []),
        ]
        if c_list:
            dev_dep_sources[existing_dev] = [
                (mdir, _merge_py_specs([mspec], c_list))
                for mdir, mspec in dev_dep_sources[existing_dev]
            ]
    for pname, rspecs in req_runtime_specs.items():
        merged_rt = _merge_py_specs(rspecs, runtime_constraints.get(pname, []))
        if pname in runtime_deps:
            runtime_deps[pname] = _merge_py_specs([runtime_deps[pname]], [merged_rt])
        else:
            runtime_deps[pname] = merged_rt
        if merged_rt != "editable":
            runtime_extra_deps.setdefault(pname, merged_rt)
        else:
            optional_deps.setdefault(pname, "editable")
            runtime_extra_deps.setdefault(pname, "editable")
    for (rf_d, pname), dir_rspecs in req_rt_dir_specs.items():
        runtime_dep_sources.setdefault(pname, []).append(
            (rf_d, _merge_py_specs(dir_rspecs, runtime_constraints.get(pname, [])))
        )

    for pname, dspecs in req_dev_specs.items():
        merged_dev = _merge_py_specs(
            dspecs,
            [*runtime_constraints.get(pname, []), *dev_constraints.get(pname, [])],
        )
        optional_deps.setdefault(pname, merged_dev)
        dev_optional_deps.setdefault(pname, merged_dev)
    for (rf_d, pname), dir_dspecs in req_dev_dir_specs.items():
        dev_dep_sources.setdefault(pname, []).append(
            (
                rf_d,
                _merge_py_specs(
                    dir_dspecs,
                    [
                        *runtime_constraints.get(pname, []),
                        *dev_constraints.get(pname, []),
                    ],
                ),
            )
        )

    runtime_imports: set[str] = set()
    test_imports: set[str] = set()
    for py_file in iter_repo_files(
        repo_dir, suffixes={".py"}, extra_skip_dirs=frozenset({"testdata"})
    ):
        rel_parts = py_file.relative_to(repo_dir).parts
        target = (
            test_imports
            if any(
                p in ("tests", "test", "__tests__", "fixtures", "fuzz", "scripts")
                for p in rel_parts[:-1]
            )
            or py_file.name.startswith("test_")
            else runtime_imports
        )
        target.update(
            extract_python_ast_imports(
                py_file.read_text(encoding="utf-8", errors="replace")
            )
        )
    all_deps = {**optional_deps, **runtime_deps}
    return {
        "present": True,
        "runtime_deps": runtime_deps,
        "runtime_extra_deps": runtime_extra_deps,
        "dev_optional_deps": dev_optional_deps,
        "optional_deps": optional_deps,
        "deps": all_deps,
        "runtime_dep_sources": runtime_dep_sources,
        "dev_dep_sources": dev_dep_sources,
        "overridden_packages": overridden_packages,
        "lock_present": lock_present,
        "any_lock_present": any_lock_present,
        "lock_versions": lock_versions,
        "all_lock_versions": all_lock_versions,
        "locks_by_dir": locks_by_dir,
        "lock_error": lock_err,
        "runtime_imports": runtime_imports,
        "test_imports": test_imports,
    }


def _scan_same_line_js_regex(src: str, start_idx: int) -> tuple[bool, int, str, str]:
    """Attempt to scan a single-line /pattern/flags literal starting at start_idx."""
    n = len(src)
    j = start_idx + 1
    in_char_class = False
    while j < n and src[j] not in ("\n", "\r"):
        if src[j] == "\\":
            if j + 1 >= n or src[j + 1] in ("\n", "\r"):
                return False, start_idx, "", ""
            j += 2
            continue
        if src[j] == "[":
            in_char_class = True
        elif src[j] == "]" and in_char_class:
            in_char_class = False
        elif src[j] == "/" and not in_char_class:
            body = src[start_idx + 1 : j]
            if not body:
                return False, start_idx, "", ""
            j += 1
            f_start = j
            while j < n and (src[j].isalnum() or src[j] in ("_", "$")):
                j += 1
            flags = src[f_start:j]
            return True, j, body, flags
        j += 1
    return False, start_idx, "", ""


def _can_follow_ts_type_args_in_expr(
    tokens: list[tuple[str, str, bool, int, int, int, int, int]], close_j: int
) -> bool:
    """Match TypeScript parser.ts canFollowTypeArgumentsInExpression() after `expr<...>`."""
    tlen = len(tokens)
    nxt_idx = close_j + 1
    if nxt_idx >= tlen:
        return True
    nk, nv, n_nl, _, _, _, n_s, n_e = tokens[nxt_idx]
    if (nk, nv) == ("SYM", "(") or nk == "TPL":
        return True
    # Relational `>=` or bitshift `>>` / `>>>` immediately attached to `>` is not a generic close
    if (
        not n_nl
        and tokens[close_j][7] == n_s
        and (nk, nv) in (("SYM", ">"), ("SYM", "="))
    ):
        if (nk, nv) == ("SYM", ">"):
            return False
        # `>=` unless it is `>==` (which cannot occur, whereas `fn<T>==1` has `==` after `>`)
        if not (
            nxt_idx + 1 < tlen
            and tokens[nxt_idx + 1][:2] == ("SYM", "=")
            and tokens[nxt_idx + 1][6] == n_e
        ):
            return False
    if n_nl:
        return True
    if (nk, nv) in (
        ("SYM", ";"),
        ("SYM", ","),
        ("SYM", ")"),
        ("SYM", "]"),
        ("SYM", "}"),
        ("EXPR_RBRACE", "}"),
        ("SYM", ":"),
        ("SYM", "."),
        ("SYM", "?"),
        ("SYM", "*"),
        ("SYM", "/"),
        ("SYM", "%"),
        ("SYM", "&"),
        ("SYM", "|"),
        ("SYM", "^"),
        ("ID", "in"),
        ("ID", "instanceof"),
        ("ID", "as"),
        ("ID", "satisfies"),
    ):
        return True
    if (
        (nk, nv) == ("SYM", "<")
        and nxt_idx + 1 < tlen
        and tokens[nxt_idx + 1][:2] == ("SYM", "<")
        and tokens[nxt_idx + 1][6] == n_e
    ):
        return True
    if (
        (nk, nv) in (("SYM", "="), ("SYM", "!"))
        and nxt_idx + 1 < tlen
        and tokens[nxt_idx + 1][:2] == ("SYM", "=")
        and tokens[nxt_idx + 1][6] == n_e
    ):
        return True
    return False


def _find_ts_generic_close(
    tokens: list[tuple[str, str, bool, int, int, int, int, int]], open_idx: int
) -> int | None:
    """If tokens[open_idx] is `<` starting a TS generic parameter/argument list or `<Type>expr` cast, return matching `>` index."""
    tlen = len(tokens)
    if open_idx >= tlen or tokens[open_idx][:2] != ("SYM", "<"):
        return None
    _, _, _, open_bd, open_pd, open_bkd, _, _ = tokens[open_idx]
    angle_d = 1
    close_j = -1
    j = open_idx + 1
    while j < tlen:
        jk, jv, j_nl, j_bd, j_pd, j_bkd, j_s, j_e = tokens[j]
        if (
            j_bd < open_bd
            or (j_bd == open_bd and j_pd < open_pd)
            or (j_bd == open_bd and j_pd == open_pd and j_bkd < open_bkd)
        ):
            return None
        if (j_bd, j_pd, j_bkd) == (open_bd, open_pd, open_bkd):
            if (jk, jv) == ("SYM", ";"):
                return None
            # Binary logical/equality/arithmetic tokens at top level of `<...>` cannot appear in TS TypeArguments
            if angle_d == 1:
                if (jk, jv) in (("SYM", "+"), ("SYM", "/"), ("SYM", "%")):
                    return None
                if (
                    jk == "SYM"
                    and jv in ("&", "|", "?")
                    and j + 1 < tlen
                    and tokens[j + 1][:2] == ("SYM", jv)
                    and tokens[j + 1][6] == j_e
                ):
                    return None
                if (
                    jk == "SYM"
                    and jv in ("=", "!", "<")
                    and j + 1 < tlen
                    and tokens[j + 1][:2] == ("SYM", "=")
                    and tokens[j + 1][6] == j_e
                ):
                    return None
            if (jk, jv) == ("SYM", "<"):
                angle_d += 1
            elif (jk, jv) == ("SYM", ">") and not (
                tokens[j - 1][:2] == ("SYM", "=") and tokens[j - 1][7] == j_s
            ):
                angle_d -= 1
                if angle_d == 0:
                    close_j = j
                    break
        j += 1
    if close_j == -1 or close_j == open_idx + 1:
        return None

    prev = tokens[open_idx - 1][:2] if open_idx > 0 else ("", "")
    prev2 = tokens[open_idx - 2][:2] if open_idx >= 2 else ("", "")
    after = tokens[close_j + 1][:2] if close_j + 1 < tlen else ("", "")

    # `class Name<...>` or `class<...>`
    if (
        prev == ("ID", "class") or (prev[0] == "ID" and prev2 == ("ID", "class"))
    ) and after in (("SYM", "{"), ("ID", "extends"), ("ID", "implements")):
        return close_j

    # `function name<...>(` or `function* name<...>(` or `function<...>(` or `function*<...>(`
    if after == ("SYM", "(") and (
        prev == ("ID", "function")
        or (prev == ("SYM", "*") and prev2 == ("ID", "function"))
        or (prev[0] == "ID" and prev2 == ("ID", "function"))
        or (
            prev[0] == "ID"
            and prev2 == ("SYM", "*")
            and open_idx >= 3
            and tokens[open_idx - 3][:2] == ("ID", "function")
        )
    ):
        return close_j

    # Optional-chaining generic call/instantiation `fn?.<...>()`
    if (
        prev == ("SYM", ".")
        and prev2 == ("SYM", "?")
        and _can_follow_ts_type_args_in_expr(tokens, close_j)
    ):
        return close_j

    # Prefix `<T ...>(...) => ...` generic arrow function or `<Type>expr` angle-bracket type assertion
    non_operand_syms = frozenset({"=", "(", "[", ",", ":", "?", ";", "{", "}", "!"})
    non_operand_ids = frozenset(
        {
            "return",
            "export",
            "default",
            "async",
            "yield",
            "await",
            "throw",
            "case",
        }
    )
    is_prefix_pos = (
        open_idx == 0
        or (prev[0] == "SYM" and prev[1] in non_operand_syms)
        or (
            prev == ("SYM", ">")
            and open_idx >= 2
            and tokens[open_idx - 2][:2] == ("SYM", "=")
        )
        or (prev[0] == "ID" and prev[1] in non_operand_ids)
    )
    if is_prefix_pos:
        if (
            after == ("SYM", "(")
            or after[0] in ("ID", "NUM", "STR", "TPL")
            or after
            in (
                ("SYM", "{"),
                ("SYM", "["),
            )
        ):
            return close_j

    # Method declaration (`m<T>()` / `["m"]<T>()` / `*["m"]<T>()`) or generic call / `new Cls<...>()` / TS 4.7 instantiation expression
    non_target_ids = frozenset(
        {
            "const",
            "let",
            "var",
            "if",
            "else",
            "for",
            "while",
            "do",
            "switch",
            "try",
            "catch",
            "finally",
            "in",
            "of",
            "instanceof",
            "typeof",
            "void",
            "delete",
            "new",
        }
    )
    is_expr_or_member_target = (
        prev[0] == "ID" and prev[1] not in non_target_ids
    ) or prev in (("SYM", "]"), ("SYM", ")"))
    if is_expr_or_member_target and _can_follow_ts_type_args_in_expr(tokens, close_j):
        return close_j

    return None


def _compute_ts_type_only_positions(
    tokens: list[tuple[str, str, bool, int, int, int, int, int]],
) -> list[bool]:
    """Identify tokens inside TypeScript type-only declarations/annotations (`type T = ...`, `interface`, `implements`, `<...>`, `: T`, `as T`, `satisfies T`)."""
    tlen = len(tokens)
    is_type = [False] * tlen
    brace_kinds: list[tuple[str, int, int]] = []  # (kind, open_pd, open_bkd)
    ternary_q_depths: list[tuple[int, int, int]] = []
    in_case_label = False
    pending_class_header = False

    mode: str | None = (
        None  # "ALIAS" | "INTERFACE" | "IMPLEMENTS" | "GENERIC" | "ANNOT"
    )
    generic_end_idx = -1
    base_depths = (0, 0, 0)
    alias_saw_eq = False
    annot_just_started = False
    annot_after_rparen = False
    annot_is_assertion = False
    type_angle_d = 0

    type_cont_prev = frozenset(
        {
            "=",
            "|",
            "&",
            "?",
            ":",
            "<",
            ",",
            "extends",
            "keyof",
            "typeof",
            "readonly",
            "infer",
        }
    )
    type_cont_curr = frozenset({"|", "&", "?", ":", "extends"})
    obj_brace_prev_syms = frozenset({"=", "(", "[", ",", ":", "?"})
    obj_brace_prev_ids = frozenset({"return", "yield", "await", "throw", "case"})
    value_bin_ops = frozenset({"+", "-", "*", "/", "%"})
    non_expr_end_ids = frozenset(
        {
            "const",
            "let",
            "var",
            "function",
            "class",
            "return",
            "throw",
            "case",
            "delete",
            "void",
            "typeof",
            "await",
            "yield",
            "new",
            "export",
            "default",
            "import",
            "if",
            "else",
            "for",
            "while",
            "do",
            "switch",
            "try",
            "catch",
            "finally",
            "in",
            "of",
            "instanceof",
            "extends",
            "implements",
            "type",
            "interface",
            "declare",
        }
    )
    assertion_non_type_next = frozenset(
        {
            ("SYM", ":"),
            ("SYM", ","),
            ("SYM", ";"),
            ("SYM", ")"),
            ("SYM", "]"),
            ("SYM", "}"),
            ("SYM", "="),
        }
    )

    at_stmt_flags = [False] * tlen
    for k in range(tlen):
        prev_p = tokens[k - 1][:2] if k > 0 else ("", "")
        tok_nl_k = tokens[k][2]
        at_stmt_flags[k] = (
            k == 0
            or prev_p
            in (
                ("SYM", ";"),
                ("SYM", "}"),
                ("EXPR_RBRACE", "}"),
                ("SYM", "{"),
                ("REGEX", ""),
                ("COND_RPAREN", ")"),
                ("ID", "else"),
                ("ID", "do"),
            )
            or (
                tok_nl_k
                and (
                    prev_p[0]
                    in (
                        "ID",
                        "NUM",
                        "STR",
                        "TPL",
                        "POST_INCDEC",
                        "JSX_ELEM",
                    )
                    or prev_p in (("SYM", ")"), ("SYM", "]"))
                )
            )
        )

    for k in range(tlen):
        tk, tv, tok_nl, bd, pd, bkd, t_s, t_e = tokens[k]
        prev = tokens[k - 1][:2] if k > 0 else ("", "")
        nxt = tokens[k + 1][:2] if k + 1 < tlen else ("", "")
        at_stmt = at_stmt_flags[k]

        # Check whether an active type mode terminates before token k
        if mode == "GENERIC":
            if k > generic_end_idx:
                mode = None
        elif mode == "IMPLEMENTS":
            if (
                (bd, pd, bkd) == base_depths
                and type_angle_d == 0
                and (tk, tv) == ("SYM", "{")
            ):
                mode = None
        elif mode == "ALIAS":
            if (bd, pd, bkd) == base_depths and type_angle_d == 0:
                if (tk, tv) == ("SYM", ";"):
                    mode = None
                elif alias_saw_eq and tok_nl:
                    prev_val = prev[1]
                    if prev_val not in type_cont_prev and tv not in type_cont_curr:
                        mode = None
        elif mode == "ANNOT":
            cur_d = (bd, pd, bkd)
            if (
                bd < base_depths[0]
                or (bd == base_depths[0] and pd < base_depths[1])
                or (
                    bd == base_depths[0]
                    and pd == base_depths[1]
                    and bkd < base_depths[2]
                )
            ):
                mode = None
            elif cur_d == base_depths and type_angle_d == 0:
                is_arrow = (
                    (tk, tv) == ("SYM", "=")
                    and nxt == ("SYM", ">")
                    and k + 1 < tlen
                    and tokens[k + 1][6] == t_e
                )
                is_short_circuit = (
                    k + 1 < tlen
                    and tokens[k + 1][6] == t_e
                    and tk == "SYM"
                    and tv in ("|", "&", "?")
                    and nxt == ("SYM", tv)
                )
                if is_arrow:
                    if annot_after_rparen or annot_is_assertion:
                        mode = None
                elif (tk, tv) in (
                    ("SYM", "="),
                    ("SYM", ";"),
                    ("SYM", ","),
                    ("SYM", ")"),
                    ("SYM", "]"),
                    ("SYM", "}"),
                    ("EXPR_RBRACE", "}"),
                ):
                    mode = None
                elif (tk, tv) == ("SYM", "{") and not annot_just_started:
                    # Function/method runtime body after return-type annotation
                    mode = None
                elif annot_is_assertion and (
                    (tk == "SYM" and tv in value_bin_ops) or is_short_circuit
                ):
                    mode = None
                elif (
                    tok_nl
                    and not annot_just_started
                    and prev[1] not in type_cont_prev
                    and tv not in type_cont_curr
                ):
                    mode = None

        if mode is not None:
            is_type[k] = True
            if (
                mode == "ALIAS"
                and (bd, pd, bkd) == base_depths
                and (tk, tv) == ("SYM", "=")
            ):
                alias_saw_eq = True
            if mode == "ANNOT":
                annot_just_started = False
            if mode != "GENERIC":
                if (tk, tv) == ("SYM", "<"):
                    type_angle_d += 1
                elif (tk, tv) == ("SYM", ">") and type_angle_d > 0:
                    if not (prev == ("SYM", "=") and tokens[k - 1][7] == t_s):
                        type_angle_d -= 1
            if (tk, tv) == ("SYM", "{"):
                brace_kinds.append(("TYPE", pd, bkd))
            elif tk in ("SYM", "EXPR_RBRACE") and tv == "}":
                if brace_kinds:
                    brace_kinds.pop()
                if mode == "INTERFACE" and bd == base_depths[0]:
                    mode = None
            continue

        # Runtime token (`mode is None`): check for transitions into type context
        if (tk, tv) == ("ID", "class") and prev != ("SYM", "."):
            pending_class_header = True
            continue

        if (tk, tv) == ("ID", "implements") and pending_class_header:
            mode = "IMPLEMENTS"
            base_depths = (bd, pd, bkd)
            type_angle_d = 0
            is_type[k] = True
            continue

        if (tk, tv) == ("SYM", "<"):
            g_close = _find_ts_generic_close(tokens, k)
            if g_close is not None:
                mode = "GENERIC"
                generic_end_idx = g_close
                is_type[k] = True
                continue

        can_start_decl = at_stmt or prev in (("ID", "export"), ("ID", "declare"))
        if (
            can_start_decl
            and (tk, tv) == ("ID", "import")
            and k + 3 < tlen
            and tokens[k + 1][:2] == ("ID", "type")
            and tokens[k + 2][0] == "ID"
            and tokens[k + 3][:2] == ("SYM", "=")
        ):
            mode = "ALIAS"
            base_depths = (bd, pd, bkd)
            alias_saw_eq = False
            type_angle_d = 0
            is_type[k] = True
            continue

        if (
            can_start_decl
            and (tk, tv) == ("ID", "type")
            and k + 2 < tlen
            and tokens[k + 1][0] == "ID"
            and tokens[k + 2][:2] in (("SYM", "="), ("SYM", "<"))
        ):
            mode = "ALIAS"
            base_depths = (bd, pd, bkd)
            alias_saw_eq = False
            type_angle_d = 0
            is_type[k] = True
            continue

        if (
            can_start_decl
            and (tk, tv) == ("ID", "interface")
            and k + 1 < tlen
            and tokens[k + 1][0] == "ID"
        ):
            mode = "INTERFACE"
            base_depths = (bd, pd, bkd)
            type_angle_d = 0
            is_type[k] = True
            continue

        if (tk, tv) == ("SYM", "{"):
            if pending_class_header:
                brace_kinds.append(("CLASS", pd, bkd))
                pending_class_header = False
            else:
                is_obj = (
                    prev[0] == "SYM"
                    and prev[1] in obj_brace_prev_syms
                    and not (
                        k >= 2
                        and tokens[k - 2][:2] == ("SYM", "=")
                        and prev == ("SYM", ">")
                        and tokens[k - 2][7] == tokens[k - 1][6]
                    )
                ) or (prev[0] == "ID" and prev[1] in obj_brace_prev_ids)
                brace_kinds.append(("OBJ" if is_obj else "BLOCK", pd, bkd))
            in_case_label = False
            continue

        if tk in ("SYM", "EXPR_RBRACE") and tv == "}":
            if brace_kinds:
                brace_kinds.pop()
            in_case_label = False
            continue

        if (tk, tv) in (("ID", "case"), ("ID", "default")) and at_stmt:
            in_case_label = True
            continue

        if (tk, tv) == ("SYM", ";"):
            in_case_label = False
            pending_class_header = False
            continue

        if (tk, tv) == ("SYM", "?"):
            if nxt not in (("SYM", "."), ("SYM", "?"), ("SYM", ":")):
                ternary_q_depths.append((bd, pd, bkd))
            continue

        if (tk, tv) == ("SYM", ":"):
            if in_case_label:
                in_case_label = False
                continue
            if ternary_q_depths and ternary_q_depths[-1] == (bd, pd, bkd):
                ternary_q_depths.pop()
                continue
            # Arbitrary statement label `label: <statement>` relative to enclosing statement block / control-flow header
            enclosing_block_ok = (not brace_kinds and (pd, bkd) == (0, 0)) or (
                bool(brace_kinds)
                and brace_kinds[-1][0] == "BLOCK"
                and (pd, bkd) == (brace_kinds[-1][1], brace_kinds[-1][2])
            )
            if (
                k >= 1
                and prev[0] == "ID"
                and at_stmt_flags[k - 1]
                and enclosing_block_ok
            ):
                if k + 1 < tlen:
                    at_stmt_flags[k + 1] = True
                continue
            if (
                brace_kinds
                and brace_kinds[-1][0] == "OBJ"
                and (pd, bkd) == (brace_kinds[-1][1], brace_kinds[-1][2])
            ):
                continue

            mode = "ANNOT"
            base_depths = (bd, pd, bkd)
            annot_just_started = True
            annot_after_rparen = prev in (("SYM", ")"), ("COND_RPAREN", ")")) or (
                prev == ("SYM", "?") and k >= 2 and tokens[k - 2][:2] == ("SYM", ")")
            )
            annot_is_assertion = False
            type_angle_d = 0
            continue

        if (
            tk == "ID"
            and tv in ("as", "satisfies")
            and not tok_nl
            and prev != ("SYM", ".")
        ):
            prev_can_end_expr = (
                (prev[0] == "ID" and prev[1] not in non_expr_end_ids)
                or prev[0]
                in (
                    "NUM",
                    "STR",
                    "TPL",
                    "REGEX",
                    "POST_INCDEC",
                    "EXPR_RBRACE",
                    "JSX_ELEM",
                )
                or prev in (("SYM", ")"), ("SYM", "]"))
            )
            if not prev_can_end_expr or nxt in assertion_non_type_next:
                continue
            mode = "ANNOT"
            base_depths = (bd, pd, bkd)
            annot_just_started = True
            annot_after_rparen = False
            annot_is_assertion = True
            type_angle_d = 0
            is_type[k] = True
            continue

    return is_type


def _is_ts_type_only_specifier(spec_tokens: list[tuple[str, str]]) -> bool:
    """Return True iff an import/export `{ ... }` specifier is TypeScript `type X` / `type X as Y`."""
    if len(spec_tokens) < 2 or spec_tokens[0] != ("ID", "type"):
        return False
    # `{ type as Foo }` (3 tokens) imports a runtime value named `type` aliased to `Foo`;
    # `{ type as as Foo }` (4 tokens) or `{ type Foo }` (2 tokens) or `{ type Foo as Bar }` (4 tokens) are type-only.
    if len(spec_tokens) == 3 and spec_tokens[1] == ("ID", "as"):
        return False
    return True


def _is_tsx_generic_arrow_at(src: str, start_idx: int) -> bool:
    """In .tsx/.jsx, distinguish `<T,>(...) =>` / `<T extends X>(...)` / `<T = X>(...)` from JSX `<Tag ...>`."""
    n = len(src)
    j = start_idx + 1
    angle_d = 1
    brace_d = 0
    saw_generic_marker = False
    saw_constraint_or_default = False
    while j < n and angle_d > 0:
        if src.startswith("//", j):
            nl_a = src.find("\n", j)
            j = n if nl_a == -1 else nl_a + 1
            continue
        if src.startswith("/*", j):
            ec_a = src.find("*/", j + 2)
            j = n if ec_a == -1 else ec_a + 2
            continue
        ch = src[j]
        if ch in ("'", '"', "`"):
            q = ch
            j += 1
            while j < n:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == q:
                    j += 1
                    break
                j += 1
            continue
        if ch == "{":
            brace_d += 1
        elif ch == "}":
            brace_d = max(0, brace_d - 1)
        elif brace_d == 0:
            if ch == ";":
                return False
            if ch == "," and angle_d == 1:
                saw_generic_marker = True
                saw_constraint_or_default = False
            elif ch == "=" and (j + 1 >= n or src[j + 1] != ">"):
                # In JSX `<Tag a="x">` or `<Tag a={x}>`, `=` is followed by quote or `{`; in `<T = Type>`, it is not.
                k_eq = j + 1
                while k_eq < n and src[k_eq].isspace():
                    k_eq += 1
                if k_eq < n and src[k_eq] not in ("'", '"', "{"):
                    saw_generic_marker = True
                    saw_constraint_or_default = True
            elif (
                src.startswith("extends", j)
                and (j > start_idx + 1 and src[j - 1].isspace())
                and (j + 7 < n and src[j + 7].isspace())
            ):
                saw_generic_marker = True
                saw_constraint_or_default = True
            elif ch == "<":
                # Type parameter names cannot take `<...>` type args before `extends` / `=` (`<Comp<A, B>>` is JSX)
                if angle_d == 1 and not saw_constraint_or_default:
                    return False
                angle_d += 1
            elif ch == ">" and src[j - 1] != "=":
                if src[j - 1] == "/":
                    return False
                angle_d -= 1
                if angle_d == 0:
                    break
        j += 1
    if angle_d != 0 or not saw_generic_marker:
        return False
    k_after = j + 1
    while k_after < n and src[k_after].isspace():
        k_after += 1
    return k_after < n and src[k_after] == "("


def extract_ts_lexer_imports(src: str, *, is_jsx: bool = False) -> set[str]:
    """Tokenize JS/TS/JSX/TSX comments, regexes & strings so non-code literals and type-only imports cannot spoof runtime loads."""
    # Token tuple: (kind, val, had_newline_before, brace_depth, paren_depth, bracket_depth, start_pos, end_pos)
    tokens: list[tuple[str, str, bool, int, int, int, int, int]] = []
    escaped_slash_str_indices: set[int] = set()
    i = 0
    n = len(src)
    regex_prefix_keywords = frozenset(
        {
            "return",
            "throw",
            "break",
            "continue",
            "case",
            "in",
            "of",
            "typeof",
            "void",
            "delete",
            "yield",
            "await",
            "else",
            "do",
            "default",
            "export",
            "new",
            "instanceof",
        }
    )
    cond_paren_keywords = frozenset({"if", "while", "for", "with"})
    unambiguous_regex_syms = frozenset("([,;:={}!&|?~+-*%^")
    operator_regex_syms = frozenset("<>")
    obj_open_prev_syms = frozenset({"=", "(", "[", ",", ":", "?"})
    obj_open_prev_ids = frozenset({"return", "yield", "await", "throw", "case"})
    jsx_open_prev_syms = frozenset(
        {
            "=",
            "(",
            "[",
            ",",
            ":",
            "?",
            "!",
            "&",
            "|",
            ";",
            "{",
            "}",
            "~",
            "+",
            "-",
            "*",
            "%",
            "^",
        }
    )
    js_num_re = re.compile(
        r"(?:0[xX][0-9a-fA-F_]+|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*(?:\.[\d_]*)?(?:[eE][+-]?[\d_]+)?|\.\d[\d_]*(?:[eE][+-]?[\d_]+)?)n?"
    )
    paren_is_cond_stack: list[bool] = []
    brace_is_expr_stack: list[bool] = []
    jsx_stack: list[
        tuple[str, int]
    ] = []  # ("TAG", 0) | ("CHILDREN", 0) | ("EXPR", open_bd)
    brace_depth = 0
    paren_depth = 0
    bracket_depth = 0
    had_nl = True

    def emit(tk: str, tv: str, s_pos: int, e_pos: int) -> int:
        nonlocal had_nl
        idx_out = len(tokens)
        tokens.append(
            (tk, tv, had_nl, brace_depth, paren_depth, bracket_depth, s_pos, e_pos)
        )
        had_nl = False
        return idx_out

    while i < n:
        # Handle JSX children literal text mode (`<Tag>...text...{expr}...</Tag>`)
        if jsx_stack and jsx_stack[-1][0] == "CHILDREN":
            ch = src[i]
            if ch == "{":
                emit("SYM", "{", i, i + 1)
                brace_depth += 1
                jsx_stack.append(("EXPR", brace_depth))
                i += 1
                continue
            if src.startswith("</", i):
                j_end = i + 2
                while j_end < n and src[j_end] != ">":
                    if src[j_end] in ("\n", "\r"):
                        had_nl = True
                    j_end += 1
                jsx_stack.pop()
                end_tag_pos = n if j_end >= n else j_end + 1
                if not jsx_stack or jsx_stack[-1][0] == "EXPR":
                    emit("JSX_ELEM", "", i, end_tag_pos)
                i = end_tag_pos
                continue
            if ch == "<":
                if src.startswith("<>", i):
                    jsx_stack.append(("CHILDREN", 0))
                    i += 2
                    continue
                if i + 1 < n and (src[i + 1].isalpha() or src[i + 1] in ("_", "$")):
                    jsx_stack.append(("TAG", 0))
                    i += 1
                    continue
            # Consume literal JSX child text without tokenizing identifiers/strings as JS code
            if ch in ("\n", "\r"):
                had_nl = True
            i += 1
            continue

        # Handle JSX opening tag mode (`<Tag<TypeArgs> attr="str" expr={...}>` or `<Tag ... />`)
        if jsx_stack and jsx_stack[-1][0] == "TAG":
            ch = src[i]
            tag_angle_d = jsx_stack[-1][1]
            if ch in ("\n", "\r"):
                had_nl = True
                i += 1
                continue
            if src.startswith("//", i):
                nl = src.find("\n", i)
                had_nl = True
                i = n if nl == -1 else nl + 1
                continue
            if src.startswith("/*", i):
                ec = src.find("*/", i + 2)
                cbody = src[i + 2 :] if ec == -1 else src[i + 2 : ec]
                if "\n" in cbody or "\r" in cbody:
                    had_nl = True
                i = n if ec == -1 else ec + 2
                continue
            if ch in ("'", '"', "`"):
                q = ch
                i += 1
                while i < n:
                    if src[i] == "\\":
                        i += 2
                        continue
                    if src[i] == q:
                        i += 1
                        break
                    if src[i] in ("\n", "\r"):
                        had_nl = True
                    i += 1
                continue
            if tag_angle_d > 0:
                if ch == "{":
                    # Type literal inside component type argument `<Comp<{ a: () => void }> />`
                    tb_d = 1
                    i += 1
                    while i < n and tb_d > 0:
                        if src.startswith("//", i):
                            nl2 = src.find("\n", i)
                            had_nl = True
                            i = n if nl2 == -1 else nl2 + 1
                            continue
                        if src.startswith("/*", i):
                            ec2 = src.find("*/", i + 2)
                            cb2 = src[i + 2 :] if ec2 == -1 else src[i + 2 : ec2]
                            if "\n" in cb2 or "\r" in cb2:
                                had_nl = True
                            i = n if ec2 == -1 else ec2 + 2
                            continue
                        if src[i] in ("'", '"', "`"):
                            q2 = src[i]
                            i += 1
                            while i < n:
                                if src[i] == "\\":
                                    i += 2
                                    continue
                                if src[i] == q2:
                                    i += 1
                                    break
                                if src[i] in ("\n", "\r"):
                                    had_nl = True
                                i += 1
                            continue
                        if src[i] in ("\n", "\r"):
                            had_nl = True
                        elif src[i] == "{":
                            tb_d += 1
                        elif src[i] == "}":
                            tb_d -= 1
                        i += 1
                    continue
                if ch == "<":
                    jsx_stack[-1] = ("TAG", tag_angle_d + 1)
                    i += 1
                    continue
                if ch == ">" and src[i - 1] != "=":
                    jsx_stack[-1] = ("TAG", tag_angle_d - 1)
                    i += 1
                    continue
                i += 1
                continue
            if ch == "<":
                jsx_stack[-1] = ("TAG", 1)
                i += 1
                continue
            if ch == "{":
                emit("SYM", "{", i, i + 1)
                brace_depth += 1
                jsx_stack.append(("EXPR", brace_depth))
                i += 1
                continue
            if src.startswith("/>", i):
                jsx_stack.pop()
                if not jsx_stack or jsx_stack[-1][0] == "EXPR":
                    emit("JSX_ELEM", "", i, i + 2)
                i += 2
                continue
            if ch == ">":
                jsx_stack[-1] = ("CHILDREN", 0)
                i += 1
                continue
            i += 1
            continue

        ch = src[i]
        if ch in ("\n", "\r"):
            had_nl = True
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        if src.startswith("//", i):
            nl = src.find("\n", i)
            had_nl = True
            i = n if nl == -1 else nl + 1
            continue
        if src.startswith("/*", i):
            end_c = src.find("*/", i + 2)
            comment_body = src[i + 2 :] if end_c == -1 else src[i + 2 : end_c]
            if "\n" in comment_body or "\r" in comment_body:
                had_nl = True
            i = n if end_c == -1 else end_c + 2
            continue
        if is_jsx and ch == "<":
            prev_j = tokens[-1][:2] if tokens else None
            can_start_jsx = (
                prev_j is None
                or prev_j[0] == "COND_RPAREN"
                or (prev_j[0] == "SYM" and prev_j[1] in jsx_open_prev_syms)
                or (
                    prev_j == ("SYM", ">")
                    and len(tokens) >= 2
                    and tokens[-2][:2] == ("SYM", "=")
                )
                or (prev_j[0] == "ID" and prev_j[1] in regex_prefix_keywords)
            )
            if can_start_jsx:
                if src.startswith("<>", i):
                    jsx_stack.append(("CHILDREN", 0))
                    i += 2
                    continue
                if (
                    i + 1 < n
                    and (src[i + 1].isalpha() or src[i + 1] in ("_", "$"))
                    and not _is_tsx_generic_arrow_at(src, i)
                ):
                    jsx_stack.append(("TAG", 0))
                    i += 1
                    continue
        if ch == "/" and not src.startswith("/=", i):
            prev = tokens[-1] if tokens else None
            prev2_pair = tokens[-2][:2] if len(tokens) >= 2 else ("", "")
            unambiguous_regex_start = (
                prev is None
                or prev[0] == "COND_RPAREN"
                or (prev[0] == "SYM" and prev[1] in unambiguous_regex_syms)
                or (
                    prev[0] == "ID"
                    and prev[1] in regex_prefix_keywords
                    and prev2_pair != ("SYM", ".")
                )
            )
            operator_regex_start = (
                prev is not None
                and prev[0] == "SYM"
                and prev[1] in operator_regex_syms
                and not (
                    prev[1] == "<"
                    and i + 1 < n
                    and (src[i + 1].isalpha() or src[i + 1] == ">")
                )
            )
            closed_rx, end_rx, rx_body, rx_flags = _scan_same_line_js_regex(src, i)
            valid_flags = all(fc in "dgimsuvy" for fc in rx_flags) and len(
                set(rx_flags)
            ) == len(rx_flags)
            if unambiguous_regex_start:
                if closed_rx and valid_flags:
                    emit("REGEX", "", i, end_rx)
                    i = end_rx
                else:
                    # Grammar requires InputElementRegExp here; an unterminated or invalid-flag regex
                    # is a syntax error and must not fall back to division + code tokens on this line.
                    eol = i + 1
                    while eol < n and src[eol] not in ("\n", "\r"):
                        eol += 1
                    emit("REGEX", "", i, eol)
                    i = eol
                continue
            if operator_regex_start and closed_rx and valid_flags:
                emit("REGEX", "", i, end_rx)
                i = end_rx
                continue
            if closed_rx and had_nl and valid_flags:
                # Closed /pattern/flags on a new line: when followed by statement/member punctuation or EOL/EOF,
                # binary division is grammatically impossible (`expr / divisor / ;` or `expr / divisor / .test()`).
                k = end_rx
                while k < n and src[k] in (" ", "\t"):
                    k += 1
                nxt_ch = ""
                if k < n and not src.startswith("//", k):
                    if src.startswith("/*", k):
                        ec = src.find("*/", k + 2)
                        k2 = n if ec == -1 else ec + 2
                        while k2 < n and src[k2] in (" ", "\t"):
                            k2 += 1
                        nxt_ch = "" if k2 >= n or src.startswith("//", k2) else src[k2]
                    else:
                        nxt_ch = src[k]
                bare_ident_div = bool(
                    rx_flags and re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", rx_body)
                )
                if (
                    nxt_ch in ("", "\n", "\r", ";", ".", ",", ")", "]", "}", ":", "?")
                    and not bare_ident_div
                ):
                    emit("REGEX", "", i, end_rx)
                    i = end_rx
                    continue
        if ch in ("'", '"'):
            s_start = i
            quote = ch
            i += 1
            buf: list[str] = []
            saw_escaped_slash = False
            while i < n:
                if src[i] == "\\":
                    if i + 1 < n:
                        if src[i + 1] in ("\n", "\r"):
                            had_nl = True
                        if src[i + 1] == "/":
                            saw_escaped_slash = True
                        buf.append(src[i + 1])
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                buf.append(src[i])
                i += 1
            s_tok_idx = emit("STR", "".join(buf), s_start, i)
            if saw_escaped_slash:
                escaped_slash_str_indices.add(s_tok_idx)
            continue
        if ch == "`":
            # Template literals cannot appear as static ESM import specifiers; consume safely.
            t_start = i
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == "`":
                    i += 1
                    break
                i += 1
            emit("TPL", "", t_start, i)
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            m_num = js_num_re.match(src[i:])
            if m_num:
                n_len = len(m_num.group(0))
                emit("NUM", m_num.group(0), i, i + n_len)
                i += n_len
                continue
        m_id = re.match(r"[A-Za-z_$][A-Za-z0-9_$]*", src[i:])
        if m_id:
            id_len = len(m_id.group(0))
            emit("ID", m_id.group(0), i, i + id_len)
            i += id_len
            continue
        if src.startswith(("++", "--"), i):
            op2 = src[i : i + 2]
            prev_k = tokens[-1][0] if tokens else ""
            prev_pair = tokens[-1][:2] if tokens else ("", "")
            is_postfix = not had_nl and (
                prev_k in ("ID", "NUM") or prev_pair in (("SYM", ")"), ("SYM", "]"))
            )
            emit("POST_INCDEC" if is_postfix else "SYM", op2, i, i + 2)
            i += 2
            continue
        if ch == "(":
            prev_pair = tokens[-1][:2] if tokens else ("", "")
            prev2_pair = tokens[-2][:2] if len(tokens) >= 2 else ("", "")
            is_cond = (
                prev_pair[0] == "ID"
                and prev_pair[1] in cond_paren_keywords
                and prev2_pair != ("SYM", ".")
            ) or (prev_pair == ("ID", "await") and prev2_pair == ("ID", "for"))
            paren_is_cond_stack.append(is_cond)
            emit("SYM", "(", i, i + 1)
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            is_cond_close = paren_is_cond_stack.pop() if paren_is_cond_stack else False
            emit("COND_RPAREN" if is_cond_close else "SYM", ")", i, i + 1)
            i += 1
            continue
        if ch == "{":
            prev_pair = tokens[-1][:2] if tokens else ("", "")
            prev2_pair = tokens[-2][:2] if len(tokens) >= 2 else ("", "")
            is_obj_expr = (
                prev_pair[0] == "SYM"
                and prev_pair[1] in obj_open_prev_syms
                and not (
                    prev2_pair == ("SYM", "=")
                    and prev_pair == ("SYM", ">")
                    and len(tokens) >= 2
                    and tokens[-2][7] == tokens[-1][6]
                )
            ) or (prev_pair[0] == "ID" and prev_pair[1] in obj_open_prev_ids)
            brace_is_expr_stack.append(is_obj_expr)
            emit("SYM", "{", i, i + 1)
            brace_depth += 1
            i += 1
            continue
        if ch == "}":
            if jsx_stack and jsx_stack[-1] == ("EXPR", brace_depth):
                jsx_stack.pop()
                if brace_is_expr_stack:
                    brace_is_expr_stack.pop()
                brace_depth = max(0, brace_depth - 1)
                emit("SYM", "}", i, i + 1)
                i += 1
                continue
            brace_depth = max(0, brace_depth - 1)
            is_expr_close = brace_is_expr_stack.pop() if brace_is_expr_stack else False
            emit("EXPR_RBRACE" if is_expr_close else "SYM", "}", i, i + 1)
            i += 1
            continue
        if ch == "[":
            emit("SYM", "[", i, i + 1)
            bracket_depth += 1
            i += 1
            continue
        if ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            emit("SYM", "]", i, i + 1)
            i += 1
            continue
        emit("SYM", ch, i, i + 1)
        i += 1

    imports: set[str] = set()
    tlen = len(tokens)
    is_type_pos = _compute_ts_type_only_positions(tokens)
    non_rhs_after_slash = frozenset({";", ",", ")", "]", "}", ":", "?", "."})

    def _is_standalone_expr_before_newline_slash(slash_idx: int) -> bool:
        if slash_idx <= 0:
            return True
        prev_tok = tokens[slash_idx - 1]
        if prev_tok[4] > 0 or prev_tok[5] > 0:
            return False
        s_bd, s_pd, s_bkd = prev_tok[3], prev_tok[4], prev_tok[5]
        m = slash_idx - 1
        expr_ctx_ids = frozenset(
            {
                "const",
                "let",
                "var",
                "return",
                "export",
                "default",
                "throw",
                "yield",
                "await",
                "case",
            }
        )
        while m >= 0:
            mtk, mtv, m_nl, mbd, mpd, mbkd, _, _ = tokens[m]
            if (mbd, mpd, mbkd) == (s_bd, s_pd, s_bkd):
                if (mtk, mtv) in (
                    ("SYM", "="),
                    ("SYM", ":"),
                    ("SYM", "?"),
                    ("SYM", ","),
                ) or (mtk == "ID" and mtv in expr_ctx_ids):
                    return False
                if m > 0:
                    prev_m = tokens[m - 1][:2]
                    if prev_m in (
                        ("SYM", ";"),
                        ("SYM", "{"),
                        ("SYM", "}"),
                        ("EXPR_RBRACE", "}"),
                        ("REGEX", ""),
                        ("COND_RPAREN", ")"),
                    ) or (
                        m_nl
                        and (
                            prev_m[0]
                            in ("ID", "NUM", "STR", "TPL", "POST_INCDEC", "JSX_ELEM")
                            or prev_m in (("SYM", ")"), ("SYM", "]"))
                        )
                    ):
                        break
            elif mbd < s_bd:
                break
            m -= 1
        return True

    def _is_malformed_slash_wrapped_call(call_idx: int, close_paren_idx: int) -> bool:
        if call_idx == 0 or tokens[call_idx - 1][:2] != ("SYM", "/"):
            return False
        slash_tok = tokens[call_idx - 1]
        call_tok = tokens[call_idx]
        # ASI-position unterminated `/import("@scope\/pkg")` on a new line after a standalone statement
        if (
            slash_tok[2]
            and slash_tok[7] == call_tok[6]
            and (call_idx + 2) in escaped_slash_str_indices
            and _is_standalone_expr_before_newline_slash(call_idx - 1)
        ):
            return True
        if close_paren_idx + 1 < tlen and tokens[close_paren_idx + 1][:2] == (
            "SYM",
            "/",
        ):
            if close_paren_idx + 2 >= tlen:
                return True
            after_sl = tokens[close_paren_idx + 2][:2]
            if (
                after_sl[0] in ("SYM", "EXPR_RBRACE")
                and after_sl[1] in non_rhs_after_slash
            ):
                return True
        return False

    idx = 0
    while idx < tlen:
        tk, tv, tok_nl, tok_bd, tok_pd, tok_bkd, _, _ = tokens[idx]
        prev_pair = tokens[idx - 1][:2] if idx > 0 else ("", "")

        # Dynamic `import("pkg")`, `import("pkg", options)`, and `import("pkg",)`
        if (
            tk == "ID"
            and tv == "import"
            and prev_pair != ("SYM", ".")
            and idx + 3 < tlen
            and tokens[idx + 1][:2] == ("SYM", "(")
            and tokens[idx + 2][0] == "STR"
            and tokens[idx + 3][:2] in (("SYM", ")"), ("SYM", ","))
        ):
            close_idx = idx + 3
            while close_idx < tlen:
                if (
                    tokens[close_idx][:2] == ("SYM", ")")
                    and tokens[close_idx][4] == tok_pd
                ):
                    break
                close_idx += 1
            if close_idx < tlen:
                head_idx = idx - 1 if prev_pair == ("ID", "typeof") else idx
                if not is_type_pos[head_idx] and not _is_malformed_slash_wrapped_call(
                    idx, close_idx
                ):
                    imports.add(tokens[idx + 2][1])
                # Advance past `import ( "pkg"` so any executable expressions inside the options argument are traversed too
                idx += 3
                continue

        # CommonJS `require("pkg")` and `require("pkg",)`
        if (
            tk == "ID"
            and tv == "require"
            and prev_pair != ("SYM", ".")
            and idx + 3 < tlen
            and tokens[idx + 1][:2] == ("SYM", "(")
            and tokens[idx + 2][0] == "STR"
            and (
                tokens[idx + 3][:2] == ("SYM", ")")
                or (
                    tokens[idx + 3][:2] == ("SYM", ",")
                    and idx + 4 < tlen
                    and tokens[idx + 4][:2] == ("SYM", ")")
                )
            )
        ):
            req_close_idx = idx + 4 if tokens[idx + 3][:2] == ("SYM", ",") else idx + 3
            req_head_idx = idx - 1 if prev_pair == ("ID", "typeof") else idx
            if not is_type_pos[req_head_idx] and not _is_malformed_slash_wrapped_call(
                idx, req_close_idx
            ):
                imports.add(tokens[idx + 2][1])
            idx = req_close_idx + 1
            continue

        # Static `import "pkg"`, `import ... from "pkg"`, `export ... from "pkg"` (top-level ModuleItem start only)
        if tk == "ID" and tv in ("import", "export"):
            at_top_level = tok_bd == 0 and tok_pd == 0 and tok_bkd == 0
            at_stmt_start = (
                idx == 0
                or prev_pair
                in (("SYM", ";"), ("SYM", "}"), ("EXPR_RBRACE", "}"), ("REGEX", ""))
                or (
                    tok_nl
                    and (
                        prev_pair[0]
                        in (
                            "ID",
                            "NUM",
                            "STR",
                            "TPL",
                            "COND_RPAREN",
                            "POST_INCDEC",
                            "JSX_ELEM",
                        )
                        or prev_pair in (("SYM", ")"), ("SYM", "]"))
                    )
                )
            )
            if at_top_level and at_stmt_start:
                if tv == "import" and idx + 1 < tlen and tokens[idx + 1][0] == "STR":
                    imports.add(tokens[idx + 1][1])
                    idx += 2
                    continue
                # TypeScript `export type ...` and `import type ...` (excluding default-value `import type from "pkg"` and `import type, { x } from "pkg"`)
                if (
                    tv == "export"
                    and idx + 1 < tlen
                    and tokens[idx + 1][:2] == ("ID", "type")
                ):
                    idx += 2
                    continue
                if (
                    tv == "import"
                    and idx + 2 < tlen
                    and tokens[idx + 1][:2] == ("ID", "type")
                    and tokens[idx + 2][:2] not in (("ID", "from"), ("SYM", ","))
                ):
                    idx += 2
                    continue

                j = idx + 1
                brace_d = 0
                has_outer_value = False
                brace_specs: list[list[tuple[str, str]]] = []
                cur_spec: list[tuple[str, str]] = []
                saw_braces = False
                while j < tlen:
                    jk, jv = tokens[j][:2]
                    if (jk, jv) == ("SYM", "{"):
                        if brace_d == 0:
                            saw_braces = True
                            cur_spec = []
                        else:
                            cur_spec.append((jk, jv))
                        brace_d += 1
                    elif (jk, jv) == ("SYM", "}"):
                        brace_d = max(0, brace_d - 1)
                        if brace_d == 0:
                            if cur_spec:
                                brace_specs.append(cur_spec)
                                cur_spec = []
                        else:
                            cur_spec.append((jk, jv))
                    elif brace_d == 1:
                        if (jk, jv) == ("SYM", ","):
                            if cur_spec:
                                brace_specs.append(cur_spec)
                                cur_spec = []
                        else:
                            cur_spec.append((jk, jv))
                    elif brace_d == 0 and (jk, jv) == ("SYM", ";"):
                        break
                    elif (
                        brace_d == 0
                        and jk == "ID"
                        and jv == "from"
                        and j + 1 < tlen
                        and tokens[j + 1][0] == "STR"
                    ):
                        all_type_only = (
                            saw_braces
                            and not has_outer_value
                            and len(brace_specs) >= 1
                            and all(
                                _is_ts_type_only_specifier(sp) for sp in brace_specs
                            )
                        )
                        if not all_type_only:
                            imports.add(tokens[j + 1][1])
                        idx = j + 1
                        break
                    elif (
                        brace_d == 0
                        and jk == "ID"
                        and jv
                        in (
                            "const",
                            "let",
                            "var",
                            "function",
                            "class",
                            "return",
                        )
                    ):
                        break
                    elif brace_d == 0 and (jk, jv) != ("SYM", ","):
                        has_outer_value = True
                    j += 1
        idx += 1
    return imports


def _extract_override_target_pkg(raw_key: str) -> str:
    """Extract target npm package name (@scope/pkg or pkg) from Yarn/pnpm/npm selector keys."""
    tail = raw_key.rsplit(">", 1)[-1].strip()
    segs = [
        s.strip()
        for s in tail.split("/")
        if s.strip() and s.strip() not in ("*", "**", ".")
    ]
    if not segs:
        return ""
    if len(segs) >= 2 and segs[-2].startswith("@"):
        scope_part = segs[-2].split("@", 2)
        scope = "@" + scope_part[1] if len(scope_part) >= 2 else segs[-2]
        pkg_part = segs[-1].split("@", 1)[0]
        return f"{scope}/{pkg_part}" if pkg_part else ""
    return segs[-1].split("@", 1)[0]


def _collect_npm_overrides(obj: Any, out: set[str]) -> None:
    if not isinstance(obj, dict):
        return
    for ok, oval in obj.items():
        ks = str(ok).strip()
        if ks in (".", ""):
            if isinstance(oval, dict):
                _collect_npm_overrides(oval, out)
            continue
        if isinstance(oval, dict):
            if "." in oval:
                pkg_self = _extract_override_target_pkg(ks)
                if pkg_self:
                    out.add(pkg_self)
            _collect_npm_overrides(oval, out)
            continue
        pkg_target = _extract_override_target_pkg(ks)
        if pkg_target:
            out.add(pkg_target)


def _is_public_npm_registry(url_str: str) -> bool:
    norm = url_str.strip().strip("'\"").rstrip("/").lower()
    return norm in ("https://registry.npmjs.org", "https://registry.yarnpkg.com")


def _is_public_npm_tarball_url(url_str: str, pkg_name: str) -> bool:
    s = url_str.strip()
    return s.startswith(
        (
            f"https://registry.npmjs.org/{pkg_name}/-/",
            f"https://registry.yarnpkg.com/{pkg_name}/-/",
        )
    )


def _scan_npmrc_text(raw_npmrc: str, overridden_packages: set[str]) -> None:
    clean_npmrc = raw_npmrc.lstrip("\ufeff")
    for raw_ln in clean_npmrc.splitlines():
        ln = raw_ln.lstrip("\ufeff").strip()
        if not ln or ln.startswith(("#", ";")):
            continue
        if "=" not in ln:
            continue
        lhs, rhs = ln.split("=", 1)
        raw_k = lhs.lstrip("\ufeff").strip()
        if len(raw_k) >= 2 and raw_k[0] == raw_k[-1] and raw_k[0] in ("'", '"'):
            raw_k = raw_k[1:-1].strip()
        key = raw_k.lower()
        val = rhs.strip()
        clean_val = val.strip("'\"").strip().lower()
        if key == "registry" or key.endswith(":registry"):
            if not _is_public_npm_registry(val):
                overridden_packages.add("*")
        elif key == "replace-registry-host" and clean_val not in (
            "",
            "npmjs",
            "never",
        ):
            overridden_packages.add("*")


def _scan_yarnrc_file(
    cfg_p: Path,
    cfg_rel: str,
    yaml_cmd: list[str] | None,
    overridden_packages: set[str],
    symlink_errors: list[str],
) -> None:
    raw_yr = _read_text_bom_aware(cfg_p, cfg_rel, symlink_errors)
    if raw_yr is None:
        overridden_packages.add("*")
        return
    if cfg_p.name == ".yarnrc.yml":
        # .yarnrc.yml is YAML: parse strictly through the external qualified YAML loader
        # (never fall back to a hand-rolled YAML parser).
        if yaml_cmd is None:
            overridden_packages.add("*")
            return
        try:
            tmp_stripped = raw_yr
            if cfg_p.read_bytes().startswith(b"\xef\xbb\xbf"):
                # Strip UTF-8 BOM via stdin/temp-free JSON or external loader on file
                ydoc = load_structured_file(cfg_p, yaml_cmd)
            else:
                ydoc = load_structured_file(cfg_p, yaml_cmd)
            _ = tmp_stripped

            def _walk_yarn_obj(node: Any) -> None:
                if isinstance(node, dict):
                    for k, v in node.items():
                        kl = str(k).lstrip("\ufeff").strip().lower()
                        if (
                            kl == "npmregistryserver"
                            or kl == "registry"
                            or kl.endswith(":registry")
                        ):
                            if not isinstance(v, str) or not _is_public_npm_registry(v):
                                overridden_packages.add("*")
                        else:
                            _walk_yarn_obj(v)
                elif isinstance(node, list):
                    for elem in node:
                        _walk_yarn_obj(elem)

            if ydoc is not None and not isinstance(ydoc, dict):
                overridden_packages.add("*")
            else:
                _walk_yarn_obj(ydoc)
        except Exception:
            overridden_packages.add("*")
        return

    # Classic Yarn v1 `.yarnrc` (key-value / INI format, not YAML)
    for yr_ln in raw_yr.splitlines():
        clean_yr_ln = _strip_shell_line_comment(yr_ln.lstrip("\ufeff")).strip()
        if not clean_yr_ln or clean_yr_ln.startswith(";"):
            continue
        m_classic = re.match(
            r'(?i)^["\']?((?:@[A-Za-z0-9_.-]+:)?registry)["\']?(?:\s*=\s*|\s+)("[^"]+"|\'[^\']+\'|\S+)',
            clean_yr_ln,
        )
        if m_classic and not _is_public_npm_registry(m_classic.group(2)):
            overridden_packages.add("*")


def _ts_dir_has_ancestor_lock(consumer_rel_dir: str, lock_dirs: set[str]) -> bool:
    """Return True if consumer_rel_dir or any ancestor directory up to repo root has an npm lockfile."""
    cur = consumer_rel_dir.strip("/")
    while cur:
        if cur in lock_dirs:
            return True
        cur = cur.rsplit("/", 1)[0] if "/" in cur else ""
    return "" in lock_dirs


def resolve_npm_locked_entry(
    lock_packages: dict[str, str], consumer_rel_dir: str, pkg_name: str
) -> tuple[str | None, str | None]:
    """Resolve (version, lock_key) for pkg_name following Node ancestor node_modules lookup."""
    ancestors: list[str] = []
    cur = consumer_rel_dir.strip("/")
    while cur:
        ancestors.append(cur)
        cur = cur.rsplit("/", 1)[0] if "/" in cur else ""
    ancestors.append("")
    for anc in ancestors:
        key = f"{anc}/node_modules/{pkg_name}" if anc else f"node_modules/{pkg_name}"
        if key in lock_packages:
            return lock_packages[key], key
    return None, None


def parse_ts_tree(
    repo_dir: Path,
    symlink_errors: list[str],
    yaml_cmd: list[str] | None = None,
) -> dict[str, Any]:
    root_pkg = repo_dir / "package.json"
    lock_err: str | None = None
    if os.path.lexists(root_pkg) and not is_in_repo_regular_file(repo_dir, root_pkg):
        symlink_errors.append(
            "package.json must be an in-repository regular file (symlink refused)"
        )

    pre_ts_cfg_errs = len(symlink_errors)
    ts_cfg_and_locks = _find_repo_named_files(
        repo_dir,
        {
            "package.json",
            "package-lock.json",
            "npm-shrinkwrap.json",
            ".npmrc",
            ".yarnrc.yml",
            ".yarnrc",
            "bunfig.toml",
            "pnpm-lock.yaml",
            "yarn.lock",
            "bun.lock",
        },
        symlink_errors,
    )
    if lock_err is None and len(symlink_errors) > pre_ts_cfg_errs:
        lock_err = symlink_errors[pre_ts_cfg_errs]

    pkg_files = [p for p, _ in ts_cfg_and_locks if p.name == "package.json"]
    if not pkg_files:
        return {
            "present": False,
            "packages": [],
            "runtime_deps": {},
            "dev_deps": {},
            "deps": {},
            "overridden_packages": set(),
            "lock_present": False,
            "lock_dirs": set(),
            "lock_packages": {},
            "lock_non_registry_keys": set(),
            "lock_error": lock_err,
            "runtime_imports": set(),
            "test_imports": set(),
        }

    packages_meta: list[dict[str, Any]] = []
    runtime_deps: dict[str, str] = {}
    dev_deps: dict[str, str] = {}
    overridden_packages: set[str] = set()
    has_ts_lib = False
    for pf in pkg_files:
        pf_rel = pf.relative_to(repo_dir)
        is_test_pf = any(
            part in ("test", "tests", "__tests__", "fixtures")
            for part in pf_rel.parts[:-1]
        )
        try:
            pdata = json.loads(pf.read_text(encoding="utf-8"))
            if not isinstance(pdata, dict):
                raise ValueError("package.json root must be a JSON object")
        except Exception as exc:
            err_pf = f"{pf_rel.as_posix()} failed to parse: {exc}"
            symlink_errors.append(err_pf)
            lock_err = lock_err or err_pf
            continue
        if not is_test_pf and any(
            k in pdata for k in ("main", "module", "exports", "types")
        ):
            has_ts_lib = True
        for ov_tbl in (
            pdata.get("overrides"),
            pdata.get("resolutions"),
            pdata.get("pnpm", {}).get("overrides")
            if isinstance(pdata.get("pnpm"), dict)
            else None,
        ):
            _collect_npm_overrides(ov_tbl, overridden_packages)
        p_rt: dict[str, str] = {}
        p_dev: dict[str, str] = {}
        for sec in ("dependencies", "peerDependencies", "optionalDependencies"):
            sec_obj = pdata.get(sec)
            if isinstance(sec_obj, dict):
                for k, v in sec_obj.items():
                    if is_test_pf:
                        dev_deps[k] = str(v)
                        p_dev[k] = str(v)
                    else:
                        runtime_deps[k] = str(v)
                        p_rt[k] = str(v)
        dev_obj = pdata.get("devDependencies")
        if isinstance(dev_obj, dict):
            for k, v in dev_obj.items():
                dev_deps[k] = str(v)
                p_dev[k] = str(v)
        rel_dir = pf.parent.relative_to(repo_dir).as_posix()
        if rel_dir == ".":
            rel_dir = ""
        packages_meta.append(
            {"rel_dir": rel_dir, "runtime_deps": p_rt, "dev_deps": p_dev}
        )

    lock_packages: dict[str, str] = {}
    lock_non_registry_keys: set[str] = set()
    lock_dirs: set[str] = set()
    lock_present = False
    for cfg_p, cfg_rel in ts_cfg_and_locks:
        fname = cfg_p.name
        if fname == "package.json":
            continue
        if fname == ".npmrc":
            npmrc_txt = _read_text_bom_aware(cfg_p, cfg_rel, symlink_errors)
            if npmrc_txt is None:
                overridden_packages.add("*")
                lock_err = lock_err or symlink_errors[-1]
            else:
                _scan_npmrc_text(npmrc_txt, overridden_packages)
        elif fname in (".yarnrc.yml", ".yarnrc"):
            pre_yr_errs = len(symlink_errors)
            _scan_yarnrc_file(
                cfg_p, cfg_rel, yaml_cmd, overridden_packages, symlink_errors
            )
            if lock_err is None and len(symlink_errors) > pre_yr_errs:
                lock_err = symlink_errors[pre_yr_errs]
        elif fname == "bunfig.toml":
            try:
                bdoc = tomllib.loads(cfg_p.read_text(encoding="utf-8"))
                inst = bdoc.get("install") if isinstance(bdoc, dict) else None
                if isinstance(inst, dict):
                    breg = inst.get("registry")
                    if isinstance(breg, str) and not _is_public_npm_registry(breg):
                        overridden_packages.add("*")
                    elif isinstance(breg, dict) and (
                        not isinstance(breg.get("url"), str)
                        or not _is_public_npm_registry(breg["url"])
                    ):
                        overridden_packages.add("*")
                    bscopes = inst.get("scopes")
                    if isinstance(bscopes, dict):
                        for sc_v in bscopes.values():
                            if isinstance(sc_v, str) and not _is_public_npm_registry(
                                sc_v
                            ):
                                overridden_packages.add("*")
                            elif isinstance(sc_v, dict) and (
                                not isinstance(sc_v.get("url"), str)
                                or not _is_public_npm_registry(sc_v["url"])
                            ):
                                overridden_packages.add("*")
            except Exception as exc:
                err_bf = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(err_bf)
                lock_err = lock_err or err_bf
        elif fname in ("pnpm-lock.yaml", "yarn.lock", "bun.lock"):
            raw_alt_lock = _read_text_bom_aware(cfg_p, cfg_rel, symlink_errors)
            if raw_alt_lock is None:
                overridden_packages.add("*")
                lock_err = lock_err or symlink_errors[-1]
                continue
            if re.search(
                r"(?i)(?:file:|link:|portal:|patch:|git\+|github:|ssh://|http://)",
                raw_alt_lock,
            ):
                overridden_packages.add("*")
            for m_https in re.finditer(r"https://([A-Za-z0-9._:-]+)", raw_alt_lock):
                if m_https.group(1).lower() not in (
                    "registry.npmjs.org",
                    "registry.yarnpkg.com",
                ):
                    overridden_packages.add("*")
        elif fname in ("package-lock.json", "npm-shrinkwrap.json"):
            if lock_err is not None:
                continue
            is_aux_ts_lock = any(
                part in ("test", "tests", "__tests__", "fixtures")
                for part in Path(cfg_rel).parts[:-1]
            )
            if not is_aux_ts_lock:
                lock_present = True
            rel_lock_dir = cfg_p.parent.relative_to(repo_dir).as_posix()
            if rel_lock_dir == ".":
                rel_lock_dir = ""
            lock_dirs.add(rel_lock_dir)
            try:
                ldata = json.loads(cfg_p.read_text(encoding="utf-8"))
                if not isinstance(ldata, dict):
                    raise ValueError(f"{cfg_rel} root must be an object")
                pkgs_obj = ldata.get("packages")
                if isinstance(pkgs_obj, dict):
                    for pkey, pobj in pkgs_obj.items():
                        if not isinstance(pobj, dict):
                            continue
                        norm_local = pkey.strip("/")
                        if not norm_local:
                            continue
                        norm_k = (
                            f"{rel_lock_dir}/{norm_local}"
                            if rel_lock_dir
                            else norm_local
                        )
                        if isinstance(pobj.get("version"), str):
                            lock_packages[norm_k] = pobj["version"]
                        elif pobj.get("link") is True:
                            lock_packages[norm_k] = "link"
                        target_pkg = (
                            norm_local.rsplit("node_modules/", 1)[-1]
                            if "node_modules/" in norm_local
                            else ""
                        )
                        res_u = pobj.get("resolved")
                        if (
                            pobj.get("link") is True
                            or not target_pkg
                            or not isinstance(res_u, str)
                            or not _is_public_npm_tarball_url(res_u, target_pkg)
                        ):
                            lock_non_registry_keys.add(norm_k)
                elif isinstance(ldata.get("dependencies"), dict):
                    # npm lockfileVersion 1: bind only top-level direct dependencies
                    for dname, dobj in ldata["dependencies"].items():
                        if isinstance(dobj, dict) and isinstance(
                            dobj.get("version"), str
                        ):
                            norm_k = (
                                f"{rel_lock_dir}/node_modules/{dname}"
                                if rel_lock_dir
                                else f"node_modules/{dname}"
                            )
                            lock_packages[norm_k] = dobj["version"]
                            res_u = dobj.get("resolved")
                            if not isinstance(
                                res_u, str
                            ) or not _is_public_npm_tarball_url(res_u, dname):
                                lock_non_registry_keys.add(norm_k)
            except Exception as exc:
                lock_err = f"{cfg_rel} failed to parse: {exc}"
                symlink_errors.append(lock_err)

    ts_files = list(
        iter_repo_files(
            repo_dir,
            suffixes={".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"},
        )
    )
    runtime_imports: set[str] = set()
    test_imports: set[str] = set()
    for tf in ts_files:
        rel_parts = tf.relative_to(repo_dir).parts
        is_test = (
            any(
                p in ("tests", "test", "__tests__", "fixtures", "fuzz", "scripts")
                for p in rel_parts[:-1]
            )
            or ".test." in tf.name
            or ".spec." in tf.name
        )
        target = test_imports if is_test else runtime_imports
        target.update(
            extract_ts_lexer_imports(
                tf.read_text(encoding="utf-8", errors="replace"),
                is_jsx=tf.suffix.lower() in (".tsx", ".jsx"),
            )
        )
    all_deps = {**dev_deps, **runtime_deps}
    return {
        "present": has_ts_lib or bool(ts_files),
        "packages": packages_meta,
        "runtime_deps": runtime_deps,
        "dev_deps": dev_deps,
        "deps": all_deps,
        "overridden_packages": overridden_packages,
        "lock_present": lock_present,
        "lock_dirs": lock_dirs,
        "lock_packages": lock_packages,
        "lock_non_registry_keys": lock_non_registry_keys,
        "lock_error": lock_err,
        "runtime_imports": runtime_imports,
        "test_imports": test_imports,
    }


def _cmd_word_basename(token: str) -> str:
    t = token.strip().strip("'\"")
    if not t:
        return ""
    base = t.replace("\\", "/").rsplit("/", 1)[-1]
    return base[:-4] if base.lower().endswith(".exe") else base


def _strip_shell_line_comment(line: str) -> str:
    in_single = False
    in_double = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and not in_single:
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1].isspace():
                return line[:i]
        i += 1
    return line


def _split_shell_command_segments(line: str) -> list[str]:
    """Split a shell/Makefile command line on unquoted ;, |, &&, ||, & and recurse into (...) subshells."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    paren_depth = 0
    var_paren_depth = 0
    i = 0
    n = len(line)

    def _has_outer_matching_parens(s: str) -> bool:
        if len(s) < 2 or s[0] != "(" or s[-1] != ")":
            return False
        d = 0
        sq = False
        dq = False
        k = 0
        m = len(s)
        while k < m:
            c = s[k]
            if c == "\\" and not sq:
                k += 2
                continue
            if c == "'" and not dq:
                sq = not sq
            elif c == '"' and not sq:
                dq = not dq
            elif not sq and not dq:
                if c == "(":
                    d += 1
                elif c == ")":
                    d -= 1
                    if d == 0 and k < m - 1:
                        return False
            k += 1
        return d == 0

    def flush() -> None:
        seg = "".join(buf).strip()
        buf.clear()
        if not seg:
            return
        if _has_outer_matching_parens(seg):
            segments.extend(_split_shell_command_segments(seg[1:-1]))
        else:
            segments.append(seg)

    while i < n:
        ch = line[i]
        if ch == "\\" and not in_single:
            if i + 1 < n:
                buf.append(line[i : i + 2])
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double:
            if line.startswith("$(", i) or line.startswith("${", i):
                var_paren_depth += 1
                buf.append(line[i : i + 2])
                i += 2
                continue
            if var_paren_depth > 0 and ch in (")", "}"):
                var_paren_depth -= 1
                buf.append(ch)
                i += 1
                continue
            if var_paren_depth == 0:
                if ch == "(":
                    paren_depth += 1
                    buf.append(ch)
                    i += 1
                    continue
                if ch == ")" and paren_depth > 0:
                    paren_depth -= 1
                    buf.append(ch)
                    i += 1
                    continue
                if paren_depth == 0:
                    if line.startswith(("&&", "||"), i):
                        flush()
                        i += 2
                        continue
                    if ch in (";", "|", "&"):
                        # Do not split redirections like 2>&1 or &>file
                        if ch == "&" and (
                            (i > 0 and line[i - 1] in (">", "<"))
                            or (i + 1 < n and line[i + 1] == ">")
                        ):
                            buf.append(ch)
                            i += 1
                            continue
                        flush()
                        i += 1
                        continue
        buf.append(ch)
        i += 1
    flush()
    return segments


def _extract_make_shell_calls(line: str) -> list[str]:
    """Extract single-dollar Make $(shell ...) / ${shell ...} bodies."""
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "$" and i + 1 < n and line[i + 1] == "$":
            i += 2
            continue
        if line[i] == "$" and i + 1 < n and line[i + 1] in ("(", "{"):
            opener = line[i + 1]
            closer = ")" if opener == "(" else "}"
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if line[j] == opener:
                    depth += 1
                elif line[j] == closer:
                    depth -= 1
                j += 1
            if depth == 0:
                inner = line[i + 2 : j - 1].strip()
                if inner.startswith("shell ") and len(inner) > 6:
                    cmd = inner[6:].strip()
                    out.append(cmd)
                    out.extend(_extract_make_shell_calls(cmd))
            i = i + 2
            continue
        i += 1
    return out


def _extract_posix_command_substitutions(shell_text: str) -> list[str]:
    """Extract unescaped, non-single-quoted $(...) and `...` POSIX shell command substitutions."""
    out: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(shell_text)
    while i < n:
        ch = shell_text[i]
        if ch == "\\" and not in_single:
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            i += 1
            continue
        if not in_single:
            if ch == "`":
                j = i + 1
                bt_buf: list[str] = []
                while j < n:
                    if shell_text[j] == "\\":
                        if j + 1 < n and shell_text[j + 1] in ("$", "`", "\\", '"'):
                            bt_buf.append(shell_text[j + 1])
                        elif j + 1 < n:
                            bt_buf.append(shell_text[j : j + 2])
                        j += 2
                        continue
                    if shell_text[j] == "`":
                        break
                    bt_buf.append(shell_text[j])
                    j += 1
                if j < n and shell_text[j] == "`":
                    inner_bt = "".join(bt_buf).strip()
                    if inner_bt:
                        out.append(inner_bt)
                        out.extend(_extract_posix_command_substitutions(inner_bt))
                    i = j + 1
                    continue
            if shell_text.startswith("$(", i) and not shell_text.startswith("$((", i):
                depth = 1
                j = i + 2
                sub_sq = False
                sub_dq = False
                while j < n and depth > 0:
                    sc = shell_text[j]
                    if sc == "\\" and not sub_sq:
                        j += 2
                        continue
                    if sc == "'" and not sub_dq:
                        sub_sq = not sub_sq
                    elif sc == '"' and not sub_sq:
                        sub_dq = not sub_dq
                    elif not sub_sq and not sub_dq:
                        if sc == "(":
                            depth += 1
                        elif sc == ")":
                            depth -= 1
                    j += 1
                if depth == 0:
                    inner_sub = shell_text[i + 2 : j - 1].strip()
                    if inner_sub:
                        out.append(inner_sub)
                        out.extend(_extract_posix_command_substitutions(inner_sub))
                    i = j
                    continue
        i += 1
    return out


def _normalize_make_recipe_for_shell_subst(
    recipe: str,
    var_aliases: set[str] | None = None,
    pkg: str = "",
) -> str:
    """Expand known Make executable aliases, replace other single-$ Make $(VAR)/${VAR} with inert tokens, and unescape $$ -> $."""
    aliases = var_aliases or set()
    buf: list[str] = []
    i = 0
    n = len(recipe)
    while i < n:
        if recipe[i] == "$":
            if i + 1 < n and recipe[i + 1] == "$":
                buf.append("$")
                i += 2
                continue
            if i + 1 < n and recipe[i + 1] in ("(", "{"):
                opener = recipe[i + 1]
                closer = ")" if opener == "(" else "}"
                depth = 1
                j = i + 2
                while j < n and depth > 0:
                    if recipe[j] == opener:
                        depth += 1
                    elif recipe[j] == closer:
                        depth -= 1
                    j += 1
                inner_var = recipe[i + 2 : j - 1].strip() if depth == 0 else ""
                if pkg and inner_var in aliases:
                    buf.append(pkg)
                else:
                    buf.append("__MAKE_EXP__")
                i = j
                continue
            if pkg and i + 1 < n and recipe[i + 1] in aliases:
                buf.append(pkg)
            else:
                buf.append("__MAKE_VAR__")
            i += 2
            continue
        buf.append(recipe[i])
        i += 1
    return "".join(buf)


def _extract_subshell_snippets(
    line: str,
    *,
    is_makefile: bool = False,
    is_make_recipe: bool = False,
    var_aliases: set[str] | None = None,
    pkg: str = "",
) -> list[str]:
    """Extract command substitutions respecting POSIX quoting and Make vs. shell expansion semantics."""
    if is_makefile:
        out: list[str] = []
        for raw_sh in _extract_make_shell_calls(line):
            norm_sh = _normalize_make_recipe_for_shell_subst(
                raw_sh, var_aliases=var_aliases, pkg=pkg
            )
            out.append(norm_sh)
            out.extend(_extract_posix_command_substitutions(norm_sh))
        if is_make_recipe:
            out.extend(
                _extract_posix_command_substitutions(
                    _normalize_make_recipe_for_shell_subst(
                        line, var_aliases=var_aliases, pkg=pkg
                    )
                )
            )
        return out
    return _extract_posix_command_substitutions(line)


def _segment_invokes_binary(
    seg: str, pkg: str, var_aliases: set[str], *, is_makefile: bool
) -> bool:
    try:
        words = shlex.split(seg, posix=True)
    except ValueError:
        words = seg.split()
    if not words:
        return False

    idx = 0
    wlen = len(words)
    shell_keywords = frozenset(
        {"then", "else", "elif", "do", "!", "if", "while", "until"}
    )
    env_assign_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")

    while idx < wlen:
        tok = words[idx]
        if idx == 0 or words[idx - 1] in shell_keywords:
            tok = tok.lstrip("@-+")
        if not tok or tok in shell_keywords:
            idx += 1
            continue
        if env_assign_re.match(tok):
            idx += 1
            continue
        base = _cmd_word_basename(tok)
        if base == "env":
            idx += 1
            while idx < wlen:
                et = words[idx]
                if et in ("-u", "-C", "-S") and idx + 1 < wlen:
                    idx += 2
                elif et.startswith("-") or env_assign_re.match(et):
                    idx += 1
                else:
                    break
            continue
        if base in ("command", "builtin", "exec", "nohup", "time"):
            idx += 1
            while idx < wlen and words[idx].startswith("-"):
                if base == "command" and words[idx] in ("-v", "-V"):
                    # `command -v <pkg>` checks CLI availability just like `shutil.which`
                    if idx + 1 < wlen and _cmd_word_basename(words[idx + 1]) == pkg:
                        return True
                idx += 1
            continue
        if base == "which":
            idx += 1
            while idx < wlen and words[idx].startswith("-"):
                idx += 1
            return idx < wlen and _cmd_word_basename(words[idx]) == pkg
        if base == "timeout":
            idx += 1
            while idx < wlen and words[idx].startswith("-"):
                if words[idx] in ("-k", "-s") and idx + 1 < wlen:
                    idx += 2
                else:
                    idx += 1
            if idx < wlen:
                idx += 1  # skip duration
            continue
        if base == "xargs":
            idx += 1
            while idx < wlen and words[idx].startswith("-"):
                if (
                    words[idx] in ("-n", "-L", "-P", "-I", "-J", "-s", "-a", "-d")
                    and idx + 1 < wlen
                ):
                    idx += 2
                else:
                    idx += 1
            continue
        if base in ("sh", "bash", "zsh", "dash"):
            j = idx + 1
            while j < wlen and words[j].startswith("-"):
                flag_grp = words[j][1:]
                if "c" in flag_grp and not words[j].startswith("--"):
                    if j + 1 < wlen:
                        return _shell_text_invokes_binary(
                            words[j + 1], pkg, is_makefile=is_makefile
                        )
                    return False
                j += 1
            return False

        if base == pkg:
            return True
        raw_clean = tok.strip("'\"")
        for alias in var_aliases:
            if raw_clean in (f"$({alias})", f"${{{alias}}}", f"${alias}"):
                return True
        return False
    return False


def _split_posix_shell_logical_lines(raw_text: str) -> list[str]:
    """Split POSIX shell text into logical command lines while preserving multiline quotes and stripping comments."""
    lines: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(raw_text)
    while i < n:
        ch = raw_text[i]
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if ch == "\\":
                if i + 1 < n and raw_text[i + 1] == "\n":
                    i += 2
                    continue
                if i + 1 < n:
                    buf.append(raw_text[i : i + 2])
                    i += 2
                    continue
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue

        # Unquoted context
        if ch == "\\":
            if i + 1 < n and raw_text[i + 1] == "\n":
                buf.append(" ")
                i += 2
                continue
            if i + 1 < n:
                buf.append(raw_text[i : i + 2])
                i += 2
                continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue
        if ch == "#" and (not buf or buf[-1] in (" ", "\t", ";", "&", "|", "(", ")")):
            nl = raw_text.find("\n", i)
            i = n if nl == -1 else nl
            continue
        if ch in ("\n", "\r"):
            seg = "".join(buf).strip()
            buf.clear()
            if seg:
                lines.append(seg)
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        lines.append(tail)
    return lines


def _expand_make_string(
    expr: str,
    make_vars: dict[str, tuple[str, str]],
    shell_cmds_out: list[str],
    *,
    depth: int = 0,
) -> str:
    """Expand GNU Make variables and $(shell ...) calls against the current make_vars snapshot."""
    if depth > 8:
        return ""
    buf: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        if expr[i] != "$":
            buf.append(expr[i])
            i += 1
            continue
        if i + 1 >= n:
            buf.append("$")
            i += 1
            continue
        if expr[i + 1] == "$":
            buf.append("$")
            i += 2
            continue
        if expr[i + 1] in ("(", "{"):
            stack = [")" if expr[i + 1] == "(" else "}"]
            j = i + 2
            while j < n and stack:
                if expr[j] == "$" and j + 1 < n and expr[j + 1] in ("(", "{"):
                    stack.append(")" if expr[j + 1] == "(" else "}")
                    j += 2
                    continue
                if expr[j] == stack[-1]:
                    stack.pop()
                    j += 1
                    continue
                if expr[j] == "(" and stack[-1] == ")":
                    stack.append(")")
                elif expr[j] == "{" and stack[-1] == "}":
                    stack.append("}")
                j += 1
            if not stack:
                inner_raw = expr[i + 2 : j - 1]
                inner_l = inner_raw.lstrip()
                if inner_l.startswith(("shell ", "shell\t")):
                    raw_sh = inner_l[6:].strip()
                    exp_sh = _expand_make_string(
                        raw_sh, make_vars, shell_cmds_out, depth=depth + 1
                    )
                    shell_cmds_out.append(exp_sh)
                    buf.append("__MAKE_SHELL_OUT__")
                else:
                    vkey = _expand_make_string(
                        inner_raw.strip(), make_vars, shell_cmds_out, depth=depth + 1
                    )
                    if vkey in make_vars:
                        v_kind, v_val = make_vars[vkey]
                        if v_kind == "simple":
                            buf.append(v_val)
                        else:
                            buf.append(
                                _expand_make_string(
                                    v_val, make_vars, shell_cmds_out, depth=depth + 1
                                )
                            )
                    else:
                        buf.append("__UNSET_MAKE_VAR__")
                i = j
                continue
        # Single-character Make variable `$X`
        vchar = expr[i + 1]
        if vchar in make_vars:
            v_kind, v_val = make_vars[vchar]
            buf.append(
                v_val
                if v_kind == "simple"
                else _expand_make_string(
                    v_val, make_vars, shell_cmds_out, depth=depth + 1
                )
            )
        else:
            buf.append("__UNSET_MAKE_VAR__")
        i += 2
    return "".join(buf)


def _shell_text_invokes_binary(
    raw_text: str, pkg: str, *, is_makefile: bool = False
) -> bool:
    if is_makefile:
        logical_lines: list[str] = []
        cont = ""
        for raw_line in raw_text.splitlines():
            was_tab = raw_line.startswith("\t")
            no_comment = _strip_shell_line_comment(raw_line)
            if no_comment.rstrip().endswith("\\"):
                piece = no_comment.rstrip()[:-1]
                cont = (cont + " " + piece.lstrip()) if cont else piece
            else:
                full = (cont + " " + no_comment.lstrip()) if cont else no_comment
                cont = ""
                if full.strip():
                    if was_tab and not full.startswith("\t"):
                        full = "\t" + full
                    logical_lines.append(full)
        if cont.strip():
            logical_lines.append(cont)

        make_assign_re = re.compile(
            r"^\s*(?:export\s+|override\s+|private\s+)*([A-Za-z_][A-Za-z0-9_]*)\s*(::=|:=|\?=|\+=|=)\s*(.*)$"
        )
        make_vars: dict[str, tuple[str, str]] = {}
        pattern_var_order: list[str] = []
        pattern_var_map: dict[str, dict[str, tuple[str, str]]] = {}
        exact_target_vars: dict[str, dict[str, tuple[str, str]]] = {}
        shell_scripts: list[str] = []
        raw_recipes: list[tuple[list[str], str]] = []
        current_targets: list[str] = []

        def _make_target_matches(pat: str, tgt: str) -> bool:
            if pat == tgt:
                return True
            if "%" in pat:
                pre, post = pat.split("%", 1)
                return (
                    len(tgt) >= len(pre) + len(post)
                    and tgt.startswith(pre)
                    and tgt.endswith(post)
                )
            return False

        def _overlay_make_scope(
            base_env: dict[str, tuple[str, str]],
            scope_tbl: dict[str, tuple[str, str]],
        ) -> dict[str, tuple[str, str]]:
            out = dict(base_env)
            for vk, (vkind, vval) in scope_tbl.items():
                if vkind == "append":
                    if vk in out:
                        bk, bv = out[vk]
                        base_expr = bv.replace("$", "$$") if bk == "simple" else bv
                        out[vk] = (
                            "recursive",
                            f"{base_expr} {vval}".strip() if base_expr else vval,
                        )
                    else:
                        out[vk] = ("recursive", vval)
                else:
                    out[vk] = (vkind, vval)
            return out

        def _definition_make_env(tgt: str) -> dict[str, tuple[str, str]]:
            # GNU Make record_target_var(): pattern assignments see only globals at definition time;
            # exact target assignments see globals + that target's own local table (never pattern_var_map).
            if "%" in tgt:
                return dict(make_vars)
            return _overlay_make_scope(make_vars, exact_target_vars.get(tgt, {}))

        def _recipe_make_env(tgt: str) -> dict[str, tuple[str, str]]:
            # GNU Make initialize_file_variables(): at recipe time, globals < matching patterns < exact target.
            env = dict(make_vars)
            matching_pats = [
                p for p in pattern_var_order if _make_target_matches(p, tgt)
            ]
            matching_pats.sort(key=lambda p: len(p) - 1)
            for mp in matching_pats:
                env = _overlay_make_scope(env, pattern_var_map[mp])
            env = _overlay_make_scope(env, exact_target_vars.get(tgt, {}))
            return env

        def _apply_make_var_assign(
            dest_tbl: dict[str, tuple[str, str]],
            eval_env: dict[str, tuple[str, str]],
            vname: str,
            vop: str,
            vrhs: str,
            *,
            is_scoped: bool = False,
        ) -> None:
            if vop in (":=", "::="):
                exp_rhs = _expand_make_string(vrhs, eval_env, shell_scripts)
                dest_tbl[vname] = ("simple", exp_rhs)
            elif vop == "?=":
                if vname not in eval_env:
                    dest_tbl[vname] = ("recursive", vrhs)
            elif vop == "+=":
                if is_scoped and vname not in dest_tbl:
                    # Target/pattern `+=` without an existing local definition defers inheritance until recipe time
                    dest_tbl[vname] = ("append", vrhs)
                elif is_scoped and dest_tbl[vname][0] == "append":
                    prev_app = dest_tbl[vname][1]
                    dest_tbl[vname] = (
                        "append",
                        f"{prev_app} {vrhs}".strip() if prev_app else vrhs,
                    )
                elif vname in dest_tbl and dest_tbl[vname][0] == "simple":
                    exp_add = _expand_make_string(vrhs, eval_env, shell_scripts)
                    prev_v = dest_tbl[vname][1]
                    dest_tbl[vname] = (
                        "simple",
                        f"{prev_v} {exp_add}".strip() if prev_v else exp_add,
                    )
                elif vname in dest_tbl:
                    prev_v = dest_tbl[vname][1]
                    dest_tbl[vname] = (
                        "recursive",
                        f"{prev_v} {vrhs}".strip() if prev_v else vrhs,
                    )
                else:
                    dest_tbl[vname] = ("recursive", vrhs)
            else:
                dest_tbl[vname] = ("recursive", vrhs)

        # Phase 1: top-to-bottom variable assignments (immediate `:=` evaluated at definition point, deferred `=`), target/pattern variables, and rule headers
        for ll in logical_lines:
            if ll.startswith("\t"):
                raw_recipes.append(
                    (list(current_targets), re.sub(r"^\t[\t @+-]*", "", ll))
                )
                continue
            m_as = make_assign_re.match(ll)
            if m_as:
                _apply_make_var_assign(
                    make_vars,
                    make_vars,
                    m_as.group(1),
                    m_as.group(2),
                    m_as.group(3).strip(),
                    is_scoped=False,
                )
                continue
            m_target = re.match(r"^([^:=]+):(?!=)(.*)$", ll)
            if m_target:
                lhs_targets_exp = _expand_make_string(
                    m_target.group(1), make_vars, shell_scripts
                )
                t_names = [t for t in lhs_targets_exp.split() if t]
                tail = m_target.group(2)
                m_tvar = make_assign_re.match(tail)
                if m_tvar:
                    tv_name, tv_op, tv_rhs = (
                        m_tvar.group(1),
                        m_tvar.group(2),
                        m_tvar.group(3).strip(),
                    )
                    for tn in t_names:
                        cur_env = _definition_make_env(tn)
                        if "%" in tn:
                            if tn not in pattern_var_map:
                                pattern_var_order.append(tn)
                                pattern_var_map[tn] = {}
                            dest = pattern_var_map[tn]
                        else:
                            dest = exact_target_vars.setdefault(tn, {})
                        _apply_make_var_assign(
                            dest,
                            cur_env,
                            tv_name,
                            tv_op,
                            tv_rhs,
                            is_scoped=True,
                        )
                    continue
                current_targets = t_names
                prereq_part = tail.split(";", 1)[0]
                _expand_make_string(prereq_part, make_vars, shell_scripts)
                if ";" in tail:
                    raw_recipes.append(
                        (
                            list(current_targets),
                            re.sub(r"^[\t @+-]*", "", tail.split(";", 1)[1]),
                        )
                    )
                continue
            _expand_make_string(ll, make_vars, shell_scripts)

        # Phase 2: expand target recipes against final Phase 1 globals overlaid with pattern (< exact target) variables
        for rec_targets, rec in raw_recipes:
            if not rec_targets:
                local_vars = dict(make_vars)
            else:
                local_vars = dict(make_vars)
                for rt in rec_targets:
                    local_vars.update(_recipe_make_env(rt))
            exp_rec = _expand_make_string(rec, local_vars, shell_scripts)
            exp_rec_clean = re.sub(r"^[\t @+-]*", "", exp_rec)
            if exp_rec_clean:
                shell_scripts.append(exp_rec_clean)

        for sh_script in shell_scripts:
            for sh_line in _split_posix_shell_logical_lines(sh_script):
                for sub_cmd in [
                    sh_line,
                    *_extract_posix_command_substitutions(sh_line),
                ]:
                    for seg in _split_shell_command_segments(sub_cmd):
                        if _segment_invokes_binary(seg, pkg, set(), is_makefile=True):
                            return True
        return False

    logical_lines = _split_posix_shell_logical_lines(raw_text)
    candidate_cmds: list[str] = []
    for ll in logical_lines:
        candidate_cmds.extend(_extract_posix_command_substitutions(ll))
        candidate_cmds.append(ll.lstrip("\t"))

    for cmd_line in candidate_cmds:
        for seg in _split_shell_command_segments(cmd_line):
            if _segment_invokes_binary(seg, pkg, set(), is_makefile=False):
                return True
    return False


def _collect_workflow_run_scripts_and_pins(
    wdoc: Any, upper_key: str
) -> tuple[list[str], list[str]]:
    """Walk a structurally loaded workflow YAML document for step `run` strings and `<PKG>_VERSION` pins."""
    scripts: list[str] = []
    pins: list[str] = []
    pin_re = re.compile(
        rf"\b{re.escape(upper_key)}\s*(?:[:?]?=|:)\s*['\"]?(v?[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)['\"]?"
    )

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            env_obj = node.get("env")
            if isinstance(env_obj, dict):
                for ek, ev in env_obj.items():
                    if str(ek).strip() == upper_key and isinstance(ev, str):
                        evs = ev.strip()
                        if PROV_VER_RE.match(evs):
                            pins.append(evs)
            steps_obj = node.get("steps")
            if isinstance(steps_obj, list):
                for step in steps_obj:
                    if isinstance(step, dict):
                        run_val = step.get("run")
                        if isinstance(run_val, str):
                            scripts.append(run_val)
                            for mp in pin_re.finditer(run_val):
                                pins.append(mp.group(1))
                        s_env = step.get("env")
                        if isinstance(s_env, dict):
                            for ek, ev in s_env.items():
                                if str(ek).strip() == upper_key and isinstance(ev, str):
                                    evs = ev.strip()
                                    if PROV_VER_RE.match(evs):
                                        pins.append(evs)
            for k, v in node.items():
                if k != "steps":
                    _walk(v)
        elif isinstance(node, list):
            for elem in node:
                _walk(elem)

    _walk(wdoc)
    return scripts, pins


def _goneat_tools_doc_mentions_pkg(tdoc: Any, pkg: str) -> tuple[bool, list[str]]:
    matched = False
    pins: list[str] = []

    def _walk(node: Any) -> None:
        nonlocal matched
        if isinstance(node, dict):
            for k, v in node.items():
                ks = str(k).strip()
                if ks == pkg and isinstance(v, (dict, str)):
                    matched = True
                    if isinstance(v, str) and PROV_VER_RE.match(v.strip()):
                        pins.append(v.strip())
                    elif isinstance(v, dict) and isinstance(v.get("version"), str):
                        vs = v["version"].strip()
                        if PROV_VER_RE.match(vs):
                            pins.append(vs)
                if (
                    ks in ("name", "binary", "command", "package")
                    and str(v).strip() == pkg
                ):
                    matched = True
                    ver_v = node.get("version")
                    if isinstance(ver_v, str) and PROV_VER_RE.match(ver_v.strip()):
                        pins.append(ver_v.strip())
                if (
                    ks in ("repo", "repository", "package")
                    and isinstance(v, str)
                    and v.strip().endswith(f"/{pkg}")
                ):
                    matched = True
                    ver_v = node.get("version")
                    if isinstance(ver_v, str) and PROV_VER_RE.match(ver_v.strip()):
                        pins.append(ver_v.strip())
                _walk(v)
        elif isinstance(node, list):
            for elem in node:
                _walk(elem)

    _walk(tdoc)
    return matched, pins


def _python_ast_invokes_binary(raw_text: str, pkg: str) -> bool:
    try:
        tree = ast.parse(raw_text)
    except SyntaxError:
        return False

    def _expr_resolves_to_pkg(node: ast.AST, env_aliases: set[str]) -> bool:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return _cmd_word_basename(node.value) == pkg
        if isinstance(node, ast.Name):
            return node.id in env_aliases
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return _expr_resolves_to_pkg(node.right, env_aliases)
        if isinstance(node, ast.Call):
            cname = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            )
            if cname in ("str", "fspath", "Path") and node.args:
                return _expr_resolves_to_pkg(node.args[0], env_aliases)
            if cname == "which" and node.args:
                return _expr_resolves_to_pkg(node.args[0], env_aliases)
            if cname == "get" and len(node.args) >= 2:
                return _expr_resolves_to_pkg(node.args[1], env_aliases)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            return any(_expr_resolves_to_pkg(v, env_aliases) for v in node.values)
        return False

    alias_vars: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            if _expr_resolves_to_pkg(node.value, alias_vars):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        alias_vars.add(tgt.id)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if isinstance(node.target, ast.Name) and _expr_resolves_to_pkg(
                node.value, alias_vars
            ):
                alias_vars.add(node.target.id)

    subproc_callees = frozenset({"run", "Popen", "call", "check_call", "check_output"})
    shell_callees = frozenset({"system", "popen", "create_subprocess_shell"})
    exec_callees = frozenset(
        {
            "create_subprocess_exec",
            "execv",
            "execve",
            "execvp",
            "execvpe",
            "execl",
            "execlp",
        }
    )

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = (
            node.func.id
            if isinstance(node.func, ast.Name)
            else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
        )
        if callee == "which":
            arg0 = node.args[0] if node.args else None
            if arg0 is None:
                for kw in node.keywords:
                    if kw.arg == "cmd":
                        arg0 = kw.value
            if arg0 is not None and _expr_resolves_to_pkg(arg0, alias_vars):
                return True
        elif callee in shell_callees:
            arg0 = node.args[0] if node.args else None
            if (
                isinstance(arg0, ast.Constant)
                and isinstance(arg0.value, str)
                and _shell_text_invokes_binary(arg0.value, pkg)
            ):
                return True
        elif callee in exec_callees:
            if node.args and _expr_resolves_to_pkg(node.args[0], alias_vars):
                return True
        elif callee in subproc_callees:
            is_shell = any(
                kw.arg == "shell"
                and isinstance(kw.value, ast.Constant)
                and kw.value.value is True
                for kw in node.keywords
            )
            cmd_arg = node.args[0] if node.args else None
            exec_kw = None
            for kw in node.keywords:
                if kw.arg == "args" and cmd_arg is None:
                    cmd_arg = kw.value
                elif kw.arg == "executable":
                    exec_kw = kw.value
            if exec_kw is not None and _expr_resolves_to_pkg(exec_kw, alias_vars):
                return True
            if cmd_arg is None:
                continue
            if is_shell:
                if isinstance(cmd_arg, ast.Constant) and isinstance(cmd_arg.value, str):
                    if _shell_text_invokes_binary(cmd_arg.value, pkg):
                        return True
                elif isinstance(cmd_arg, (ast.List, ast.Tuple)) and cmd_arg.elts:
                    el0 = cmd_arg.elts[0]
                    if (
                        isinstance(el0, ast.Constant)
                        and isinstance(el0.value, str)
                        and _shell_text_invokes_binary(el0.value, pkg)
                    ):
                        return True
            else:
                if isinstance(cmd_arg, (ast.List, ast.Tuple)) and cmd_arg.elts:
                    if _expr_resolves_to_pkg(cmd_arg.elts[0], alias_vars):
                        return True
                elif isinstance(cmd_arg, ast.Constant) and isinstance(
                    cmd_arg.value, str
                ):
                    first_tok = cmd_arg.value.strip().split()
                    if first_tok and _cmd_word_basename(first_tok[0]) == pkg:
                        return True
                elif _expr_resolves_to_pkg(cmd_arg, alias_vars):
                    return True
    return False


def cli_surface_check_binary(
    rel_path: str, raw_text: str, pkg: str
) -> tuple[bool, list[str]]:
    """Return (invoked_or_pinned, discovered_version_pins) for CLI binary pkg in rel_path."""
    low = rel_path.lower()
    pins: list[str] = []
    upper_key = pkg.upper().replace("-", "_") + "_VERSION"

    # Extract `<PKG>_VERSION` pins from non-comment lines of non-Python automation files
    if not low.endswith(".py"):
        for rl in raw_text.splitlines():
            if rl.lstrip().startswith("#"):
                continue
            nc = _strip_shell_line_comment(rl)
            for m_pin in re.finditer(
                rf"\b{re.escape(upper_key)}\s*(?:[:?]?=|:)\s*['\"]?(v?[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)['\"]?",
                nc,
            ):
                pins.append(m_pin.group(1))

    if low.endswith(".tool-versions"):
        matched = False
        for rl in raw_text.splitlines():
            nc = rl.split("#", 1)[0].strip()
            if not nc:
                continue
            parts = nc.split()
            if parts[0] == pkg:
                matched = True
                if len(parts) >= 2 and PROV_VER_RE.match(parts[1]):
                    pins.append(parts[1])
        return matched, pins

    if low.endswith("mise.toml"):
        matched = False
        try:
            mdata = tomllib.loads(raw_text)
        except Exception:
            return False, pins
        tools_tbl = mdata.get("tools")
        if isinstance(tools_tbl, dict):
            for tkey, tval in tools_tbl.items():
                ks = str(tkey)
                if ks == pkg or ks.endswith(f"/{pkg}"):
                    matched = True
                    vstr = (
                        tval
                        if isinstance(tval, str)
                        else (
                            tval.get("version")
                            if isinstance(tval, dict)
                            and isinstance(tval.get("version"), str)
                            else None
                        )
                    )
                    if vstr and PROV_VER_RE.match(vstr):
                        pins.append(vstr)
        tasks_tbl = mdata.get("tasks")
        if isinstance(tasks_tbl, dict):
            for task_obj in tasks_tbl.values():
                run_val = (
                    task_obj
                    if isinstance(task_obj, str)
                    else (task_obj.get("run") if isinstance(task_obj, dict) else None)
                )
                if isinstance(run_val, str) and _shell_text_invokes_binary(
                    run_val, pkg
                ):
                    matched = True
                elif isinstance(run_val, list):
                    for rv in run_val:
                        if isinstance(rv, str) and _shell_text_invokes_binary(rv, pkg):
                            matched = True
        return matched, pins

    if low.endswith(".py"):
        return _python_ast_invokes_binary(raw_text, pkg), pins

    is_mk = low == "makefile" or low.endswith(("/makefile", ".mk"))
    return _shell_text_invokes_binary(raw_text, pkg, is_makefile=is_mk), pins


def parse_cli_tree(
    repo_dir: Path,
    symlink_errors: list[str],
    yaml_cmd: list[str] | None = None,
) -> dict[str, Any]:
    """Collect non-symlink automation/tool surfaces for structured CLI command verification."""
    surfaces: dict[str, str] = {}
    yaml_docs: dict[str, Any] = {}
    workflow_not_evaluated: list[str] = []
    fixed_candidates = [
        repo_dir / "Makefile",
        repo_dir / ".goneat/tools.yaml",
        repo_dir / ".goneat/tools.local.yaml",
        repo_dir / "mise.toml",
        repo_dir / ".tool-versions",
    ]
    for fc in fixed_candidates:
        if os.path.lexists(fc) and not is_in_repo_regular_file(repo_dir, fc):
            symlink_errors.append(
                f"{fc.relative_to(repo_dir).as_posix()} must be an in-repository regular file (symlink refused)"
            )
            continue
        if is_in_repo_regular_file(repo_dir, fc):
            rel = fc.relative_to(repo_dir).as_posix()
            txt = _read_text_bom_aware(fc, rel, symlink_errors)
            if txt is None:
                continue
            if rel.lower().endswith((".yaml", ".yml")):
                if yaml_cmd is None:
                    workflow_not_evaluated.append(rel)
                else:
                    try:
                        yaml_docs[rel] = load_structured_file(fc, yaml_cmd)
                    except Exception as exc:
                        symlink_errors.append(f"{rel} failed to parse: {exc}")
            else:
                surfaces[rel] = txt
    for sub in ("scripts", ".github/workflows"):
        sub_dir = repo_dir / sub
        if os.path.lexists(sub_dir) and os.path.islink(sub_dir):
            symlink_errors.append(f"{sub} directory symlink is refused")
            continue
        if sub_dir.is_dir():
            for fpath in iter_repo_files(sub_dir):
                if fpath.suffix.lower() in (
                    ".sh",
                    ".py",
                    ".yaml",
                    ".yml",
                    ".mk",
                    "",
                ):
                    rel = fpath.relative_to(repo_dir).as_posix()
                    txt = _read_text_bom_aware(fpath, rel, symlink_errors)
                    if txt is None:
                        continue
                    if fpath.suffix.lower() in (".yaml", ".yml"):
                        if yaml_cmd is None:
                            workflow_not_evaluated.append(rel)
                        else:
                            try:
                                yaml_docs[rel] = load_structured_file(fpath, yaml_cmd)
                            except Exception as exc:
                                symlink_errors.append(f"{rel} failed to parse: {exc}")
                    else:
                        surfaces[rel] = txt
    return {
        "surfaces": surfaces,
        "yaml_docs": yaml_docs,
        "workflow_not_evaluated": workflow_not_evaluated,
    }


def discover_pinned_contracts(
    repo_dir: Path,
    repo_decl: dict[str, Any] | None,
    known_contracts: set[str],
    symlink_errors: list[str],
) -> set[str]:
    found: set[str] = set()
    candidates: list[Path] = []
    for fixed in (
        repo_dir / "contract/PIN.md",
        repo_dir / "contract/PIN",
        repo_dir / "docs/contract-pin.md",
    ):
        if os.path.lexists(fixed) and not is_in_repo_regular_file(repo_dir, fixed):
            symlink_errors.append(
                f"{fixed.relative_to(repo_dir).as_posix()} must be an in-repository regular file (symlink refused)"
            )
            continue
        if is_in_repo_regular_file(repo_dir, fixed):
            candidates.append(fixed)

    for sub_rel in ("contract", "conformance/pins"):
        sub_dir = repo_dir / sub_rel
        if os.path.lexists(sub_dir) and os.path.islink(sub_dir):
            symlink_errors.append(f"{sub_rel} directory symlink is refused")
            continue
        if sub_dir.is_dir():
            for child in iter_repo_files(sub_dir):
                if child.suffix.lower() in (
                    "",
                    ".md",
                    ".txt",
                    ".json",
                    ".yaml",
                    ".yml",
                ):
                    candidates.append(child)

    for cpath in candidates:
        if not is_in_repo_regular_file(repo_dir, cpath):
            continue
        rel_cp = cpath.relative_to(repo_dir).as_posix()
        text = _read_text_bom_aware(cpath, rel_cp, symlink_errors)
        if text is None:
            continue
        for tok in CONTRACT_TOKEN_RE.findall(text):
            if tok in known_contracts and tok not in KNOWN_NON_CONTRACTS:
                found.add(tok)

    if isinstance(repo_decl, dict):
        cap_block = repo_decl.get("capabilities")
        if isinstance(cap_block, dict) and isinstance(
            cap_block.get("contract_pins"), list
        ):
            for pin in cap_block["contract_pins"]:
                if isinstance(pin, dict) and isinstance(pin.get("contract"), str):
                    if CONTRACT_ID_RE.match(pin["contract"]):
                        found.add(pin["contract"])
    return set(sorted(found))


def infer_repo_slug(
    repo_dir: Path,
    go_info: dict[str, Any],
    rust_info: dict[str, Any],
    registry: dict[str, Any],
) -> str:
    mod = go_info.get("module", "")
    parts = mod.split("/")
    if len(parts) >= 3 and parts[0] == "github.com":
        return f"{parts[1]}/{parts[2]}"
    repo_url = str(rust_info.get("repository_url", ""))
    m = re.search(
        r"github\.com[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git|/)?$", repo_url
    )
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    known_providers = {e["provider"]["repo"] for e in registry.get("entries", [])}
    parent_candidate = f"{repo_dir.parent.name}/{repo_dir.name}"
    if parent_candidate in known_providers:
        return parent_candidate
    return f"local/{repo_dir.name}"


def determine_active_trees(
    repo_decl: dict[str, Any] | None,
    go_info: dict[str, Any],
    rust_info: dict[str, Any],
    py_info: dict[str, Any],
    ts_info: dict[str, Any],
) -> tuple[list[str], list[str], list[str]]:
    """Return (active_trees, raw_skipped_present_trees, bootstrap_skipped_trees)."""
    bindings = repo_decl.get("bindings") if isinstance(repo_decl, dict) else None
    active: list[str] = []
    raw_skipped_present: list[str] = []
    tree_presence = {
        "go": go_info["present"],
        "rust": rust_info["present"],
        "python": py_info["present"],
        "typescript": ts_info["present"],
    }
    for lang, is_present in tree_presence.items():
        if isinstance(bindings, dict) and lang in bindings:
            status = str(bindings[lang]).strip().lower()
            if status in ("planned", "optional", "none"):
                if is_present:
                    raw_skipped_present.append(lang)
                continue
            if status in ("shipped", "experimental", "active") or is_present:
                active.append(lang)
        elif is_present:
            active.append(lang)
    bootstrap_skipped = list(raw_skipped_present)
    if not active:
        active = [lang for lang, is_present in tree_presence.items() if is_present]
        bootstrap_skipped = [lang for lang in raw_skipped_present if lang not in active]
    return active, raw_skipped_present, bootstrap_skipped


def check_tree_provider_satisfaction(
    tree: str,
    entry: dict[str, Any],
    go_info: dict[str, Any],
    go_imports: dict[str, set[str]],
    rust_info: dict[str, Any],
    py_info: dict[str, Any],
    ts_info: dict[str, Any],
    cli_info: dict[str, Any],
    *,
    role: str = "runtime",
    declared_package: str | None = None,
    declared_version: str | None = None,
) -> tuple[bool, str]:
    impls = [i for i in entry.get("implementations", []) if i["language"] == tree]
    if not impls:
        return (
            False,
            f"provider {entry['provider']['repo']} defines no {tree} implementation",
        )

    impl = impls[0]
    pkg = impl["package"]
    reg_min_ver = impl.get("min_version")

    if tree == "go":
        if go_info.get("lock_error"):
            return False, str(go_info["lock_error"])
        if declared_package and not (
            declared_package == pkg or declared_package.startswith(pkg + "/")
        ):
            return (
                False,
                f"declared Go package {declared_package!r} does not match registry package {pkg!r}",
            )
        target_pkg = declared_package or pkg
        if not go_info["present"]:
            return False, "go.mod is missing"
        matched_mod = None
        req_ver = None
        for mod_path, ver in go_info["requires"].items():
            if target_pkg == mod_path or target_pkg.startswith(mod_path + "/"):
                matched_mod = mod_path
                req_ver = ver
                break
        if matched_mod is None:
            return False, f"go.mod has no require covering {target_pkg}"
        if matched_mod in go_info.get("replaced_modules", set()):
            return (
                False,
                f"go.mod/go.work replaces required provider module {matched_mod} (declare a reviewed exception instead of local/fork replacement)",
            )
        allowed_imports = (
            go_imports["runtime"]
            if role == "runtime"
            else (go_imports["runtime"] | go_imports["test"])
        )
        imported = any(
            imp == target_pkg or imp.startswith(target_pkg + "/")
            for imp in allowed_imports
        )
        if not imported:
            if role == "runtime" and any(
                imp == target_pkg or imp.startswith(target_pkg + "/")
                for imp in go_imports["test"]
            ):
                return (
                    False,
                    f"go.mod requires {matched_mod} ({req_ver}), but {target_pkg} is imported only in *_test.go (not runtime .go source)",
                )
            return (
                False,
                f"go.mod requires {matched_mod} ({req_ver}), but no .go source imports {target_pkg}",
            )
        if reg_min_ver and not version_satisfies_min(req_ver, reg_min_ver):
            return (
                False,
                f"go.mod requirement {req_ver} for {matched_mod} is older than registry minimum {reg_min_ver}",
            )
        if not go_info.get("sum_present"):
            return (
                False,
                f"go.sum is missing for required Go dependency {matched_mod} ({req_ver})",
            )
        sum_vers = go_info["go_sum"].get(matched_mod, set())
        if not sum_vers:
            return False, f"go.sum has no resolved entry for {matched_mod}"
        if req_ver not in sum_vers:
            return (
                False,
                f"go.sum entries {sorted(sum_vers)} do not include selected go.mod requirement {req_ver} for {matched_mod}",
            )
        if declared_version and not declared_version_matches_actual(
            declared_version, req_ver
        ):
            return (
                False,
                f"declared provider.version {declared_version!r} does not match go.mod requirement {req_ver!r}",
            )
        return True, f"satisfied by {target_pkg}@{req_ver}"

    if tree == "rust":
        if rust_info.get("lock_error"):
            return False, str(rust_info["lock_error"])
        if declared_package and declared_package != pkg:
            return (
                False,
                f"declared Rust package {declared_package!r} does not match registry crate {pkg!r}",
            )
        if not rust_info["present"]:
            return False, "Cargo.toml is missing"
        patched_crates = rust_info.get("patched_crates", set())
        if pkg in patched_crates or "*" in patched_crates:
            return (
                False,
                f"Cargo configuration patches or replaces required provider crate {pkg} (declare a reviewed exception instead of local/fork replacement)",
            )

        crates_with_dep: list[tuple[dict[str, Any], dict[str, str]]] = []
        crates_using_dep: list[tuple[dict[str, Any], dict[str, str]]] = []
        test_only_hit = False

        for crate in rust_info["crates"]:
            dep_pool = (
                crate["runtime_deps"]
                if role == "runtime"
                else (crate["runtime_deps"] + crate["dev_deps"])
            )
            matching_specs = [d for d in dep_pool if d["package"] == pkg]
            if not matching_specs and role == "runtime":
                dev_specs = [d for d in crate["dev_deps"] if d["package"] == pkg]
                if dev_specs and rust_code_uses_crate(
                    crate["test_code"], dev_specs[0]["ident"]
                ):
                    test_only_hit = True
            for spec in matching_specs:
                crates_with_dep.append((crate, spec))
                code_to_scan = (
                    crate["runtime_code"]
                    if role == "runtime"
                    else (crate["runtime_code"] + "\n" + crate["test_code"])
                )
                if rust_code_uses_crate(code_to_scan, spec["ident"]):
                    crates_using_dep.append((crate, spec))
                elif role == "runtime" and rust_code_uses_crate(
                    crate["test_code"], spec["ident"]
                ):
                    test_only_hit = True

        if not crates_with_dep:
            if any(
                d["req"] in ("workspace-unresolved", "workspace-invalid-package")
                for crate in rust_info["crates"]
                for d in (crate["runtime_deps"] + crate["dev_deps"])
            ):
                return (
                    False,
                    f"Cargo workspace dependency inheritance for {pkg} is unresolved or uses invalid package override",
                )
            if pkg in rust_info["workspace_deps"]:
                return (
                    False,
                    f"[workspace.dependencies] declares {pkg}, but no workspace member crate depends on it",
                )
            if test_only_hit:
                return (
                    False,
                    f"Cargo crate depends on {pkg} only in dev/test scope, not runtime [dependencies]",
                )
            return False, f"no Cargo crate depends on {pkg}"

        bad_ws = [
            s
            for _, s in crates_with_dep
            if s["req"] in ("workspace-unresolved", "workspace-invalid-package")
        ]
        if bad_ws:
            return (
                False,
                f"member crate workspace inheritance for {pkg} is invalid ({bad_ws[0]['req']})",
            )

        if not crates_using_dep:
            if test_only_hit:
                return (
                    False,
                    f"Cargo.toml depends on {pkg}, but usage appears only in test code (not runtime .rs source)",
                )
            sample_req = crates_with_dep[0][1]["req"]
            sample_ident = crates_with_dep[0][1]["ident"]
            return (
                False,
                f"Cargo.toml depends on {pkg} ({sample_req}), but no non-comment .rs source uses crate {sample_ident}",
            )

        rust_locks_by_dir = rust_info.get("locks_by_dir", {})
        selected_versions: list[str] = []
        for crate, spec in crates_using_dep:
            req_ver = spec["req"]
            if req_ver.startswith(("path:", "git:", "registry:")):
                return (
                    False,
                    f"Cargo.toml dependency {pkg} uses non-registry source {req_ver!r} (declare a reviewed exception instead of path/git/registry substitution)",
                )
            app_rust_locks = _resolve_nearest_ancestor_locks(
                crate.get("rel_dir", ""), rust_locks_by_dir
            )
            if app_rust_locks or (
                role == "runtime" and bool(rust_info.get("lock_present"))
            ):
                locks_to_check = app_rust_locks or [
                    ("Cargo.lock", rust_info.get("lock_versions", {}))
                ]
                for l_rel, l_map in locks_to_check:
                    locked_all = l_map.get(pkg, set())
                    if not locked_all:
                        return (
                            False,
                            f"{l_rel} has no resolved package entry for {pkg}",
                        )
                    compat_locked = sorted(
                        v for v in locked_all if cargo_req_matches_version(req_ver, v)
                    )
                    if not compat_locked:
                        return (
                            False,
                            f"{l_rel} versions {sorted(locked_all)} for {pkg} do not satisfy Cargo.toml requirement {req_ver!r}",
                        )
                    if reg_min_ver and not all(
                        version_satisfies_min(v, reg_min_ver) for v in compat_locked
                    ):
                        return (
                            False,
                            f"{l_rel} resolved version {compat_locked} for {pkg} is older than required {reg_min_ver}",
                        )
                    if declared_version and not any(
                        declared_version_matches_actual(declared_version, sv)
                        for sv in compat_locked
                    ):
                        return (
                            False,
                            f"declared provider.version {declared_version!r} does not match {l_rel} resolved version {compat_locked}",
                        )
                    selected_versions.extend(compat_locked)
            else:
                ok_nolock, exact_pin = cargo_req_satisfies_min_without_lock(
                    req_ver, reg_min_ver
                )
                if not ok_nolock:
                    return (
                        False,
                        f"Cargo.toml requirement {req_ver!r} for {pkg} does not satisfy minimum {reg_min_ver}",
                    )
                if declared_version:
                    if exact_pin is None:
                        return (
                            False,
                            f"declared provider.version {declared_version!r} requires Cargo.lock or an exact '=X.Y.Z' pin (found range {req_ver!r})",
                        )
                    if not declared_version_matches_actual(declared_version, exact_pin):
                        return (
                            False,
                            f"declared provider.version {declared_version!r} does not match pinned Rust version {exact_pin!r}",
                        )
                selected_versions.append(exact_pin or req_ver)

        if declared_version:
            if not any(
                declared_version_matches_actual(declared_version, sv)
                for sv in selected_versions
            ):
                return (
                    False,
                    f"declared provider.version {declared_version!r} does not match selected Rust version {selected_versions}",
                )
        if pkg in rust_info.get("lock_non_registry_crates", set()):
            return (
                False,
                f"Cargo.lock resolves required provider crate {pkg} from a non-crates.io source (declare a reviewed exception instead)",
            )
        return True, f"satisfied by {pkg}@{selected_versions[0]}"

    if tree == "python":
        if py_info.get("lock_error"):
            return False, str(py_info["lock_error"])
        if declared_package and declared_package.lower() != pkg.lower():
            return (
                False,
                f"declared Python package {declared_package!r} does not match registry package {pkg!r}",
            )
        if not py_info["present"]:
            return False, "Python package manifest is missing"
        norm_pkg = pkg.lower()
        norm_dash = _norm_py_pkg_name(norm_pkg)
        ov_py = py_info.get("overridden_packages", set())
        if norm_pkg in ov_py or norm_dash in ov_py or "*" in ov_py:
            return (
                False,
                f"Python configuration redirects required provider package {pkg} via local/git/wheel/index override source (declare a reviewed exception instead)",
            )
        dep_map = py_info["runtime_deps"] if role == "runtime" else py_info["deps"]
        if norm_pkg not in dep_map:
            return False, f"Python manifest does not declare {role} dependency {pkg}"
        spec_str = dep_map[norm_pkg]
        py_sources = (
            py_info.get("runtime_dep_sources", {}).get(norm_pkg, [])
            if role == "runtime"
            else [
                *py_info.get("runtime_dep_sources", {}).get(norm_pkg, []),
                *py_info.get("dev_dep_sources", {}).get(norm_pkg, []),
            ]
        )
        if not py_sources:
            py_sources = [("", spec_str)]

        py_locks_by_dir = py_info.get("locks_by_dir", {})
        selected_py: list[str] = []
        for m_dir, m_spec in py_sources:
            ok_ver, exact_pin = python_spec_satisfies_min(m_spec, reg_min_ver)
            if not ok_ver:
                return (
                    False,
                    f"Python manifest version specifier {m_spec!r} for {pkg} does not satisfy minimum {reg_min_ver}",
                )
            app_py_locks = _resolve_nearest_ancestor_locks(m_dir, py_locks_by_dir)
            if app_py_locks or (
                role == "runtime" and bool(py_info.get("lock_present"))
            ):
                locks_to_check = app_py_locks or [
                    ("Python lockfile", py_info.get("lock_versions", {}))
                ]
                for l_rel, l_map in locks_to_check:
                    locked_py = l_map.get(norm_pkg, set())
                    if not locked_py:
                        return False, f"{l_rel} has no resolved entry for {pkg}"
                    clauses = [
                        c.strip()
                        for c in m_spec.split(";", 1)[0].split(",")
                        if c.strip() and m_spec != "any"
                    ]
                    compat_py = [
                        v
                        for v in sorted(locked_py)
                        if (pv := parse_full_semver(v)) is not None
                        and all(_py_single_pred_matches(c, pv) for c in clauses)
                    ]
                    if not compat_py:
                        return (
                            False,
                            f"{l_rel} versions {sorted(locked_py)} for {pkg} do not satisfy {m_spec!r}",
                        )
                    if reg_min_ver and not all(
                        version_satisfies_min(v, reg_min_ver) for v in compat_py
                    ):
                        return (
                            False,
                            f"{l_rel} version {compat_py} for {pkg} is older than required {reg_min_ver}",
                        )
                    if declared_version and not any(
                        declared_version_matches_actual(declared_version, sv)
                        for sv in compat_py
                    ):
                        return (
                            False,
                            f"declared provider.version {declared_version!r} does not match {l_rel} resolved version {compat_py}",
                        )
                    selected_py.extend(compat_py)
            elif declared_version:
                if exact_pin is None:
                    return (
                        False,
                        f"declared provider.version {declared_version!r} requires a Python lockfile or exact '==X.Y.Z' pin (found {m_spec!r})",
                    )
                if not declared_version_matches_actual(declared_version, exact_pin):
                    return (
                        False,
                        f"declared provider.version {declared_version!r} does not match pinned Python version {exact_pin!r}",
                    )
                selected_py.append(exact_pin)

        if declared_version and not any(
            declared_version_matches_actual(declared_version, sv) for sv in selected_py
        ):
            return (
                False,
                f"declared provider.version {declared_version!r} does not match selected Python version {selected_py}",
            )
        mod_ident = norm_pkg.replace("-", "_")
        allowed_py_imports = (
            py_info["runtime_imports"]
            if role == "runtime"
            else (py_info["runtime_imports"] | py_info["test_imports"])
        )
        if mod_ident not in allowed_py_imports:
            return (
                False,
                f"Python manifest declares {pkg}, but no {role} Python module imports {mod_ident}",
            )
        return True, f"satisfied by {pkg} ({spec_str})"

    if tree == "typescript":
        if ts_info.get("lock_error"):
            return False, str(ts_info["lock_error"])
        if declared_package and declared_package != pkg:
            return (
                False,
                f"declared TypeScript package {declared_package!r} does not match registry package {pkg!r}",
            )
        if not ts_info["present"]:
            return False, "package.json is missing"
        ov_ts = ts_info.get("overridden_packages", set())
        if pkg in ov_ts or "*" in ov_ts:
            return (
                False,
                f"TypeScript/npm configuration or overrides redirects required provider package {pkg} (declare a reviewed exception instead)",
            )
        consuming_pkgs = [
            pm
            for pm in ts_info.get("packages", [])
            if pkg
            in (
                pm["runtime_deps"]
                if role == "runtime"
                else {**pm["dev_deps"], **pm["runtime_deps"]}
            )
        ]
        if not consuming_pkgs:
            return False, f"package.json does not declare {role} dependency {pkg}"

        ts_lock_dirs = ts_info.get("lock_dirs", set())
        selected_ts: list[str] = []
        selected_lock_keys: list[str] = []
        last_spec_str = ""
        for pm in consuming_pkgs:
            p_deps = (
                pm["runtime_deps"]
                if role == "runtime"
                else {**pm["dev_deps"], **pm["runtime_deps"]}
            )
            spec_str = p_deps[pkg]
            last_spec_str = spec_str
            ok_ver, exact_pin = ts_spec_satisfies_min(spec_str, reg_min_ver)
            if not ok_ver:
                return (
                    False,
                    f"package.json version specifier {spec_str!r} for {pkg} does not satisfy minimum {reg_min_ver}",
                )
            pm_has_lock = _ts_dir_has_ancestor_lock(pm["rel_dir"], ts_lock_dirs) or (
                role == "runtime" and bool(ts_info.get("lock_present"))
            )
            if pm_has_lock:
                resolved_v, resolved_k = resolve_npm_locked_entry(
                    ts_info["lock_packages"], pm["rel_dir"], pkg
                )
                if resolved_v is None or resolved_k is None:
                    return (
                        False,
                        f"package-lock.json has no direct/ancestor resolved entry for {pkg}",
                    )
                if resolved_v == "link":
                    return (
                        False,
                        f"package-lock.json links required provider package {pkg} from a local workspace/file target",
                    )
                if not ts_spec_matches_version(spec_str, resolved_v):
                    return (
                        False,
                        f"package-lock.json version {resolved_v!r} for {pkg} does not satisfy package.json specifier {spec_str!r}",
                    )
                if reg_min_ver and not version_satisfies_min(resolved_v, reg_min_ver):
                    return (
                        False,
                        f"package-lock.json version {resolved_v!r} for {pkg} is older than required {reg_min_ver}",
                    )
                selected_ts.append(resolved_v)
                selected_lock_keys.append(resolved_k)
            elif declared_version:
                if exact_pin is None:
                    return (
                        False,
                        f"declared provider.version {declared_version!r} requires package-lock.json or an exact version pin (found range {spec_str!r})",
                    )
                selected_ts.append(exact_pin)

        if declared_version and not all(
            declared_version_matches_actual(declared_version, sv) for sv in selected_ts
        ):
            return (
                False,
                f"declared provider.version {declared_version!r} does not match selected TypeScript version {selected_ts}",
            )
        ts_non_reg = ts_info.get("lock_non_registry_keys", set())
        if any(lk in ts_non_reg for lk in selected_lock_keys) or any(
            lk == f"node_modules/{pkg}" or lk.endswith(f"/node_modules/{pkg}")
            for lk in ts_non_reg
        ):
            return (
                False,
                f"package-lock.json resolves required provider package {pkg} from a non-npmjs or missing resolved tarball URL (declare a reviewed exception instead)",
            )
        allowed_ts_imports = (
            ts_info["runtime_imports"]
            if role == "runtime"
            else (ts_info["runtime_imports"] | ts_info["test_imports"])
        )
        if not any(
            imp == pkg or imp.startswith(pkg + "/") for imp in allowed_ts_imports
        ):
            return (
                False,
                f"package.json declares {pkg}, but no {role} TypeScript/JS module imports {pkg}",
            )
        return True, f"satisfied by {pkg} ({last_spec_str})"

    if tree == "cli":
        if declared_package and declared_package != pkg:
            return (
                False,
                f"declared CLI package {declared_package!r} does not match registry CLI binary {pkg!r}",
            )
        if (
            declared_version
            and reg_min_ver
            and not version_satisfies_min(declared_version, reg_min_ver)
        ):
            return (
                False,
                f"declared CLI version {declared_version!r} for {pkg} is older than registry minimum {reg_min_ver}",
            )
        surfaces = cli_info.get("surfaces", {})
        yaml_docs = cli_info.get("yaml_docs", {})
        upper_key = pkg.upper().replace("-", "_") + "_VERSION"
        matched_surfaces: list[str] = []
        surface_pins: list[tuple[str, str]] = []
        for rel, raw_txt in surfaces.items():
            used, pins = cli_surface_check_binary(rel, raw_txt, pkg)
            if used:
                matched_surfaces.append(rel)
                for pv in pins:
                    surface_pins.append((rel, pv))
        for rel, ydoc in yaml_docs.items():
            low_rel = rel.lower()
            if low_rel.startswith(".goneat/tools"):
                used_y, pins_y = _goneat_tools_doc_mentions_pkg(ydoc, pkg)
            elif low_rel.startswith(".github/workflows/"):
                run_scripts, pins_y = _collect_workflow_run_scripts_and_pins(
                    ydoc, upper_key
                )
                used_y = any(_shell_text_invokes_binary(sc, pkg) for sc in run_scripts)
            else:
                used_y, pins_y = False, []
            if used_y:
                matched_surfaces.append(rel)
                for pv in pins_y:
                    surface_pins.append((rel, pv))
        if not matched_surfaces:
            if cli_info.get("workflow_not_evaluated"):
                return (
                    False,
                    f"workflow YAML tool-use for CLI binary {pkg!r} was not evaluated (no external qualified YAML loader available)",
                )
            return (
                False,
                f"no non-comment repository automation/tool surface invokes or pins CLI binary {pkg!r}",
            )
        for rel, pv in surface_pins:
            if reg_min_ver and not version_satisfies_min(pv, reg_min_ver):
                return (
                    False,
                    f"{rel} pins {pkg} version {pv!r}, which is older than registry minimum {reg_min_ver}",
                )
            if declared_version and not declared_version_matches_actual(
                declared_version, pv
            ):
                return (
                    False,
                    f"{rel} pins {pkg} version {pv!r}, disagreeing with declared provider.version {declared_version!r}",
                )
        return True, f"satisfied by CLI {pkg} in {matched_surfaces[0]}"

    return False, f"unsupported language tree {tree}"


def any_sibling_prim_in_manifests(
    repo_slug: str,
    registry: dict[str, Any],
    go_info: dict[str, Any],
    rust_info: dict[str, Any],
    py_info: dict[str, Any],
    ts_info: dict[str, Any],
) -> list[str]:
    prim_repos = {
        e["provider"]["repo"]
        for e in registry["entries"]
        if e["provider"]["class"] == "prims" and e["provider"]["repo"] != repo_slug
    }
    found: set[str] = set()
    for mod in go_info["requires"]:
        for prepo in prim_repos:
            if mod == f"github.com/{prepo}" or mod.startswith(f"github.com/{prepo}/"):
                found.add(prepo)
        parts = mod.split("/")
        if len(parts) >= 3 and parts[0] == "github.com" and parts[2].endswith("prims"):
            slug = f"{parts[1]}/{parts[2]}"
            if slug != repo_slug:
                found.add(slug)

    all_rust_deps = set(rust_info["member_deps"]) | set(rust_info["workspace_deps"])
    for dep in all_rust_deps:
        for e in registry["entries"]:
            prepo = e["provider"]["repo"]
            if prepo == repo_slug or e["provider"]["class"] != "prims":
                continue
            for impl in e["implementations"]:
                if impl["language"] == "rust" and dep == impl["package"]:
                    found.add(prepo)
        stem = dep.split("-", 1)[0]
        if stem.endswith("prims") and not repo_slug.endswith(f"/{stem}"):
            found.add(stem)

    for dep in py_info["deps"]:
        if dep.endswith("prims") and not repo_slug.endswith(f"/{dep}"):
            found.add(dep)
    for dep in ts_info["deps"]:
        bare = dep.split("/")[-1]
        if bare.endswith("prims") and not repo_slug.endswith(f"/{bare}"):
            found.add(dep)
    return sorted(found)


def validate_capabilities_block(
    repo_dir: Path,
    cap_block: Any,
    registry: dict[str, Any],
    go_info: dict[str, Any],
    go_imports: dict[str, set[str]],
    rust_info: dict[str, Any],
    py_info: dict[str, Any],
    ts_info: dict[str, Any],
    cli_info: dict[str, Any],
    findings: list[dict[str, Any]],
) -> tuple[dict[tuple[str, str], list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    """Validate .fulmen/repo.yaml capabilities against repo-capabilities.schema.json and manifests."""
    valid_exceptions_by_cap_tree: dict[tuple[str, str], list[dict[str, Any]]] = {}
    valid_contract_pins: dict[str, dict[str, Any]] = {}

    if not isinstance(cap_block, dict):
        findings.append(
            {
                "rule": "R3",
                "severity": "blocking",
                "summary": ".fulmen/repo.yaml capabilities block must be an object",
            }
        )
        return valid_exceptions_by_cap_tree, valid_contract_pins

    extra_top = set(cap_block.keys()) - {"choices", "contract_pins"}
    if extra_top:
        findings.append(
            {
                "rule": "R3",
                "severity": "blocking",
                "summary": f".fulmen/repo.yaml capabilities block contains unknown properties: {sorted(extra_top)}",
            }
        )

    choices = cap_block.get("choices")
    if not isinstance(choices, list):
        findings.append(
            {
                "rule": "R3",
                "severity": "blocking",
                "summary": ".fulmen/repo.yaml capabilities.choices is required and must be a list",
            }
        )
        choices = []

    seen_keys: set[tuple[str, str, str]] = set()
    for idx, ch in enumerate(choices):
        if not isinstance(ch, dict):
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "summary": f"capabilities.choices[{idx}] must be an object",
                }
            )
            continue

        choice_ok = True
        extra_ch = set(ch.keys()) - {"id", "tree", "role", "provider", "exception"}
        if extra_ch:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "summary": f"capabilities.choices[{idx}] has unknown properties: {sorted(extra_ch)}",
                }
            )
            choice_ok = False

        cid = ch.get("id")
        tree = ch.get("tree")
        role = ch.get("role")
        if not isinstance(cid, str) or not CAP_ID_RE.match(cid) or len(cid) > 96:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "summary": f"capabilities.choices[{idx}].id {cid!r} is missing or violates capability_id format",
                }
            )
            choice_ok = False
            cid = str(cid or "")
        if not isinstance(tree, str) or tree not in VALID_TREES:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "capability": cid,
                    "summary": f"capabilities.choices[{idx}].tree {tree!r} must be one of {sorted(VALID_TREES)}",
                }
            )
            choice_ok = False
            tree = str(tree or "")
        if not isinstance(role, str) or role not in VALID_ROLES:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "capability": cid,
                    "tree": tree,
                    "summary": f"capabilities.choices[{idx}].role {role!r} must be one of {sorted(VALID_ROLES)}",
                }
            )
            choice_ok = False
            role = str(role or "")

        key = (cid, tree, role)
        if choice_ok and key in seen_keys:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "capability": cid,
                    "tree": tree,
                    "summary": f"duplicate capabilities.choices entry for ({cid}, {tree}, {role})",
                }
            )
            choice_ok = False
        seen_keys.add(key)

        has_prov = "provider" in ch
        has_exc = "exception" in ch
        if has_prov == has_exc:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "capability": cid,
                    "tree": tree,
                    "summary": f"choice #{idx} ({cid}, {tree}, {role}) must specify exactly one of provider or exception",
                }
            )
            continue

        if cid and cid not in registry["entries_by_id"]:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "capability": cid,
                    "tree": tree,
                    "summary": f"declared capability {cid!r} is not in the capability registry",
                }
            )
            choice_ok = False

        if has_prov:
            prov = ch.get("provider")
            if not isinstance(prov, dict):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} provider must be an object",
                    }
                )
                continue
            extra_p = set(prov.keys()) - {"repo", "package", "version"}
            if extra_p:
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} provider has unknown properties: {sorted(extra_p)}",
                    }
                )
                choice_ok = False
            prepo = prov.get("repo")
            pver = prov.get("version")
            has_ppkg = "package" in prov
            ppkg = prov.get("package")
            if (
                not isinstance(prepo, str)
                or not REPO_SLUG_RE.match(prepo)
                or len(prepo) > 96
            ):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} provider.repo {prepo!r} is missing or invalid",
                    }
                )
                choice_ok = False
            if (
                not isinstance(pver, str)
                or not PROV_VER_RE.match(pver)
                or len(pver) > 64
            ):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} provider.version {pver!r} is missing or invalid",
                    }
                )
                choice_ok = False
            if has_ppkg and (
                not isinstance(ppkg, str) or not ppkg.strip() or len(ppkg) > 160
            ):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} provider.package must be a non-empty string when present",
                    }
                )
                choice_ok = False

            if choice_ok and cid in registry["entries_by_id"]:
                entry = registry["entries_by_id"][cid]
                if prepo != entry["provider"]["repo"]:
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "capability": cid,
                            "tree": tree,
                            "summary": f"declared provider repo {prepo!r} disagrees with registry provider {entry['provider']['repo']!r}",
                        }
                    )
                ok, detail = check_tree_provider_satisfaction(
                    tree,
                    entry,
                    go_info,
                    go_imports,
                    rust_info,
                    py_info,
                    ts_info,
                    cli_info,
                    role=role,
                    declared_package=ppkg
                    if has_ppkg and isinstance(ppkg, str)
                    else None,
                    declared_version=pver if isinstance(pver, str) else None,
                )
                if not ok:
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "capability": cid,
                            "tree": tree,
                            "summary": f"declared provider for ({cid}, {tree}, {role}) does not match manifests/usage: {detail}",
                        }
                    )

        elif has_exc:
            exc = ch.get("exception")
            if not isinstance(exc, dict):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} exception must be an object",
                    }
                )
                continue
            extra_e = set(exc.keys()) - {"kind", "record", "reason"}
            if extra_e:
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"choice #{idx} exception has unknown properties: {sorted(extra_e)}",
                    }
                )
                choice_ok = False
            ekind = exc.get("kind")
            if not isinstance(ekind, str) or ekind not in VALID_EXCEPTION_KINDS:
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"declared exception.kind {ekind!r} for ({cid}, {tree}, {role}) must be one of {sorted(VALID_EXCEPTION_KINDS)}",
                    }
                )
                choice_ok = False
            rec = exc.get("record")
            if (
                not isinstance(rec, str)
                or len(rec) > 160
                or not is_safe_repo_record_file(repo_dir, rec)
            ):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"declared exception record {rec!r} for ({cid}, {tree}, {role}) does not exist as an in-repository Markdown file",
                    }
                )
                choice_ok = False
            reason = exc.get("reason")
            if (
                not isinstance(reason, str)
                or len(reason) < 12
                or len(reason.strip()) < 12
                or len(reason) > 320
            ):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "capability": cid,
                        "tree": tree,
                        "summary": f"declared exception for ({cid}, {tree}, {role}) requires a 12..320 character reason",
                    }
                )
                choice_ok = False

            if choice_ok:
                valid_exceptions_by_cap_tree.setdefault((cid, tree), []).append(ch)

    if "contract_pins" in cap_block:
        cpins = cap_block["contract_pins"]
        if not isinstance(cpins, list):
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "summary": ".fulmen/repo.yaml capabilities.contract_pins must be a list when present",
                }
            )
        else:
            for idx, pin_decl in enumerate(cpins):
                if not isinstance(pin_decl, dict):
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "summary": f"capabilities.contract_pins[{idx}] must be an object",
                        }
                    )
                    continue
                pin_ok = True
                extra_cp = set(pin_decl.keys()) - {
                    "contract",
                    "role",
                    "record",
                    "reason",
                }
                if extra_cp:
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "summary": f"capabilities.contract_pins[{idx}] has unknown properties: {sorted(extra_cp)}",
                        }
                    )
                    pin_ok = False
                cname = pin_decl.get("contract")
                crole = pin_decl.get("role")
                creason = pin_decl.get("reason")
                has_crec = "record" in pin_decl
                crec = pin_decl.get("record")
                if (
                    not isinstance(cname, str)
                    or not CONTRACT_ID_RE.match(cname)
                    or len(cname) > 96
                ):
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "summary": f"capabilities.contract_pins[{idx}].contract {cname!r} is invalid",
                        }
                    )
                    pin_ok = False
                    cname = str(cname or "")
                if not isinstance(crole, str) or crole not in VALID_PIN_ROLES:
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "contract": cname,
                            "summary": f"capabilities.contract_pins[{idx}].role {crole!r} must be one of {sorted(VALID_PIN_ROLES)}",
                        }
                    )
                    pin_ok = False
                if (
                    not isinstance(creason, str)
                    or len(creason) < 12
                    or len(creason.strip()) < 12
                    or len(creason) > 320
                ):
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "contract": cname,
                            "summary": f"contract_pins declaration for {cname} requires a 12..320 character reason",
                        }
                    )
                    pin_ok = False
                if has_crec and (
                    not isinstance(crec, str)
                    or len(crec) > 160
                    or not is_safe_repo_record_file(repo_dir, crec)
                ):
                    findings.append(
                        {
                            "rule": "R3",
                            "severity": "blocking",
                            "contract": cname,
                            "summary": f"contract_pins record {crec!r} for {cname} must be an existing in-repository Markdown file string",
                        }
                    )
                    pin_ok = False
                if pin_ok:
                    valid_contract_pins[cname] = pin_decl

    return valid_exceptions_by_cap_tree, valid_contract_pins


def check_repository(
    repo_dir: Path,
    registry: dict[str, Any],
    yaml_cmd: list[str] | None,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    advisories: list[dict[str, Any]] = []
    symlink_errors: list[str] = []

    repo_yaml_path = repo_dir / ".fulmen/repo.yaml"
    repo_decl: dict[str, Any] | None = None
    if os.path.lexists(repo_yaml_path):
        if not is_in_repo_regular_file(repo_dir, repo_yaml_path):
            symlink_errors.append(
                ".fulmen/repo.yaml must be an in-repository regular file (symlinks are refused)"
            )
        else:
            raw_repo_yaml = _read_text_bom_aware(
                repo_yaml_path, ".fulmen/repo.yaml", symlink_errors
            )
            if raw_repo_yaml is not None:
                loaded = load_structured_file(repo_yaml_path, yaml_cmd)
                if isinstance(loaded, dict):
                    repo_decl = loaded
                else:
                    symlink_errors.append(
                        ".fulmen/repo.yaml root document must be a mapping/object"
                    )

    go_info = parse_go_mod(repo_dir, symlink_errors)
    go_imports = (
        scan_go_imports(repo_dir)
        if go_info["present"]
        else {"runtime": set(), "test": set()}
    )
    rust_info = parse_rust_tree(repo_dir, symlink_errors)
    py_info = parse_python_tree(repo_dir, symlink_errors)
    ts_info = parse_ts_tree(repo_dir, symlink_errors, yaml_cmd)
    cli_info = parse_cli_tree(repo_dir, symlink_errors, yaml_cmd)

    known_contracts = set(registry["contract_requirements"].keys())
    pinned_contracts = discover_pinned_contracts(
        repo_dir, repo_decl, known_contracts, symlink_errors
    )

    for s_err in symlink_errors:
        findings.append({"rule": "R3", "severity": "blocking", "summary": s_err})

    repo_slug = infer_repo_slug(repo_dir, go_info, rust_info, registry)
    active_trees, raw_skipped_present, bootstrap_skipped = determine_active_trees(
        repo_decl, go_info, rust_info, py_info, ts_info
    )

    if raw_skipped_present and isinstance(repo_decl, dict):
        pstatus = str(repo_decl.get("profile_status", "")).strip().lower()
        bindings_obj = repo_decl.get("bindings")
        for stree in raw_skipped_present:
            bval = (
                bindings_obj.get(stree) if isinstance(bindings_obj, dict) else "planned"
            )
            if pstatus == "locked" and stree in ("go", "rust"):
                findings.append(
                    {
                        "rule": "R3",
                        "severity": "blocking",
                        "tree": stree,
                        "summary": f".fulmen/repo.yaml has profile_status: locked, so physically present {stree} tree cannot be marked bindings.{stree}: {bval}",
                    }
                )
            elif stree in bootstrap_skipped:
                advisories.append(
                    {
                        "rule": "R4",
                        "severity": "advisory",
                        "capability": "repo-declaration/tree-status",
                        "files": [".fulmen/repo.yaml"],
                        "summary": f"{stree} package manifest is present on disk while bindings.{stree} is {bval!r}; tree skipped during bootstrap",
                    }
                )

    valid_exceptions_by_cap_tree: dict[tuple[str, str], list[dict[str, Any]]] = {}
    valid_contract_pins: dict[str, dict[str, Any]] = {}

    if isinstance(repo_decl, dict) and "capabilities" in repo_decl:
        valid_exceptions_by_cap_tree, valid_contract_pins = validate_capabilities_block(
            repo_dir,
            repo_decl["capabilities"],
            registry,
            go_info,
            go_imports,
            rust_info,
            py_info,
            ts_info,
            cli_info,
            findings,
        )

    # R3: leaf consistency in .fulmen/repo.yaml
    if isinstance(repo_decl, dict) and isinstance(repo_decl.get("leaf"), bool):
        sibling_prims = any_sibling_prim_in_manifests(
            repo_slug, registry, go_info, rust_info, py_info, ts_info
        )
        if repo_decl["leaf"] is False and not sibling_prims:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "summary": ".fulmen/repo.yaml declares leaf: false, but no sibling prim dependency appears in any package manifest",
                }
            )
        elif repo_decl["leaf"] is True and sibling_prims:
            findings.append(
                {
                    "rule": "R3",
                    "severity": "blocking",
                    "summary": f".fulmen/repo.yaml declares leaf: true, but manifests depend on sibling prims: {sibling_prims}",
                }
            )

    # R1: Contract-derived capability obligations (default role = implementer, even with no declaration).
    for contract_id in sorted(pinned_contracts):
        pin_role_entry = valid_contract_pins.get(contract_id)
        if pin_role_entry and pin_role_entry.get("role") == "fixtures_only":
            continue

        req_caps = registry["contract_requirements"].get(contract_id, [])
        for cid in req_caps:
            entry = registry["entries_by_id"].get(cid)
            if entry is None:
                continue
            if repo_slug == entry["provider"]["repo"]:
                continue

            trees_to_check = active_trees or ["repo"]
            for tree in trees_to_check:
                if tree == "repo":
                    findings.append(
                        {
                            "rule": "R1",
                            "severity": "blocking",
                            "contract": contract_id,
                            "capability": cid,
                            "tree": tree,
                            "summary": f"pinned contract {contract_id} requires {cid} ({entry['provider']['repo']}), but no active language tree or valid exception satisfies it",
                        }
                    )
                    continue

                tree_excs = valid_exceptions_by_cap_tree.get((cid, tree), [])
                if any(ch.get("role") == "runtime" for ch in tree_excs):
                    continue

                ok, detail = check_tree_provider_satisfaction(
                    tree,
                    entry,
                    go_info,
                    go_imports,
                    rust_info,
                    py_info,
                    ts_info,
                    cli_info,
                    role="runtime",
                )
                if not ok:
                    findings.append(
                        {
                            "rule": "R1",
                            "severity": "blocking",
                            "contract": contract_id,
                            "capability": cid,
                            "tree": tree,
                            "summary": f"pinned contract {contract_id} requires {cid} ({entry['provider']['repo']}) in {tree} tree: {detail}",
                        }
                    )

    # R2: Replaced third-party packages in manifests (waiver role must match dependency scope).
    for entry in registry["entries"]:
        cid = entry["id"]
        if repo_slug == entry["provider"]["repo"]:
            continue
        for rep in entry.get("replaces", []):
            eco = rep["ecosystem"]
            rname = rep["name"]
            eco_tree = {
                "cargo": "rust",
                "go": "go",
                "npm": "typescript",
                "pypi": "python",
            }[eco]
            in_runtime = False
            in_dev_only = False
            if eco == "cargo":
                if rname in rust_info["runtime_member_deps"] or (
                    rname in rust_info["workspace_deps"]
                    and rname not in rust_info["dev_member_deps"]
                ):
                    in_runtime = True
                elif rname in rust_info["dev_member_deps"]:
                    in_dev_only = True
            elif eco == "go":
                if any(
                    m == rname or m.startswith(rname + "/") for m in go_info["requires"]
                ):
                    used_rt = any(
                        imp == rname or imp.startswith(rname + "/")
                        for imp in go_imports["runtime"]
                    )
                    used_test = any(
                        imp == rname or imp.startswith(rname + "/")
                        for imp in go_imports["test"]
                    )
                    if used_test and not used_rt:
                        in_dev_only = True
                    else:
                        in_runtime = True
            elif eco == "npm":
                if rname in ts_info["runtime_deps"]:
                    in_runtime = True
                elif rname in ts_info["dev_deps"]:
                    in_dev_only = True
            elif eco == "pypi":
                low_r = rname.lower()
                if low_r in py_info["runtime_deps"] or low_r in py_info.get(
                    "runtime_extra_deps", {}
                ):
                    in_runtime = True
                elif low_r in py_info.get("dev_optional_deps", {}):
                    in_dev_only = True

            if in_runtime or in_dev_only:
                tree_excs = valid_exceptions_by_cap_tree.get((cid, eco_tree), [])
                if in_runtime:
                    covered = any(ch.get("role") == "runtime" for ch in tree_excs)
                else:
                    covered = any(
                        ch.get("role") in ("runtime", "test", "tool")
                        for ch in tree_excs
                    )
                if not covered:
                    scope_label = "runtime" if in_runtime else "dev/test"
                    findings.append(
                        {
                            "rule": "R2",
                            "severity": "blocking",
                            "capability": cid,
                            "tree": eco_tree,
                            "package": rname,
                            "summary": f"{eco} manifest depends on {rname} ({scope_label} scope), which is replaced by {entry['provider']['repo']} ({cid})",
                        }
                    )

    # R4: Advisory source signal scan when provider is absent and no valid exception covers the capability.
    source_exts = {".go", ".rs", ".py", ".ts", ".mts"}
    candidate_source_files: list[tuple[str, str]] | None = None
    for entry in registry["entries"]:
        cid = entry["id"]
        if repo_slug == entry["provider"]["repo"]:
            continue
        refs = entry.get("signals", {}).get("references", [])
        idents = entry.get("signals", {}).get("identifiers", [])
        if not refs and not idents:
            continue

        if active_trees and all(
            check_tree_provider_satisfaction(
                t,
                entry,
                go_info,
                go_imports,
                rust_info,
                py_info,
                ts_info,
                cli_info,
                role="runtime",
            )[0]
            or any(
                ch.get("role") == "runtime"
                for ch in valid_exceptions_by_cap_tree.get((cid, t), [])
            )
            for t in active_trees
        ):
            continue

        if candidate_source_files is None:
            candidate_source_files = []
            for sfile in iter_repo_files(
                repo_dir,
                suffixes=source_exts,
                extra_skip_dirs=frozenset({"docs", "testdata", "conformance"}),
            ):
                rel = sfile.relative_to(repo_dir).as_posix()
                candidate_source_files.append(
                    (rel, sfile.read_text(encoding="utf-8", errors="replace"))
                )

        matched_files: list[str] = []
        ident_patterns = [re.compile(rf"\b{re.escape(ident)}\b") for ident in idents]
        for rel, content in candidate_source_files:
            if any(r in content for r in refs) or any(
                pat.search(content) for pat in ident_patterns
            ):
                matched_files.append(rel)
                if len(matched_files) >= 3:
                    break
        if matched_files:
            advisories.append(
                {
                    "rule": "R4",
                    "severity": "advisory",
                    "capability": cid,
                    "files": matched_files,
                    "summary": f"source references signals for {cid} ({entry['provider']['repo']}) without provider or declared exception: declare it or depend on {entry['provider']['repo']}",
                }
            )

    return {
        "repo": str(repo_dir),
        "repo_slug": repo_slug,
        "active_trees": active_trees,
        "pinned_contracts": sorted(pinned_contracts),
        "passed": len(findings) == 0,
        "blocking_count": len(findings),
        "advisory_count": len(advisories),
        "findings": findings,
        "advisories": advisories,
    }


def query_registry(registry: dict[str, Any], needle: str) -> list[dict[str, Any]]:
    q = needle.strip().lower()
    matches = []
    for e in registry["entries"]:
        if not q:
            matches.append(e)
            continue
        haystack = " ".join(
            [
                e["id"],
                e["summary"],
                e["provider"]["repo"],
                *e.get("aliases", []),
                *e.get("standards", []),
                *(r["name"] for r in e.get("replaces", [])),
            ]
        ).lower()
        if q in haystack:
            matches.append(e)
    return matches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--registry",
        default=str(DEFAULT_REGISTRY),
        help="Path to foundation capability registry YAML/JSON",
    )
    parser.add_argument(
        "--overlay",
        action="append",
        default=[],
        help="Repeatable path to additive private overlay registry YAML/JSON",
    )
    parser.add_argument(
        "--yaml-cmd",
        default=None,
        help="External YAML-to-JSON command (default: auto-detect yamlprims or yq; pass 'none' to forbid YAML conversion)",
    )
    parser.add_argument("--repo", help="Target repository directory to audit")
    parser.add_argument(
        "--query", help="Search capabilities by keyword, standard, or alias"
    )
    parser.add_argument(
        "--list", action="store_true", help="List all registered capabilities"
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    modes = int(bool(args.repo)) + int(args.query is not None) + int(bool(args.list))
    if modes != 1:
        sys.stderr.write(
            "capability-check: specify exactly one of --repo, --query, or --list\n"
        )
        return EXIT_USAGE_OR_TOOL

    yaml_cmd = resolve_yaml_command(args.yaml_cmd)
    try:
        base_reg = load_structured_file(Path(args.registry), yaml_cmd)
        overlay_regs = [load_structured_file(Path(p), yaml_cmd) for p in args.overlay]
        merged = merge_registries(base_reg, overlay_regs)
    except Exception as exc:
        sys.stderr.write(f"capability-check: registry load error: {exc}\n")
        return EXIT_USAGE_OR_TOOL

    if args.list or args.query is not None:
        results = query_registry(merged, "" if args.list else args.query)
        if args.format == "json":
            sys.stdout.write(json.dumps({"matches": results}, indent=2) + "\n")
        else:
            for e in results:
                langs = ", ".join(
                    f"{i['language']}:{i['availability']}({i['package']})"
                    for i in e["implementations"]
                )
                sys.stdout.write(
                    f"{e['id']} -> {e['provider']['repo']} [{langs}]\n"
                    f"  guardrail: {e['do_not_reinvent']}\n"
                )
        return EXIT_OK

    repo_path = Path(args.repo).resolve()
    if not repo_path.is_dir():
        sys.stderr.write(f"capability-check: repo directory not found: {repo_path}\n")
        return EXIT_USAGE_OR_TOOL

    try:
        report = check_repository(repo_path, merged, yaml_cmd)
    except Exception as exc:
        sys.stderr.write(f"capability-check: check error on {repo_path}: {exc}\n")
        return EXIT_USAGE_OR_TOOL

    if args.format == "json":
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
    else:
        status = "PASS" if report["passed"] else "FAIL"
        sys.stdout.write(
            f"[{status}] {report['repo_slug']} (trees={report['active_trees']}, "
            f"contracts={report['pinned_contracts']}, "
            f"blocking={report['blocking_count']}, advisory={report['advisory_count']})\n"
        )
        for f in report["findings"]:
            sys.stdout.write(f"  [BLOCKING {f['rule']}] {f['summary']}\n")
        for a in report["advisories"]:
            sys.stdout.write(
                f"  [ADVISORY {a['rule']}] {a['summary']} ({a['files']})\n"
            )

    return EXIT_OK if report["passed"] else EXIT_FINDINGS


if __name__ == "__main__":
    sys.exit(main())

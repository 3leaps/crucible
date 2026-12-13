#!/usr/bin/env python3
"""Validate org-roster/v0 schemas, examples, structural rejects, and semantic controls."""

from __future__ import annotations

import copy
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = REPO_ROOT / "schemas/org-roster/v0"

RECORD_SCHEMA_MAP = {
    "party": "party.schema.json",
    "unit": "unit.schema.json",
    "membership": "membership.schema.json",
    "reporting-line": "reporting-line.schema.json",
    "availability": "availability.schema.json",
}


class SemanticError(ValueError):
    """Raised when a roster snapshot violates a consumer-enforced invariant."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def require(condition: bool, code: str, detail: str) -> None:
    if not condition:
        raise SemanticError(code, detail)


def parse_instant(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


def window_active(window: dict, at: datetime) -> bool:
    start = parse_instant(window["from"])
    if at < start:
        return False
    if "until" in window:
        end = parse_instant(window["until"])
        if at >= end:
            return False
    return True


def run_goneat(args: list[str]) -> subprocess.CompletedProcess[str]:
    goneat = shutil.which("goneat")
    if not goneat:
        raise RuntimeError("goneat is required on PATH")
    return subprocess.run(
        [goneat, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def validate_data(
    schema_path: Path, data_path: Path
) -> subprocess.CompletedProcess[str]:
    return run_goneat(
        [
            "validate",
            "data",
            "--schema-file",
            str(schema_path),
            "--data",
            str(data_path),
            "--ref-dir",
            str(BASE),
            "--schema-resolution",
            "id-strict",
        ]
    )


def resolve_effective_agent_approval(units: dict[str, dict], unit_id: str) -> str:
    """Resolve inherited agent_approval from unit_id up to the organisation root.

    Fails closed on dangling parent references, cycles, or descendants relaxing locked_off.
    An unset path resolves to default_off.
    """
    chain: list[dict] = []
    seen: set[str] = set()
    curr: str | None = unit_id
    while curr is not None:
        require(curr not in seen, "cyclic-parent-unit", f"cycle at {curr}")
        require(curr in units, "dangling-parent-unit", f"unknown unit {curr}")
        seen.add(curr)
        u = units[curr]
        chain.append(u)
        curr = u.get("parent_unit")

    # Walk top-down from root to unit_id.
    effective = "default_off"
    for node in reversed(chain):
        declared = node.get("agent_approval")
        if effective == "locked_off":
            if declared in ("allowed", "default_off"):
                raise SemanticError(
                    "relax-locked-off",
                    f"unit {node['unit_id']} declares {declared} under locked_off ancestor",
                )
            effective = "locked_off"
        elif declared is not None:
            effective = declared
    return effective


def check_agent_effective_approval(
    units: dict[str, dict],
    membership_unit_ids: list[str],
    governing_unit_id: str | None = None,
) -> str:
    """Most-restrictive agent_approval across all consulted units (memberships + governing unit)."""
    consulted = list(membership_unit_ids)
    if governing_unit_id is not None:
        consulted.append(governing_unit_id)
    if not consulted:
        return "default_off"
    effs = [resolve_effective_agent_approval(units, uid) for uid in consulted]
    if "locked_off" in effs:
        return "locked_off"
    if all(e == "allowed" for e in effs):
        return "allowed"
    return "default_off"


def validate_roster_semantics(snapshot: dict) -> None:
    """Check consumer-enforced invariants across a roster snapshot."""
    at = parse_instant(snapshot["as_of"])
    records = snapshot["records"]

    parties: dict[str, dict] = {}
    units: dict[str, dict] = {}
    memberships: list[dict] = []
    lines: list[dict] = []
    availabilities: list[dict] = []

    for rec in records:
        rtype = rec["record_type"]
        if rtype == "party":
            pid = rec["party_id"]
            require(pid not in parties, "duplicate-party-id", pid)
            parties[pid] = rec
        elif rtype == "unit":
            uid = rec["unit_id"]
            require(uid not in units, "duplicate-unit-id", uid)
            units[uid] = rec
        elif rtype == "membership":
            memberships.append(rec)
        elif rtype == "reporting-line":
            lines.append(rec)
        elif rtype == "availability":
            availabilities.append(rec)
        else:
            raise SemanticError("unknown-record-type", rtype)

    # 1. Exactly one declared organisation root (unit_kind == "organization" without parent_unit),
    # unit hierarchy, legal_entity refs, and locked_off inheritance.
    org_roots: list[str] = []
    for uid, u in units.items():
        if "parent_unit" not in u:
            require(
                u["unit_kind"] == "organization",
                "non-root-missing-parent",
                f"non-organization unit {uid} ({u['unit_kind']}) omits parent_unit",
            )
            org_roots.append(uid)
    require(
        len(org_roots) >= 1, "missing-org-root", "no parentless organization root unit"
    )
    require(
        len(org_roots) == 1,
        "multiple-org-roots",
        f"multiple parentless organization roots: {sorted(org_roots)}",
    )
    root_uid = org_roots[0]

    for uid, u in units.items():
        resolve_effective_agent_approval(units, uid)
        curr: str | None = uid
        while units[curr].get("parent_unit") is not None:
            curr = units[curr]["parent_unit"]
        require(
            curr == root_uid,
            "unrooted-unit",
            f"unit {uid} does not reach root {root_uid}",
        )
        if "legal_entity" in u:
            le_ref = u["legal_entity"]
            require(
                le_ref["kind"] == "legal_entity",
                "non-entity-unit-legal-entity",
                f"unit {uid} legal_entity has kind {le_ref['kind']}",
            )
            target = parties.get(le_ref["id"])
            require(
                target is not None and target["kind"] == "legal_entity",
                "unknown-legal-entity",
                f"unit {uid} legal_entity {le_ref['id']} not found",
            )

    # 2. Party references (accountable_party, operated_by).
    for pid, p in parties.items():
        if p["kind"] == "agent_seat":
            acc = p["accountable_party"]
            acc_target = parties.get(acc["id"])
            require(
                acc_target is not None and acc_target["kind"] == acc["kind"],
                "unknown-accountable-party",
                f"{pid} -> {acc['id']}",
            )
            op = p["operated_by"]
            if op["kind"] == "party":
                op_ref = op["party"]
                require(op_ref["id"] != pid, "operated-by-self", pid)
                op_target = parties.get(op_ref["id"])
                require(
                    op_target is not None and op_target["kind"] == op_ref["kind"],
                    "unknown-operated-by-party",
                    f"{pid} -> {op_ref['id']}",
                )
            else:
                require(
                    op["unit_id"] in units,
                    "unknown-operated-by-unit",
                    f"{pid} -> {op['unit_id']}",
                )

    # 3. Memberships: unique id, window ordering, party/unit refs, single active lead per unit at as_of.
    membership_ids: set[str] = set()
    active_leads: dict[str, str] = {}
    for m in memberships:
        mid = m["membership_id"]
        require(mid not in membership_ids, "duplicate-membership-id", mid)
        membership_ids.add(mid)
        w = m["effective"]
        if "until" in w:
            require(
                parse_instant(w["until"]) > parse_instant(w["from"]),
                "inverted-window",
                mid,
            )
        pref = m["party"]
        ptarget = parties.get(pref["id"])
        require(
            ptarget is not None and ptarget["kind"] == pref["kind"],
            "unknown-party-ref",
            f"{mid} -> {pref['id']}",
        )
        require(
            m["unit_id"] in units,
            "unknown-unit-ref",
            f"{mid} -> {m['unit_id']}",
        )
        if (
            m["status"] == "active"
            and ptarget["status"] == "active"
            and m["capacity"] == "lead"
            and window_active(w, at)
        ):
            uid = m["unit_id"]
            require(uid not in active_leads, "duplicate-unit-lead", uid)
            active_leads[uid] = pref["id"]

    # 4. Reporting lines: unique id, window ordering, refs, no self-supervision, acyclic primary forest.
    line_ids: set[str] = set()
    primary_parent: dict[str, str] = {}
    for ln in lines:
        lid = ln["line_id"]
        require(lid not in line_ids, "duplicate-line-id", lid)
        line_ids.add(lid)
        w = ln["effective"]
        if "until" in w:
            require(
                parse_instant(w["until"]) > parse_instant(w["from"]),
                "inverted-window",
                lid,
            )
        sub = ln["subordinate"]
        sup = ln["supervisor"]
        require(sub["id"] != sup["id"], "self-supervision", lid)
        for role_name, ref in (("subordinate", sub), ("supervisor", sup)):
            ptarget = parties.get(ref["id"])
            require(
                ptarget is not None and ptarget["kind"] == ref["kind"],
                "unknown-party-ref",
                f"{lid} {role_name} -> {ref['id']}",
            )
        if (
            ln["status"] == "active"
            and parties[sub["id"]]["status"] == "active"
            and parties[sup["id"]]["status"] == "active"
            and ln["line_kind"] == "primary"
            and window_active(w, at)
        ):
            require(
                sub["id"] not in primary_parent,
                "duplicate-primary-supervisor",
                sub["id"],
            )
            primary_parent[sub["id"]] = sup["id"]

    for start in primary_parent:
        seen: set[str] = set()
        curr: str | None = start
        while curr is not None:
            require(curr not in seen, "primary-reporting-cycle", curr)
            seen.add(curr)
            curr = primary_parent.get(curr)

    # Every active agent seat must have an in-force primary reporting line at as_of.
    for pid, p in parties.items():
        if p["kind"] == "agent_seat" and p["status"] == "active":
            require(
                pid in primary_parent,
                "active-agent-without-primary-line",
                pid,
            )

    # 5. Availability windows: unique id, window ordering, and party refs.
    window_ids: set[str] = set()
    for av in availabilities:
        wid = av["window_id"]
        require(wid not in window_ids, "duplicate-window-id", wid)
        window_ids.add(wid)
        w = av["window"]
        if "until" in w:
            require(
                parse_instant(w["until"]) > parse_instant(w["from"]),
                "inverted-window",
                av["window_id"],
            )
        for role_name in ("party", "declared_by"):
            ref = av[role_name]
            ptarget = parties.get(ref["id"])
            require(
                ptarget is not None and ptarget["kind"] == ref["kind"],
                "unknown-party-ref",
                f"{av['window_id']} {role_name} -> {ref['id']}",
            )


def expect_semantic_error(snapshot: dict, expected_code: str, label: str) -> None:
    try:
        validate_roster_semantics(snapshot)
    except SemanticError as exc:
        if exc.code != expected_code:
            raise AssertionError(
                f"{label}: expected {expected_code}, got {exc.code} ({exc})"
            ) from exc
        return
    raise AssertionError(f"{label}: expected {expected_code}, but snapshot passed")


def main() -> int:
    # 1. Manifest check
    manifest = json.loads((BASE / "contract.json").read_text(encoding="utf-8"))
    assert manifest["capability"] == "contract: org-roster/v0"
    assert manifest["status"] == "proposed"
    assert (BASE / manifest["entry_schema"]).is_file()
    for fname in manifest["object_schemas"].values():
        assert (BASE / fname).is_file(), f"missing schema {fname}"

    # 2. Validate all schemas as Draft 2020-12
    schema_files = sorted(BASE.glob("*.schema.json"))
    proc = run_goneat(
        [
            "schema",
            "validate-schema",
            "--schema-id",
            "json-schema-2020-12",
            *[str(p) for p in schema_files],
        ]
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        return 1

    # 3. Validate example snapshot (and every record inside it) under id-strict
    example_path = BASE / "examples/roster-snapshot.example.json"
    proc = validate_data(BASE / "roster-snapshot.schema.json", example_path)
    if proc.returncode != 0:
        sys.stderr.write(f"example failed validation:\n{proc.stdout}{proc.stderr}")
        return 1
    snapshot = json.loads(example_path.read_text(encoding="utf-8"))
    validate_roster_semantics(snapshot)

    # 4. Validate all structural rejects fail under goneat id-strict
    reject_count = 0
    for rtype, schema_name in RECORD_SCHEMA_MAP.items():
        reject_dir = BASE / "rejects" / rtype
        assert reject_dir.is_dir(), f"missing reject dir {reject_dir}"
        for reject_path in sorted(reject_dir.glob("*.json")):
            proc = validate_data(BASE / schema_name, reject_path)
            if proc.returncode == 0:
                raise AssertionError(f"reject unexpectedly passed: {reject_path}")
            # Ensure non-operated_by party rejects do not fail on missing operated_by.
            if (
                rtype == "party"
                and reject_path.name != "reject-agent-seat-without-operated-by.json"
            ):
                combined = proc.stdout + proc.stderr
                if (
                    "missing property 'operated_by'" in combined
                    or '"operated_by"' in combined
                    and "missing" in combined
                ):
                    raise AssertionError(
                        f"{reject_path.name} failed on missing operated_by instead of intended invariant:\n{combined}"
                    )
            reject_count += 1

    # 5. Semantic negative controls
    semantic_cases = 0

    # 5a. Dangling parent_unit (replaces allowed unit's parent with unknown unit)
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "unit" and r["unit_id"] == "example-co/operations":
            r["parent_unit"] = "example-co/does-not-exist"
    expect_semantic_error(s, "dangling-parent-unit", "dangling-parent-unit")
    semantic_cases += 1

    # 5b. Removed locked_off ancestor must not leave descendant allowed
    s = copy.deepcopy(snapshot)
    # Remove example-co/custody (which carries locked_off) while its child remains
    s["records"] = [
        r
        for r in s["records"]
        if not (r.get("record_type") == "unit" and r["unit_id"] == "example-co/custody")
    ]
    expect_semantic_error(s, "dangling-parent-unit", "removed-locked-off-ancestor")
    semantic_cases += 1

    # 5c. Cyclic parent_unit (between non-root units while org root remains)
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "unit" and r["unit_id"] == "example-co/operations":
            r["parent_unit"] = "example-co/operations/approvers"
    expect_semantic_error(s, "cyclic-parent-unit", "cyclic-parent-unit")
    semantic_cases += 1

    # 5c2. Non-root unit omitting parent_unit (locked_off escape probe)
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if (
            r.get("record_type") == "unit"
            and r["unit_id"] == "example-co/custody/records"
        ):
            r.pop("parent_unit", None)
            r["agent_approval"] = "allowed"
    expect_semantic_error(s, "non-root-missing-parent", "non-root-missing-parent")
    semantic_cases += 1

    # 5c3. Multiple parentless organization roots
    s = copy.deepcopy(snapshot)
    s["records"].append(
        {
            "capabilities": ["contract: org-roster/v0"],
            "record_type": "unit",
            "unit_id": "other-org",
            "unit_kind": "organization",
            "display_name": "Other Org",
            "status": "active",
            "updated": "2026-12-01T12:00:00Z",
        }
    )
    expect_semantic_error(s, "multiple-org-roots", "multiple-org-roots")
    semantic_cases += 1

    # 5c4. Missing organisation root (root given a parent -> zero parentless roots)
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "unit" and r["unit_id"] == "example-co":
            r["parent_unit"] = "example-co/operations"
    expect_semantic_error(s, "missing-org-root", "missing-org-root")
    semantic_cases += 1

    # 5d. Relax locked_off -> allowed and locked_off -> default_off
    for target_val in ("allowed", "default_off"):
        s = copy.deepcopy(snapshot)
        for r in s["records"]:
            if (
                r.get("record_type") == "unit"
                and r["unit_id"] == "example-co/custody/records"
            ):
                r["agent_approval"] = target_val
        expect_semantic_error(s, "relax-locked-off", f"relax-locked-off-{target_val}")
        semantic_cases += 1

    # 5e. Inverted window
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "membership":
            r["effective"] = {
                "from": "2026-12-10T00:00:00Z",
                "until": "2026-12-01T00:00:00Z",
            }
            break
    expect_semantic_error(s, "inverted-window", "inverted-window")
    semantic_cases += 1

    # 5f. Self-supervision
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "reporting-line":
            r["supervisor"] = copy.deepcopy(r["subordinate"])
            break
    expect_semantic_error(s, "self-supervision", "self-supervision")
    semantic_cases += 1

    # 5g. Primary reporting cycle
    s = copy.deepcopy(snapshot)
    s["records"].append(
        {
            "capabilities": ["contract: org-roster/v0"],
            "record_type": "reporting-line",
            "line_id": "line-cycle-test",
            "subordinate": {"kind": "human", "id": "human-alpha"},
            "supervisor": {"kind": "human", "id": "human-bravo"},
            "line_kind": "primary",
            "status": "active",
            "effective": {"from": "2026-01-01T00:00:00Z"},
            "updated": "2026-12-01T12:00:00Z",
        }
    )
    expect_semantic_error(s, "primary-reporting-cycle", "primary-reporting-cycle")
    semantic_cases += 1

    # 5h. Duplicate primary supervisor
    s = copy.deepcopy(snapshot)
    s["records"].append(
        {
            "capabilities": ["contract: org-roster/v0"],
            "record_type": "reporting-line",
            "line_id": "line-dup-primary",
            "subordinate": {"kind": "human", "id": "human-bravo"},
            "supervisor": {"kind": "human", "id": "human-charlie"},
            "line_kind": "primary",
            "status": "active",
            "effective": {"from": "2026-01-01T00:00:00Z"},
            "updated": "2026-12-01T12:00:00Z",
        }
    )
    expect_semantic_error(
        s, "duplicate-primary-supervisor", "duplicate-primary-supervisor"
    )
    semantic_cases += 1

    # 5i. Duplicate unit lead
    s = copy.deepcopy(snapshot)
    s["records"].append(
        {
            "capabilities": ["contract: org-roster/v0"],
            "record_type": "membership",
            "membership_id": "mem-dup-lead",
            "party": {"kind": "human", "id": "human-charlie"},
            "unit_id": "example-co/operations",
            "capacity": "lead",
            "status": "active",
            "effective": {"from": "2026-01-01T00:00:00Z"},
            "updated": "2026-12-01T12:00:00Z",
        }
    )
    expect_semantic_error(s, "duplicate-unit-lead", "duplicate-unit-lead")
    semantic_cases += 1

    # 5j. Unknown accountable_party
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "party" and r["kind"] == "agent_seat":
            r["accountable_party"] = {"kind": "human", "id": "human-ghost"}
    expect_semantic_error(s, "unknown-accountable-party", "unknown-accountable-party")
    semantic_cases += 1

    # 5k. Unknown operated_by unit
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "party" and r["kind"] == "agent_seat":
            r["operated_by"] = {"kind": "unit", "unit_id": "example-co/ghost-unit"}
    expect_semantic_error(s, "unknown-operated-by-unit", "unknown-operated-by-unit")
    semantic_cases += 1

    # 5l. Active agent seat without in-force primary reporting line
    s = copy.deepcopy(snapshot)
    s["records"] = [
        r
        for r in s["records"]
        if not (
            r.get("record_type") == "reporting-line"
            and r["subordinate"]["id"] == "agent-assistant-01"
        )
    ]
    expect_semantic_error(
        s, "active-agent-without-primary-line", "active-agent-without-primary-line"
    )
    semantic_cases += 1

    # 5m. Non-entity unit legal_entity
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "unit" and r["unit_id"] == "example-co":
            r["legal_entity"] = {"kind": "human", "id": "human-alpha"}
    expect_semantic_error(
        s, "non-entity-unit-legal-entity", "non-entity-unit-legal-entity"
    )
    semantic_cases += 1

    # 5n. Duplicate record IDs (membership, reporting-line, availability)
    for rtype, code in (
        ("membership", "duplicate-membership-id"),
        ("reporting-line", "duplicate-line-id"),
        ("availability", "duplicate-window-id"),
    ):
        s = copy.deepcopy(snapshot)
        first = next(r for r in s["records"] if r.get("record_type") == rtype)
        s["records"].append(copy.deepcopy(first))
        expect_semantic_error(s, code, code)
        semantic_cases += 1

    # 5o. Non-active supervisor leaves active agent without an in-force primary line
    s = copy.deepcopy(snapshot)
    for r in s["records"]:
        if r.get("record_type") == "party" and r["party_id"] == "human-alpha":
            r["status"] = "inactive"
    expect_semantic_error(
        s, "active-agent-without-primary-line", "inactive-supervisor-drops-primary-line"
    )
    semantic_cases += 1

    # 6. Effective agent_approval inheritance & mixed-pool checks
    units = {r["unit_id"]: r for r in snapshot["records"] if r["record_type"] == "unit"}
    assert resolve_effective_agent_approval(units, "example-co") == "default_off"
    assert resolve_effective_agent_approval(units, "example-co/operations") == "allowed"
    assert (
        resolve_effective_agent_approval(units, "example-co/operations/approvers")
        == "allowed"
    )
    assert resolve_effective_agent_approval(units, "example-co/custody") == "locked_off"
    assert (
        resolve_effective_agent_approval(units, "example-co/custody/records")
        == "locked_off"
    )
    # Retired parent unit never relaxes locked_off inheritance.
    retired_units = copy.deepcopy(units)
    retired_units["example-co/custody"]["status"] = "retired"
    assert (
        resolve_effective_agent_approval(retired_units, "example-co/custody/records")
        == "locked_off"
    )
    assert (
        check_agent_effective_approval(
            units, ["example-co/operations", "example-co/platform"]
        )
        == "default_off"
    )
    assert (
        check_agent_effective_approval(
            units, ["example-co/operations"], "example-co/custody"
        )
        == "locked_off"
    )
    assert check_agent_effective_approval(units, []) == "default_off"
    assert check_agent_effective_approval(units, ["example-co/operations"]) == "allowed"

    # 7. Microsecond half-open window boundary checks ([from, until): before/start/until)
    us_win = {
        "from": "2026-12-11T12:00:00.000001Z",
        "until": "2026-12-11T12:00:00.000002Z",
    }
    assert not window_active(us_win, parse_instant("2026-12-11T12:00:00.000000Z"))
    assert window_active(us_win, parse_instant("2026-12-11T12:00:00.000001Z"))
    assert not window_active(us_win, parse_instant("2026-12-11T12:00:00.000002Z"))
    open_us_win = {"from": "2026-12-11T12:00:00.000002Z"}
    assert not window_active(open_us_win, parse_instant("2026-12-11T12:00:00.000001Z"))
    assert window_active(open_us_win, parse_instant("2026-12-11T12:00:00.000002Z"))

    print(
        f"[ok] org-roster/v0 controls passed: {len(schema_files)} schemas, "
        f"1 example snapshot ({len(snapshot['records'])} records), "
        f"{reject_count} structural rejects, {semantic_cases} semantic rejects, "
        f"7 inheritance/pool checks"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

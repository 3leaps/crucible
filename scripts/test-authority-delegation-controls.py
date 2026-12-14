#!/usr/bin/env python3
"""Schema, closure, semantic, and normative resolver controls for authority-delegation/v0.

Validates:
- contract.json manifest and schema closure against org-roster/v0 under id-strict
- Negative closure check: omitting org-roster/v0 from --ref-dir fails compilation
- All 5 schemas as JSON Schema Draft 2020-12
- Example snapshot, every embedded record, and agent-seat delegation example
- Structural negative fixtures (delegation and escalation-policy rejects)
- Semantic record invariants (record-id uniqueness per type, validity ordering)
- Normative eligibility and durable progression vectors (28 vectors)
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = REPO_ROOT / "schemas/authority-delegation/v0"
ROSTER_BASE = REPO_ROOT / "schemas/org-roster/v0"

INSTANT_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$"
)


def parse_instant(value: str) -> datetime:
    if not INSTANT_RE.match(value):
        raise ValueError(f"invalid instant: {value}")
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def covers(window: dict, at: datetime) -> bool:
    start = parse_instant(window["from"])
    if at < start:
        return False
    if "until" in window and at >= parse_instant(window["until"]):
        return False
    return True


def party_key(ref: dict) -> tuple[str, str]:
    return (ref["kind"], ref["id"])


def selector_matches(selectors: list[dict], resource: dict) -> bool:
    for sel in selectors:
        if sel["kind"] == resource["kind"] and (
            sel["match"] == "all" or resource["id"] in sel.get("ids", [])
        ):
            return True
    return False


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
    schema_path: Path, data_path: Path, ref_dirs: list[Path]
) -> subprocess.CompletedProcess[str]:
    args = [
        "validate",
        "data",
        "--schema-file",
        str(schema_path),
        "--data",
        str(data_path),
        "--schema-resolution",
        "id-strict",
    ]
    for rdir in ref_dirs:
        args.extend(["--ref-dir", str(rdir)])
    return run_goneat(args)


class ResolverError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class RecordsIndex:
    def __init__(self, records: list[dict]):
        self.by: dict[str, list[dict]] = {}
        for rec in records:
            self.by.setdefault(rec["record_type"], []).append(rec)
        self.parties: dict[str, dict] = {
            r["party_id"]: r for r in self.by.get("party", [])
        }
        self.units: dict[str, dict] = {u["unit_id"]: u for u in self.by.get("unit", [])}

    def party(self, ref: dict) -> dict | None:
        return self.parties.get(ref["id"])


def check_authority_record_invariants(records: list[dict]) -> list[str]:
    errors: list[str] = []
    seen_delegations: set[str] = set()
    seen_policies: set[str] = set()

    for rec in records:
        rtype = rec.get("record_type")
        if rtype == "delegation":
            did = rec["delegation_id"]
            if did in seen_delegations:
                errors.append(f"duplicate delegation_id: {did}")
            seen_delegations.add(did)
            win = rec["validity"]
            if "until" in win and parse_instant(win["until"]) <= parse_instant(
                win["from"]
            ):
                errors.append(f"delegation {did}: validity.until <= validity.from")
            if "review_by" in rec and parse_instant(rec["review_by"]) <= parse_instant(
                win["from"]
            ):
                errors.append(f"delegation {did}: review_by <= validity.from")
        elif rtype == "escalation-policy":
            pid = rec["policy_id"]
            if pid in seen_policies:
                errors.append(f"duplicate policy_id: {pid}")
            seen_policies.add(pid)
    return errors


def verify_roster_invariants(ix: RecordsIndex) -> None:
    """Validate org-roster consumer invariants before eligibility resolution."""
    # Per-type record ID uniqueness
    id_fields = {
        "party": "party_id",
        "unit": "unit_id",
        "membership": "membership_id",
        "reporting-line": "line_id",
        "availability": "window_id",
    }
    for rtype, field in id_fields.items():
        seen: set[str] = set()
        for rec in ix.by.get(rtype, []):
            rid = rec.get(field)
            if rid in seen:
                raise ResolverError(
                    "invalid_roster", f"duplicate {rtype} {field}: {rid}"
                )
            seen.add(rid)

    # Unit-tree integrity: single root, acyclic, no dangling parent
    roots = [uid for uid, u in ix.units.items() if "parent_unit" not in u]
    if len(roots) != 1:
        raise ResolverError(
            "malformed_unit_ancestry",
            f"expected exactly 1 organisation root unit, found {len(roots)}",
        )
    root_id = roots[0]
    for uid in ix.units:
        seen_units: set[str] = set()
        cur: str | None = uid
        while cur is not None:
            if cur in seen_units:
                raise ResolverError(
                    "malformed_unit_ancestry", f"cycle in unit ancestry at {cur}"
                )
            seen_units.add(cur)
            unit = ix.units.get(cur)
            if unit is None:
                raise ResolverError(
                    "malformed_unit_ancestry", f"dangling parent_unit: {cur}"
                )
            cur = unit.get("parent_unit")
        if root_id not in seen_units:
            raise ResolverError(
                "malformed_unit_ancestry",
                f"unit {uid} does not reach organisation root {root_id}",
            )

    # Authority record invariants
    auth_errors = check_authority_record_invariants(
        ix.by.get("delegation", []) + ix.by.get("escalation-policy", [])
    )
    if auth_errors:
        raise ResolverError("invalid_authority_records", "; ".join(auth_errors))


def effective_agent_approval(ix: RecordsIndex, unit_id: str) -> str:
    if unit_id not in ix.units:
        raise ResolverError("malformed_unit_ancestry", f"unknown unit: {unit_id}")
    path: list[str] = []
    cur: str | None = unit_id
    while cur is not None:
        path.append(cur)
        cur = ix.units[cur].get("parent_unit")
    if any(ix.units[u].get("agent_approval") == "locked_off" for u in path):
        return "locked_off"
    for u in path:
        val = ix.units[u].get("agent_approval")
        if val:
            return val
    return "default_off"


def is_unavailable(ix: RecordsIndex, ref: dict, at: datetime) -> bool:
    return any(
        a["status"] == "active"
        and party_key(a["party"]) == party_key(ref)
        and covers(a["window"], at)
        for a in ix.by.get("availability", [])
    )


def supervisors_of(
    ix: RecordsIndex, ref: dict, at: datetime, line_kind: str
) -> list[dict]:
    return [
        line["supervisor"]
        for line in ix.by.get("reporting-line", [])
        if line["status"] == "active"
        and party_key(line["subordinate"]) == party_key(ref)
        and covers(line["effective"], at)
        and (line_kind == "any" or line["line_kind"] == "primary")
    ]


def verify_request_parties(ix: RecordsIndex, req: dict) -> None:
    """Resolve request.requester and request.designated in the roster up front.

    Unknown party or kind mismatch fails closed with invalid_request_party.
    """
    for field in ("requester", "designated"):
        ref = req.get(field)
        if not isinstance(ref, dict) or "id" not in ref or "kind" not in ref:
            raise ResolverError(
                "invalid_request_party", f"missing or malformed request.{field}"
            )
        party = ix.parties.get(ref["id"])
        if party is None:
            raise ResolverError(
                "invalid_request_party",
                f"request.{field} party not in roster: {ref['id']}",
            )
        if party["kind"] != ref["kind"]:
            raise ResolverError(
                "invalid_request_party",
                f"request.{field} kind mismatch for {ref['id']}: "
                f"ref={ref['kind']} roster={party['kind']}",
            )


def policy_authorized_humans(
    ix: RecordsIndex, pol: dict, req: dict, at: datetime
) -> set[str]:
    """Active non-requester human party_ids reached by any step target of pol
    for this request (ignoring availability).
    """
    authorized: set[str] = set()
    req_id = req["requester"]["id"]

    def consider(ref: dict) -> None:
        party = ix.parties.get(ref["id"])
        if party is None or party["kind"] != ref["kind"]:
            return
        if party["kind"] != "human" or party["status"] != "active":
            return
        if pol["exclude_requester"] and party["party_id"] == req_id:
            return
        authorized.add(party["party_id"])

    for st in pol["steps"]:
        target = st["target"]
        kind = target["kind"]
        if kind in ("designated", "delegate"):
            consider(req["designated"])
        elif kind == "party":
            consider(target["party"])
        elif kind == "supervisor":
            cur = [req["designated"]]
            for _ in range(target["levels"]):
                nxt: list[dict] = []
                for c in cur:
                    nxt.extend(
                        supervisors_of(ix, c, at, target.get("line_kind", "primary"))
                    )
                cur = nxt
            for c in cur:
                consider(c)
        elif kind == "unit":
            want = {
                "lead": {"lead"},
                "deputy": {"deputy"},
                "any_member": {"lead", "deputy", "member"},
            }[target["select"]]
            for m in ix.by.get("membership", []):
                if (
                    m["unit_id"] == target["unit_id"]
                    and m["status"] == "active"
                    and m["capacity"] in want
                    and covers(m["effective"], at)
                ):
                    consider(m["party"])
    return authorized


def grantor_is_admitting(
    ix: RecordsIndex,
    pol: dict,
    grantor_ref: dict,
    req: dict,
    authorized_humans: set[str] | None = None,
) -> bool:
    """A grantor of an admitting delegation must be an active human in the roster
    (with matching ref kind), never the requester when exclude_requester is true,
    and (when authorized_humans is supplied) reached by a step target of the
    governing policy for this request.
    """
    party = ix.party(grantor_ref)
    if party is None:
        return False
    if party["kind"] != grantor_ref["kind"]:
        return False
    if party["kind"] != "human":
        return False
    if party["status"] != "active":
        return False
    if pol["exclude_requester"] and party["party_id"] == req["requester"]["id"]:
        return False
    if authorized_humans is not None and party["party_id"] not in authorized_humans:
        return False
    return True


def direct_delegations_for_agent(
    ix: RecordsIndex,
    pol: dict,
    agent_ref: dict,
    req: dict,
    at: datetime,
    require_approved: bool,
    authorized_humans: set[str],
    grantor_filter: dict | None = None,
) -> list[dict]:
    matches: list[dict] = []
    for d in ix.by.get("delegation", []):
        if d["status"] != "active":
            continue
        if party_key(d["delegate"]) != party_key(agent_ref):
            continue
        if grantor_filter is not None and party_key(d["grantor"]) != party_key(
            grantor_filter
        ):
            continue
        if not grantor_is_admitting(ix, pol, d["grantor"], req, authorized_humans):
            continue
        if not covers(d["validity"], at):
            continue
        if req["action"] not in d["scope"]["actions"]:
            continue
        if not selector_matches(d["scope"]["resources"], req["resource"]):
            continue
        if require_approved and "approval" not in d:
            continue
        matches.append(d)
    return matches


def human_delegates(
    ix: RecordsIndex,
    pol: dict,
    grantor: dict,
    req: dict,
    at: datetime,
    require_approved: bool,
    depth: int = 1,
    budget: int | None = None,
    seen: tuple[tuple[str, str], ...] = (),
) -> list[tuple[dict, dict]]:
    out: list[tuple[dict, dict]] = []
    if not grantor_is_admitting(ix, pol, grantor, req):
        return out
    for d in ix.by.get("delegation", []):
        if d["status"] != "active" or party_key(d["grantor"]) != party_key(grantor):
            continue
        if not covers(d["validity"], at):
            continue
        if req["action"] not in d["scope"]["actions"]:
            continue
        if not selector_matches(d["scope"]["resources"], req["resource"]):
            continue
        if require_approved and "approval" not in d:
            continue
        out.append((d["delegate"], d))
        rd = d["redelegation"]
        if rd["allowed"] and d["delegate"]["kind"] != "agent_seat":
            next_budget = (
                rd["max_depth"] if budget is None else min(budget, rd["max_depth"])
            )
            if depth < next_budget and party_key(d["delegate"]) not in seen:
                out.extend(
                    human_delegates(
                        ix,
                        pol,
                        d["delegate"],
                        req,
                        at,
                        require_approved,
                        depth + 1,
                        next_budget,
                        seen + (party_key(grantor),),
                    )
                )
    return out


def step_candidates(
    ix: RecordsIndex, pol: dict, target: dict, req: dict, at: datetime
) -> list[tuple[dict, str, dict | None, str | None]]:
    """Return list of (party_ref, via, delegation_or_none, pool_unit_id_or_none)."""
    kind = target["kind"]
    if kind == "designated":
        return [(req["designated"], "designated", None, None)]
    if kind == "party":
        return [(target["party"], "party", None, None)]
    if kind == "supervisor":
        cur = [req["designated"]]
        for _ in range(target["levels"]):
            nxt: list[dict] = []
            for c in cur:
                nxt.extend(
                    supervisors_of(ix, c, at, target.get("line_kind", "primary"))
                )
            cur = nxt
        return [(c, "supervisor", None, None) for c in cur]
    if kind == "delegate":
        return [
            (p, "delegate", d, None)
            for p, d in human_delegates(
                ix, pol, req["designated"], req, at, target["require_approved"]
            )
        ]
    if kind == "unit":
        want = {
            "lead": {"lead"},
            "deputy": {"deputy"},
            "any_member": {"lead", "deputy", "member"},
        }[target["select"]]
        return [
            (m["party"], "unit", None, target["unit_id"])
            for m in ix.by.get("membership", [])
            if m["unit_id"] == target["unit_id"]
            and m["status"] == "active"
            and m["capacity"] in want
            and covers(m["effective"], at)
        ]
    raise ResolverError("unknown_target_kind", f"unsupported target kind: {kind}")


def evaluate_candidate(
    ix: RecordsIndex,
    pol: dict,
    ref: dict,
    req: dict,
    at: datetime,
    via: str,
    step_delegation: dict | None,
    pool_unit_id: str | None,
    delegation_uses: dict[str, int],
    authorized_humans: set[str],
) -> tuple[bool, str | None, bool]:
    party = ix.party(ref)
    if party is None:
        return (False, "unknown_party", False)
    actual_kind = party["kind"]
    if actual_kind != ref["kind"]:
        return (False, "party_kind_mismatch", False)
    if party["status"] != "active":
        return (False, "party_not_active", False)
    if actual_kind not in pol["allowed_party_kinds"]:
        return (False, "kind_not_allowed", False)
    canonical_ref = {"kind": actual_kind, "id": party["party_id"]}
    req_id = req["requester"]["id"]
    if pol["exclude_requester"] and party["party_id"] == req_id:
        return (False, "is_requester", False)
    if is_unavailable(ix, canonical_ref, at):
        return (False, "unavailable", False)

    if actual_kind == "agent_seat":
        # Separation of duties: exclude requester's own agent (accountable or operated by requester)
        if pol["exclude_requester"]:
            acct = party.get("accountable_party")
            opby = party.get("operated_by") or {}
            op_party = opby.get("party") if opby.get("kind") == "party" else None
            if (acct and acct["id"] == req_id) or (
                op_party and op_party["id"] == req_id
            ):
                return (False, "requester_affiliated_agent", False)

        # Consult every active membership unit, governing_unit, and targeted pool unit.
        consulted: list[str] = [
            m["unit_id"]
            for m in ix.by.get("membership", [])
            if m["status"] == "active"
            and party_key(m["party"]) == party_key(canonical_ref)
            and covers(m["effective"], at)
        ]
        gov = pol.get("governing_unit")
        if gov and gov not in consulted:
            consulted.append(gov)
        if pool_unit_id and pool_unit_id not in consulted:
            consulted.append(pool_unit_id)
        if not consulted or any(
            effective_agent_approval(ix, u) != "allowed" for u in consulted
        ):
            return (False, "agent_approval_off", False)

        # For v0, admit agent candidates only through an in-scope direct delegation
        # from an active non-requester human reached by the governing policy
        # across ALL candidate paths, and apply agent_limits uniformly.
        if step_delegation is not None:
            candidate_dels = (
                [step_delegation]
                if grantor_is_admitting(
                    ix, pol, step_delegation["grantor"], req, authorized_humans
                )
                else []
            )
        else:
            candidate_dels = direct_delegations_for_agent(
                ix,
                pol,
                canonical_ref,
                req,
                at,
                require_approved=False,
                authorized_humans=authorized_humans,
            )
        if not candidate_dels:
            return (False, "missing_agent_delegation", False)

        last_reason = "missing_agent_delegation"
        for d in candidate_dels:
            limits = d.get("agent_limits")
            if not limits:
                last_reason = "missing_agent_limits"
                continue
            if req["action"] in limits.get("excluded_actions", []):
                last_reason = "excluded_by_agent_limits"
                continue
            max_uses = limits.get("max_uses")
            if (
                max_uses is not None
                and delegation_uses.get(d["delegation_id"], 0) >= max_uses
            ):
                last_reason = "agent_max_uses_exceeded"
                continue
            return (True, None, bool(limits.get("requires_human_confirmation", True)))
        return (False, last_reason, False)

    return (True, None, False)


def select_policy(ix: RecordsIndex, req: dict) -> dict:
    hits = [
        p
        for p in ix.by.get("escalation-policy", [])
        if p["status"] == "active"
        and req["action"] in p["applies_to"]["actions"]
        and selector_matches(p["applies_to"]["resources"], req["resource"])
    ]
    if len(hits) == 0:
        raise ResolverError("policy_not_found", "no active policy matches request")
    if len(hits) > 1:
        raise ResolverError(
            "policy_ambiguous", f"{len(hits)} active policies match request"
        )
    return hits[0]


def resolve(
    records: list[dict],
    req: dict,
    at_str: str,
    elapsed_seconds: int = 0,
    delegation_uses: dict[str, int] | None = None,
    prior_state: dict | None = None,
) -> dict:
    if prior_state is not None and prior_state.get("terminal_outcome") is not None:
        return copy.deepcopy(prior_state)

    at = parse_instant(at_str)
    ix = RecordsIndex(records)
    verify_roster_invariants(ix)
    verify_request_parties(ix, req)
    pol = select_policy(ix, req)
    authorized_humans = policy_authorized_humans(ix, pol, req, at)
    uses = delegation_uses or {}

    # Restore persisted step openings/skips from prior_state.
    # A recorded opening fixes when a step opened (opens_at_s); candidates of
    # an opened step are still re-evaluated at `at` so retired/ineligible
    # parties leave approvers_now and confirmers_now.
    recorded_steps: dict[int, dict] = {}
    if prior_state is not None:
        for st_rec in prior_state.get("steps", []):
            if st_rec["step"] in prior_state.get("persisted_step_indices", []):
                recorded_steps[st_rec["step"]] = copy.deepcopy(st_rec)

    t = 0
    approvers: dict[str, dict] = {}
    steps: list[dict] = []
    persisted_indices: list[int] = []

    for idx, st in enumerate(pol["steps"]):
        if idx in recorded_steps:
            prior_rec = recorded_steps[idx]
            persisted_indices.append(idx)
            if prior_rec["opens_at_s"] is None:
                # Persisted skip stays skipped; never retroactively opened.
                steps.append(prior_rec)
                continue
            # Persisted opening keeps its recorded opens_at_s, but re-evaluates
            # candidates against current roster state at `at`.
            cs_now: list[dict] = []
            for ref, via, step_del, pool_uid in step_candidates(
                ix, pol, st["target"], req, at
            ):
                eligible, reason, provisional = evaluate_candidate(
                    ix,
                    pol,
                    ref,
                    req,
                    at,
                    via,
                    step_del,
                    pool_uid,
                    uses,
                    authorized_humans,
                )
                cs_now.append(
                    {
                        "party": ref["id"],
                        "via": via,
                        "eligible": eligible,
                        "reason": reason,
                        "provisional": provisional,
                    }
                )
            recorded_open = prior_rec["opens_at_s"]
            steps.append(
                {"step": idx, "opens_at_s": recorded_open, "candidates": cs_now}
            )
            if recorded_open <= elapsed_seconds:
                for c in cs_now:
                    if c["eligible"]:
                        approvers.setdefault(c["party"], c)
            t = recorded_open + st["wait_seconds"]
            continue

        cs: list[dict] = []
        for ref, via, step_del, pool_uid in step_candidates(
            ix, pol, st["target"], req, at
        ):
            eligible, reason, provisional = evaluate_candidate(
                ix,
                pol,
                ref,
                req,
                at,
                via,
                step_del,
                pool_uid,
                uses,
                authorized_humans,
            )
            cs.append(
                {
                    "party": ref["id"],
                    "via": via,
                    "eligible": eligible,
                    "reason": reason,
                    "provisional": provisional,
                }
            )
        live = [c for c in cs if c["eligible"]]
        opens_at = t if live else None
        st_rec = {"step": idx, "opens_at_s": opens_at, "candidates": cs}
        steps.append(st_rec)
        if not live:
            # Immediate skip at current elapsed cursor is persisted once reached
            if t <= elapsed_seconds:
                persisted_indices.append(idx)
        else:
            if t <= elapsed_seconds:
                persisted_indices.append(idx)
                for c in live:
                    approvers.setdefault(c["party"], c)
            t += st["wait_seconds"]

    cap = pol.get("max_total_seconds")
    chain_end = min(t, cap) if cap is not None else t
    fallback_active = elapsed_seconds >= chain_end
    terminal_outcome = pol["fallback"]["outcome"] if fallback_active else None
    if fallback_active:
        approvers = {}

    # Provisional confirmers: humans eligible in the same evaluation in their own right,
    # never the requester.
    provisional_list = sorted(k for k, v in approvers.items() if v["provisional"])
    confirmers = sorted(
        k
        for k, v in approvers.items()
        if not v["provisional"]
        and ix.parties.get(k, {}).get("kind") == "human"
        and party_key({"kind": "human", "id": k}) != party_key(req["requester"])
    )

    return {
        "policy": pol["policy_id"],
        "approvers_now": sorted(approvers),
        "provisional": provisional_list,
        "confirmers_now": confirmers,
        "steps": steps,
        "persisted_step_indices": persisted_indices,
        "chain_ends_at_s": chain_end,
        "fallback": terminal_outcome,
        "terminal_outcome": terminal_outcome,
    }


def run_vectors() -> int:
    vec_file = BASE / "vectors/resolver-vectors.json"
    suite = json.loads(vec_file.read_text(encoding="utf-8"))
    base_roster = json.loads(
        (vec_file.parent / suite["base_roster_example"]).read_text(encoding="utf-8")
    )["records"]
    base_auth = json.loads(
        (vec_file.parent / suite["base_authority_example"]).read_text(encoding="utf-8")
    )["records"]
    base_agent_del = json.loads(
        (vec_file.parent / suite["base_agent_delegation_example"]).read_text(
            encoding="utf-8"
        )
    )

    for vec in suite["vectors"]:
        vid = vec["id"]
        roster = copy.deepcopy(base_roster)
        auth = copy.deepcopy(base_auth)

        for uid in vec.get("remove_units", []):
            roster = [
                r
                for r in roster
                if not (r["record_type"] == "unit" and r["unit_id"] == uid)
            ]
        for uid, new_parent in vec.get("unit_parent_overrides", {}).items():
            for r in roster:
                if r["record_type"] == "unit" and r["unit_id"] == uid:
                    r["parent_unit"] = new_parent
        for pid, patch in vec.get("party_overrides", {}).items():
            for r in roster:
                if r["record_type"] == "party" and r["party_id"] == pid:
                    r.update(copy.deepcopy(patch))
        roster.extend(copy.deepcopy(vec.get("extra_roster_records", [])))

        for pid in vec.get("remove_policies", []):
            auth = [
                r
                for r in auth
                if not (
                    r["record_type"] == "escalation-policy" and r["policy_id"] == pid
                )
            ]
        for pid, patch in vec.get("policy_overrides", {}).items():
            for r in auth:
                if r["record_type"] == "escalation-policy" and r["policy_id"] == pid:
                    r.update(copy.deepcopy(patch))
        for did, patch in vec.get("delegation_overrides", {}).items():
            for r in auth:
                if r["record_type"] == "delegation" and r["delegation_id"] == did:
                    r.update(copy.deepcopy(patch))
        for did in vec.get("remove_delegation_approval", []):
            for r in auth:
                if r["record_type"] == "delegation" and r["delegation_id"] == did:
                    r.pop("approval", None)
        if vec.get("include_agent_delegation"):
            ad = copy.deepcopy(base_agent_del)
            ad.update(copy.deepcopy(vec.get("agent_delegation_overrides", {})))
            auth.append(ad)
        auth.extend(copy.deepcopy(vec.get("extra_authority_records", [])))

        records = roster + auth
        req = vec["request"]
        uses = vec.get("delegation_uses", {})

        if "expect_error" in vec:
            try:
                resolve(records, req, vec["at"], 0, uses)
            except ResolverError as exc:
                assert exc.code == vec["expect_error"], (
                    f"{vid}: expected error {vec['expect_error']}, got {exc.code}"
                )
            else:
                raise AssertionError(
                    f"{vid}: expected error {vec['expect_error']}, succeeded"
                )
            continue

        if "progression" in vec:
            state = None
            for step in vec["progression"]:
                step_records = copy.deepcopy(records)
                for pid, patch in step.get("party_overrides", {}).items():
                    for r in step_records:
                        if r["record_type"] == "party" and r["party_id"] == pid:
                            r.update(copy.deepcopy(patch))
                state = resolve(
                    step_records,
                    req,
                    step["at"],
                    step["elapsed_seconds"],
                    uses,
                    state,
                )
                assert state["approvers_now"] == step["approvers_now"], (
                    f"{vid}: approvers_now {state['approvers_now']} != {step['approvers_now']}"
                )
                if "confirmers_now" in step:
                    assert state["confirmers_now"] == step["confirmers_now"], (
                        f"{vid}: confirmers_now {state['confirmers_now']} != {step['confirmers_now']}"
                    )
                assert state["terminal_outcome"] == step["terminal_outcome"], (
                    f"{vid}: terminal_outcome {state['terminal_outcome']} != {step['terminal_outcome']}"
                )
            continue

        for probe in vec["probes"]:
            out = resolve(records, req, vec["at"], probe["elapsed_seconds"], uses)
            assert out["approvers_now"] == probe["approvers_now"], (
                f"{vid}@{probe['elapsed_seconds']}: approvers_now {out['approvers_now']} != {probe['approvers_now']}"
            )
            assert out["provisional"] == probe["provisional"], (
                f"{vid}@{probe['elapsed_seconds']}: provisional {out['provisional']} != {probe['provisional']}"
            )
            assert out["fallback"] == probe["fallback"], (
                f"{vid}@{probe['elapsed_seconds']}: fallback {out['fallback']} != {probe['fallback']}"
            )
            if "confirmers_now" in probe:
                assert out["confirmers_now"] == probe["confirmers_now"], (
                    f"{vid}: confirmers_now {out['confirmers_now']} != {probe['confirmers_now']}"
                )
            if "chain_ends_at_s" in probe:
                assert out["chain_ends_at_s"] == probe["chain_ends_at_s"], (
                    f"{vid}: chain_ends_at_s {out['chain_ends_at_s']} != {probe['chain_ends_at_s']}"
                )
            if "step0_opens_at_s" in probe:
                assert out["steps"][0]["opens_at_s"] == probe["step0_opens_at_s"], (
                    f"{vid}: step0 opens_at_s {out['steps'][0]['opens_at_s']} != {probe['step0_opens_at_s']}"
                )
            if "step0_reasons" in probe:
                got_reasons = {
                    c["party"]: c["reason"] for c in out["steps"][0]["candidates"]
                }
                for party_id, expected_reason in probe["step0_reasons"].items():
                    assert got_reasons.get(party_id) == expected_reason, (
                        f"{vid}: reason for {party_id} is {got_reasons.get(party_id)} != {expected_reason}"
                    )

    return len(suite["vectors"])


def main() -> int:
    # 1. Manifest sanity
    manifest = json.loads((BASE / "contract.json").read_text(encoding="utf-8"))
    assert manifest["capability"] == "contract: authority-delegation/v0"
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

    # 3. Validate examples under id-strict with cross-family closure
    ref_dirs = [BASE, ROSTER_BASE]
    snap_path = BASE / "examples/authority-snapshot.example.json"
    proc = validate_data(BASE / "authority-snapshot.schema.json", snap_path, ref_dirs)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        return 1

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="authority-delegation-") as td:
        for idx, rec in enumerate(snap["records"]):
            rec_path = Path(td) / f"rec-{idx}.json"
            rec_path.write_text(json.dumps(rec), encoding="utf-8")
            proc = validate_data(
                BASE / "authority-record.schema.json", rec_path, ref_dirs
            )
            if proc.returncode != 0:
                sys.stderr.write(f"record {idx} failed:\n{proc.stdout}{proc.stderr}")
                return 1

    agent_del_path = BASE / "examples/delegation-agent-seat.example.json"
    proc = validate_data(BASE / "delegation.schema.json", agent_del_path, ref_dirs)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        return 1

    # 4. Negative closure check: omitting org-roster/v0 MUST fail under id-strict
    proc = validate_data(BASE / "delegation.schema.json", agent_del_path, [BASE])
    if proc.returncode == 0:
        sys.stderr.write(
            "FAIL: incomplete authority-only --ref-dir unexpectedly passed id-strict\n"
        )
        return 1

    # 5. Structural rejects
    reject_schemas = {
        "delegation": BASE / "delegation.schema.json",
        "escalation-policy": BASE / "escalation-policy.schema.json",
    }
    reject_count = 0
    for subdir, schema_path in reject_schemas.items():
        for rpath in sorted((BASE / "rejects" / subdir).glob("*.json")):
            proc = validate_data(schema_path, rpath, ref_dirs)
            if proc.returncode == 0:
                sys.stderr.write(f"FAIL: reject unexpectedly passed: {rpath}\n")
                return 1
            reject_count += 1

    # 6. Semantic record invariants
    assert check_authority_record_invariants(snap["records"]) == []
    dup_del = copy.deepcopy(snap["records"])
    dup_del.append(copy.deepcopy(dup_del[0]))
    assert check_authority_record_invariants(dup_del), (
        "duplicate delegation_id must fail"
    )

    dup_pol = copy.deepcopy(snap["records"])
    dup_pol.append(copy.deepcopy(dup_pol[1]))
    assert check_authority_record_invariants(dup_pol), "duplicate policy_id must fail"

    bad_win = copy.deepcopy(snap["records"])
    bad_win[0]["validity"]["until"] = bad_win[0]["validity"]["from"]
    assert check_authority_record_invariants(bad_win), (
        "validity.until <= from must fail"
    )

    # 7. Normative resolver & progression vectors
    vec_count = run_vectors()

    print(
        f"[ok] authority-delegation/v0 controls passed: {len(schema_files)} schemas, "
        f"2 examples ({len(snap['records'])} snapshot records), "
        f"{reject_count} structural rejects, 1 closure negative check, "
        f"3 semantic invariant checks, {vec_count} resolver/progression vectors"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

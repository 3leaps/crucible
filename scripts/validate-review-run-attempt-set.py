#!/usr/bin/env python3
"""Semantic, set-level, and execution-evidence controls for review-run-attempt (v0).

Implements the landing checks and set-level/execution-evidence rejection controls
for contract: review-journal/v0 sibling record review-run-attempt:
  1. Standalone validation + contract manifest discovery preserving entry_schema.
  2. Retry join (attempt-003 timed-out + attempt-004 completed).
  3. Amended tree under one review_id (earlier live hold stays attributable).
  4. Negative controls across schema, set, and execution-evidence layers with
     structured diagnostics (layer, pointer, code, correction) revealing no private values.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "schemas/review-journal/v0"

SENSITIVITY_ORDER = {
    "unknown": -1,
    "0-public": 0,
    "1-confidential": 1,
    "2-blinded": 2,
    "3-proprietary": 3,
    "4-personal": 4,
    "5-privileged": 5,
    "6-eyes-only": 6,
}

ACCESS_TIER_ORDER = {
    "unknown": -1,
    "public": 0,
    "internal": 1,
    "restricted": 2,
    "privileged": 3,
    "eyes-only": 4,
}

# Authoritative sensitivity -> minimum access_tier floor matching review-manifest.schema.json.
MIN_ACCESS_TIER_FOR_SENSITIVITY = {
    "unknown": {"unknown"},
    "0-public": {"public", "internal", "restricted", "privileged", "eyes-only"},
    "1-confidential": {"internal", "restricted", "privileged", "eyes-only"},
    "2-blinded": {"internal", "restricted", "privileged", "eyes-only"},
    "3-proprietary": {"restricted", "privileged", "eyes-only"},
    "4-personal": {"privileged", "eyes-only"},
    "5-privileged": {"privileged", "eyes-only"},
    "6-eyes-only": {"eyes-only"},
}

SUPPORTED_MAPPING_VERSIONS = {"v0"}

AUDIT_TO_RECOMMENDATION = {
    "pass": {"accept"},
    "pass-with-findings": {"accept-with-follow-ups"},
    "needs-info": {"no-verdict"},
    "fail": {"block", "request-changes"},
}

CANONICAL_SEATS = {
    "author",
    "cxotech",
    "entarch",
    "secrev",
    "devrev",
    "devlead",
    "qa",
    "field",
    "maintainer",
}
CUSTOM_SEAT_RE = re.compile(r"^x-[a-z0-9-]+$")
SYMBOLIC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
CANONICAL_JOURNAL_GATES = {"align", "changes", "accepted", "blocker"}
BLOCKING_RECOMMENDATIONS = {"block", "request-changes", "reject"}
CONCRETE_TREE_RE = re.compile(r"^git-tree:(sha1:[0-9a-f]{40}|sha256:[0-9a-f]{64})$")


class ValidationFinding(Exception):
    def __init__(self, layer: str, pointer: str, code: str, correction: str):
        self.layer = layer
        self.pointer = pointer
        self.code = code
        self.correction = correction
        super().__init__(f"[{layer}] {code} at {pointer}: {correction}")


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_bytes(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def parse_utc(value: str) -> dt.datetime:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValidationFinding(
            "set",
            "/timestamp",
            "invalid_utc_timestamp",
            "Supply an RFC3339 UTC timestamp ending in Z.",
        )
    return dt.datetime.fromisoformat(value[:-1] + "+00:00")


def is_valid_seat(seat: Any) -> bool:
    return isinstance(seat, str) and (
        seat in CANONICAL_SEATS or CUSTOM_SEAT_RE.fullmatch(seat) is not None
    )


def check_classification_floor(cls: dict[str, Any], pointer: str) -> None:
    sens = cls.get("sensitivity")
    tier = cls.get("access_tier")
    allowed = MIN_ACCESS_TIER_FOR_SENSITIVITY.get(sens)
    if allowed is None or tier not in allowed:
        raise ValidationFinding(
            "set",
            pointer,
            "classification_below_floor",
            "Pair sensitivity with an access_tier at or above its authoritative minimum floor.",
        )


def check_attempt_semantics(attempt: dict[str, Any]) -> None:
    """Single-record semantic checks beyond JSON Schema shape validation."""
    check_classification_floor(attempt["classification"], "/classification")

    mapping_version = attempt.get("mapping_version", "v0")
    if mapping_version not in SUPPORTED_MAPPING_VERSIONS:
        raise ValidationFinding(
            "set",
            "/mapping_version",
            "unsupported_mapping_version",
            "Use a supported mapping_version (v0) before applying recommendation or audit mappings.",
        )

    started = parse_utc(attempt["started_at"])
    ended = parse_utc(attempt["ended_at"])
    if ended < started:
        raise ValidationFinding(
            "set",
            "/ended_at",
            "ended_before_started",
            "Record ended_at at or after started_at.",
        )

    target = attempt["target"]
    if target["binding"] == "verified":
        for req_key, obs_key in (
            ("base", "observed_base"),
            ("head", "observed_head"),
            ("tree", "observed_tree"),
        ):
            if target[req_key] != target[obs_key]:
                raise ValidationFinding(
                    "set",
                    f"/target/{obs_key}",
                    "verified_anchor_mismatch",
                    "Mark target.binding as unverified when observed anchors differ from requested anchors.",
                )

    report = attempt["report"]
    counts = report.get("counts")
    if isinstance(counts, dict):
        total = counts["total"]
        for field in ("by_severity", "by_basis", "by_defect_class", "by_scope"):
            breakdown = counts.get(field)
            if isinstance(breakdown, dict):
                subtotal = sum(breakdown.values())
                if subtotal > total:
                    raise ValidationFinding(
                        "set",
                        f"/report/counts/{field}",
                        "breakdown_exceeds_total",
                        "Ensure breakdown sums do not exceed validated report.counts.total.",
                    )

    if attempt["mode"] == "audit" and report["validation"] == "pass":
        audit_outcome = report.get("audit_outcome")
        if audit_outcome is not None:
            allowed = AUDIT_TO_RECOMMENDATION[audit_outcome]
            if report["recommendation"] not in allowed:
                raise ValidationFinding(
                    "set",
                    "/report/audit_outcome",
                    "audit_recommendation_mismatch",
                    "Align report.recommendation with the documented audit_outcome mapping.",
                )


def check_execution_evidence(
    attempt: dict[str, Any], evidence: dict[str, Any] | None
) -> None:
    """Verify target.binding against complete runner execution evidence."""
    target = attempt["target"]
    if target["binding"] != "verified":
        return

    if not isinstance(evidence, dict):
        raise ValidationFinding(
            "execution-evidence",
            "/target/binding",
            "missing_execution_evidence",
            "Supply runner execution evidence keyed by (review_id, attempt_id) for every verified attempt.",
        )

    for required_key in ("actual_base", "actual_head", "actual_tree"):
        if (
            not isinstance(evidence.get(required_key), str)
            or not evidence[required_key]
        ):
            raise ValidationFinding(
                "execution-evidence",
                f"/target/{required_key}",
                "incomplete_execution_evidence",
                "Provide actual_base, actual_head, actual_tree, and explicit boolean dirty_worktree in runner evidence.",
            )
    if not isinstance(evidence.get("dirty_worktree"), bool):
        raise ValidationFinding(
            "execution-evidence",
            "/target/binding",
            "incomplete_execution_evidence",
            "Provide explicit boolean dirty_worktree in runner execution evidence.",
        )

    for obs_key, ev_key in (
        ("observed_base", "actual_base"),
        ("observed_head", "actual_head"),
        ("observed_tree", "actual_tree"),
    ):
        if target[obs_key] != evidence[ev_key]:
            raise ValidationFinding(
                "execution-evidence",
                f"/target/{obs_key}",
                "false_verified_target_moved",
                "Mark target.binding as unverified with reason target-moved when observed anchors differ from runner evidence.",
            )

    if evidence["dirty_worktree"]:
        snap = target.get("snapshot_digest")
        resolved = evidence.get("resolved_snapshot_digest")
        if not snap or snap == "unknown" or snap != resolved:
            raise ValidationFinding(
                "execution-evidence",
                "/target/snapshot_digest",
                "false_verified_dirty_snapshot",
                "Resolve target.snapshot_digest to frozen dirty-input evidence or mark target.binding unverified.",
            )


def evaluate_attempt_set(
    attempts: list[dict[str, Any]],
    *,
    evidence_by_attempt: dict[tuple[str, str], dict[str, Any]] | None = None,
    ceiling: dict[str, str] | None = None,
    gates: list[dict[str, Any]] | None = None,
    roster: dict[tuple[str, str], str] | None = None,
    milestones: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate and summarize a joined set of run-attempt records.

    Fail-closed: every verified attempt requires complete execution evidence in
    evidence_by_attempt keyed by (review_id, attempt_id); every journal gate
    requires a validated roster join keyed by (review_id, seat) -> participant_id.
    """
    deduped: dict[tuple[str, str], tuple[bytes, dict[str, Any]]] = {}
    ordered: list[dict[str, Any]] = []

    for attempt in attempts:
        check_attempt_semantics(attempt)
        raw = canonical_bytes(attempt)
        key = (attempt["review_id"], attempt["attempt_id"])
        if key in deduped:
            prev_raw, _ = deduped[key]
            if prev_raw != raw:
                raise ValidationFinding(
                    "set",
                    "/attempt_id",
                    "conflicting_attempt_id_reuse",
                    "Assign a fresh attempt_id for distinct attempt bytes; only identical re-delivery is idempotent.",
                )
            continue
        deduped[key] = (raw, attempt)
        ordered.append(attempt)

    if ceiling is not None:
        check_classification_floor(ceiling, "/ceiling")
        c_sens = SENSITIVITY_ORDER[ceiling["sensitivity"]]
        c_tier = ACCESS_TIER_ORDER[ceiling["access_tier"]]
        for attempt in ordered:
            cls = attempt["classification"]
            a_sens = SENSITIVITY_ORDER[cls["sensitivity"]]
            a_tier = ACCESS_TIER_ORDER[cls["access_tier"]]
            if cls["sensitivity"] == "unknown" or ceiling["sensitivity"] == "unknown":
                if cls["sensitivity"] != ceiling["sensitivity"]:
                    raise ValidationFinding(
                        "set",
                        "/classification",
                        "classification_exceeds_ceiling",
                        "Isolate unknown-classified attempts or raise the journal ceiling.",
                    )
            elif a_sens > c_sens or a_tier > c_tier:
                raise ValidationFinding(
                    "set",
                    "/classification",
                    "classification_exceeds_ceiling",
                    "Attempt classification must not exceed the joined journal ceiling.",
                )

    # Fail-closed execution evidence verification for every verified attempt.
    for attempt in ordered:
        if attempt["target"]["binding"] == "verified":
            if evidence_by_attempt is None:
                raise ValidationFinding(
                    "execution-evidence",
                    "/target/binding",
                    "missing_execution_evidence",
                    "Supply evidence_by_attempt keyed by (review_id, attempt_id) for every verified attempt.",
                )
            key = (attempt["review_id"], attempt["attempt_id"])
            check_execution_evidence(attempt, evidence_by_attempt.get(key))

    by_id = {(a["review_id"], a["attempt_id"]): a for a in ordered}
    for attempt in ordered:
        prior_id = attempt.get("retry_of")
        if prior_id is not None:
            if prior_id == attempt["attempt_id"]:
                raise ValidationFinding(
                    "set",
                    "/retry_of",
                    "retry_self_reference",
                    "A run attempt cannot cite itself in retry_of.",
                )
            prior = by_id.get((attempt["review_id"], prior_id))
            if prior is None:
                raise ValidationFinding(
                    "set",
                    "/retry_of",
                    "retry_target_missing",
                    "Reference an existing attempt_id within the same review_id.",
                )
            if prior["round"] != attempt["round"] or prior["seat"] != attempt["seat"]:
                raise ValidationFinding(
                    "set",
                    "/retry_of",
                    "retry_cross_round_or_seat",
                    "Link retry_of only to an earlier attempt in the same seat and round.",
                )
            if prior["target"]["tree"] != attempt["target"]["tree"]:
                raise ValidationFinding(
                    "set",
                    "/retry_of",
                    "retry_different_target_tree",
                    "Link retry_of only to an attempt on the same intended target tree.",
                )
            seen = {(attempt["review_id"], attempt["attempt_id"])}
            cursor = prior
            while cursor is not None:
                ckey = (cursor["review_id"], cursor["attempt_id"])
                if ckey in seen:
                    raise ValidationFinding(
                        "set",
                        "/retry_of",
                        "retry_cycle",
                        "Retry chains must be acyclic.",
                    )
                seen.add(ckey)
                nxt = cursor.get("retry_of")
                cursor = by_id.get((cursor["review_id"], nxt)) if nxt else None
            if parse_utc(prior["started_at"]) >= parse_utc(attempt["started_at"]):
                raise ValidationFinding(
                    "set",
                    "/retry_of",
                    "retry_not_earlier",
                    "Link retry_of only to an earlier attempt whose started_at precedes the retry.",
                )

    verified_trees_by_review: dict[str, set[str]] = {}
    for attempt in ordered:
        if attempt["target"]["binding"] == "verified":
            verified_trees_by_review.setdefault(attempt["review_id"], set()).add(
                attempt["target"]["observed_tree"]
            )

    # Validate gates against journal roster & authority before counting or folding holds.
    validated_gates: list[tuple[dt.datetime, dict[str, Any]]] = []
    if gates:
        if roster is None:
            raise ValidationFinding(
                "set",
                "/gates",
                "missing_gate_roster",
                "Provide the journal roster mapping (review_id, seat) -> participant_id to validate gate authority.",
            )
        author_participants_by_review: dict[str, set[str]] = {}
        for (r_rev, r_seat), r_part in roster.items():
            if r_seat == "author":
                author_participants_by_review.setdefault(r_rev, set()).add(r_part)

        for gate in gates:
            gate_token = gate.get("gate")
            if gate_token not in CANONICAL_JOURNAL_GATES:
                raise ValidationFinding(
                    "set",
                    "/gates/gate",
                    "invalid_gate_token",
                    "Use a canonical review-event gate token (align, changes, accepted, blocker).",
                )
            review_id = gate.get("review_id")
            if not isinstance(review_id, str) or not SYMBOLIC_ID_RE.fullmatch(
                review_id
            ):
                raise ValidationFinding(
                    "set",
                    "/gates/review_id",
                    "invalid_gate_review_id",
                    "Supply a valid symbolic review_id on every journal gate.",
                )
            seat = gate.get("seat")
            if not is_valid_seat(seat):
                raise ValidationFinding(
                    "set",
                    "/gates/seat",
                    "invalid_gate_seat",
                    "Supply a schema-valid seat on every journal gate.",
                )
            participant_ref = gate.get("participant_ref")
            if not isinstance(participant_ref, str) or not SYMBOLIC_ID_RE.fullmatch(
                participant_ref
            ):
                raise ValidationFinding(
                    "set",
                    "/gates/participant_ref",
                    "invalid_gate_participant",
                    "Supply a valid participant_ref joining to the journal roster.",
                )
            rostered_participant = roster.get((review_id, seat))
            if rostered_participant is None or rostered_participant != participant_ref:
                raise ValidationFinding(
                    "set",
                    "/gates/participant_ref",
                    "gate_unrostered_participant",
                    "Ensure every gate seat and participant_ref resolves unambiguously to the declared journal roster.",
                )
            if gate_token == "accepted" and (
                seat == "author"
                or participant_ref
                in author_participants_by_review.get(review_id, set())
            ):
                raise ValidationFinding(
                    "set",
                    "/gates/seat",
                    "author_cannot_accept_gate",
                    "Neither the author seat nor an author participant may issue an accepted journal gate.",
                )
            gate_tree = gate.get("target_tree")
            if not isinstance(gate_tree, str) or not CONCRETE_TREE_RE.fullmatch(
                gate_tree
            ):
                raise ValidationFinding(
                    "set",
                    "/gates/target_tree",
                    "gate_unverified_tree",
                    "Anchor each journal gate to a concrete typed Git tree OID.",
                )
            if gate_tree not in verified_trees_by_review.get(review_id, set()):
                raise ValidationFinding(
                    "set",
                    "/gates/target_tree",
                    "gate_cross_tree_mismatch",
                    "Anchor each journal gate to a verified target tree observed in the joined review attempts.",
                )
            gate_ts = parse_utc(gate.get("timestamp", ""))
            validated_gates.append((gate_ts, gate))

    # Chronological hold folding: sort blocking attempts and gates by UTC timestamp.
    # On equal timestamps, blocking events sort after accepted so a simultaneous
    # acceptance cannot clear a concurrent hold.
    timeline: list[tuple[dt.datetime, int, str, tuple[str, str, str], str]] = []
    validated_recommendations = 0
    for attempt in ordered:
        report = attempt["report"]
        if report["validation"] == "pass":
            validated_recommendations += 1
            rec = report["recommendation"]
            if rec in BLOCKING_RECOMMENDATIONS:
                timeline.append(
                    (
                        parse_utc(attempt["ended_at"]),
                        1,
                        "hold",
                        (
                            attempt["review_id"],
                            attempt["seat"],
                            attempt["target"]["observed_tree"],
                        ),
                        rec,
                    )
                )

    for gate_ts, gate in validated_gates:
        g_key = (gate["review_id"], gate["seat"], gate["target_tree"])
        g_token = gate["gate"]
        if g_token == "accepted":
            timeline.append((gate_ts, 0, "resolve", g_key, g_token))
        elif g_token in ("blocker", "changes"):
            timeline.append((gate_ts, 1, "hold", g_key, g_token))

    timeline.sort(key=lambda item: (item[0], item[1]))
    active_holds: dict[tuple[str, str, str], str] = {}
    for _, _, action, h_key, label in timeline:
        if action == "hold":
            active_holds[h_key] = label
        elif action == "resolve":
            active_holds.pop(h_key, None)

    remaining_holds = [
        {
            "review_id": rev_id,
            "seat": seat,
            "tree": tree,
            "recommendation": rec,
        }
        for (rev_id, seat, tree), rec in sorted(active_holds.items())
    ]

    rounds = sorted({(a["review_id"], a["round"]) for a in ordered})
    seats = sorted({a["seat"] for a in ordered})
    elapsed_sum = 0
    missing_elapsed = 0
    for attempt in ordered:
        if attempt["elapsed_ms"] == "unknown":
            missing_elapsed += 1
        else:
            elapsed_sum += attempt["elapsed_ms"]

    cycle_ms: int | str = "unknown"
    missing_milestones: list[str] = []
    if milestones is not None:
        req = milestones.get("requested")
        disp = milestones.get("disposition-relied-on")
        if req is None:
            missing_milestones.append("requested")
        if disp is None:
            missing_milestones.append("disposition-relied-on")
        if req is not None and disp is not None:
            t0 = parse_utc(req["timestamp"])
            t1 = parse_utc(disp["timestamp"])
            if t1 >= t0:
                cycle_ms = int((t1 - t0).total_seconds() * 1000)
            else:
                missing_milestones.append("milestone-order")

    return {
        "distinct_rounds": len(rounds),
        "distinct_attempts": len(ordered),
        "seats": seats,
        "validated_recommendations": validated_recommendations,
        "journal_gates": len(validated_gates),
        "measured_runner_ms": elapsed_sum,
        "missing_elapsed_count": missing_elapsed,
        "active_holds": remaining_holds,
        "cycle_ms": cycle_ms,
        "missing_milestones": missing_milestones,
    }


def expect_finding(fn, expected_layer: str, expected_code: str) -> None:
    try:
        fn()
    except ValidationFinding as err:
        if err.layer != expected_layer or err.code != expected_code:
            raise AssertionError(
                f"expected ({expected_layer}, {expected_code}), got ({err.layer}, {err.code})"
            ) from err
        return
    raise AssertionError(
        f"expected finding ({expected_layer}, {expected_code}), but check passed"
    )


def make_clean_evidence(attempt: dict[str, Any]) -> dict[str, Any]:
    t = attempt["target"]
    return {
        "actual_base": t["observed_base"],
        "actual_head": t["observed_head"],
        "actual_tree": t["observed_tree"],
        "dirty_worktree": False,
    }


def ev_for(*attempts: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (a["review_id"], a["attempt_id"]): make_clean_evidence(a)
        for a in attempts
        if a["target"]["binding"] == "verified"
    }


def run_controls() -> None:
    # Landing check 1: contract manifest preserves entry_schema while registering sibling
    manifest = json.loads((BASE / "contract.json").read_text(encoding="utf-8"))
    assert manifest["entry_schema"] == "review-manifest.schema.json"
    assert (
        manifest["object_schemas"]["review-run-attempt"]
        == "review-run-attempt.schema.json"
    )

    attempt_004 = json.loads(
        (BASE / "examples/review-run-attempt.example.json").read_text(encoding="utf-8")
    )
    attempt_003 = json.loads(
        (BASE / "examples/review-run-attempt-timeout.example.json").read_text(
            encoding="utf-8"
        )
    )
    attempt_audit = json.loads(
        (BASE / "examples/review-run-attempt-audit.example.json").read_text(
            encoding="utf-8"
        )
    )
    attempt_unverified = json.loads(
        (BASE / "examples/review-run-attempt-unverified.example.json").read_text(
            encoding="utf-8"
        )
    )
    check_attempt_semantics(attempt_audit)

    # Positive 2-blinded + internal classification floor boundary
    blinded_ok = copy.deepcopy(attempt_004)
    blinded_ok["classification"] = {
        "sensitivity": "2-blinded",
        "access_tier": "internal",
    }
    check_attempt_semantics(blinded_ok)

    # Negative 4-personal + restricted classification floor boundary
    personal_bad = copy.deepcopy(attempt_004)
    personal_bad["classification"] = {
        "sensitivity": "4-personal",
        "access_tier": "restricted",
    }
    expect_finding(
        lambda: check_attempt_semantics(personal_bad),
        "set",
        "classification_below_floor",
    )

    base_roster = {
        ("sample-catalog-review", "author"): "author-alice",
        ("sample-catalog-review", "devrev"): "reviewer-blue",
        ("sample-catalog-review", "secrev"): "reviewer-sec",
        ("other-review", "secrev"): "reviewer-sec",
    }

    # Landing check 2: retry join (attempt-003 timed-out + attempt-004 completed)
    # Also proves identical re-delivery of attempt-004 counts once.
    ev_map = ev_for(attempt_003, attempt_004)
    summary = evaluate_attempt_set(
        [attempt_003, attempt_004, copy.deepcopy(attempt_004)],
        evidence_by_attempt=ev_map,
        ceiling={"sensitivity": "1-confidential", "access_tier": "internal"},
        gates=[],
        milestones={
            "requested": {"timestamp": "2026-12-02T12:00:00Z"},
            "disposition-relied-on": {"timestamp": "2026-12-02T12:19:00Z"},
        },
    )
    assert summary["distinct_rounds"] == 1
    assert summary["distinct_attempts"] == 2
    assert summary["validated_recommendations"] == 1
    assert summary["journal_gates"] == 0
    assert summary["measured_runner_ms"] == 420000
    assert summary["cycle_ms"] == 19 * 60 * 1000

    # Missing milestone reports unknown cycle time and identifies missing evidence
    missing_m = evaluate_attempt_set(
        [attempt_003, attempt_004],
        evidence_by_attempt=ev_map,
        milestones={"requested": {"timestamp": "2026-12-02T12:00:00Z"}},
    )
    assert missing_m["cycle_ms"] == "unknown"
    assert missing_m["missing_milestones"] == ["disposition-relied-on"]

    # Landing check 3: amended tree under same review_id keeps earlier live hold attributable
    tree_a = "git-tree:sha1:" + "3" * 40
    tree_b = "git-tree:sha1:" + "4" * 40
    hold_r1 = copy.deepcopy(attempt_004)
    hold_r1["attempt_id"] = "attempt-001"
    hold_r1.pop("retry_of", None)
    hold_r1["round"] = 1
    hold_r1["seat"] = "secrev"
    hold_r1["ended_at"] = "2026-12-02T12:08:00Z"
    hold_r1["report"]["recommendation"] = "block"

    pass_r2 = copy.deepcopy(attempt_004)
    pass_r2["attempt_id"] = "attempt-002"
    pass_r2.pop("retry_of", None)
    pass_r2["round"] = 2
    pass_r2["seat"] = "secrev"
    pass_r2["target"]["tree"] = tree_b
    pass_r2["target"]["observed_tree"] = tree_b
    pass_r2["report"]["recommendation"] = "accept"

    amended_unresolved = evaluate_attempt_set(
        [hold_r1, pass_r2], evidence_by_attempt=ev_for(hold_r1, pass_r2), gates=[]
    )
    assert amended_unresolved["distinct_rounds"] == 2
    assert amended_unresolved["active_holds"] == [
        {
            "review_id": "sample-catalog-review",
            "seat": "secrev",
            "tree": tree_a,
            "recommendation": "block",
        }
    ]
    amended_with_gate = evaluate_attempt_set(
        [hold_r1, pass_r2],
        evidence_by_attempt=ev_for(hold_r1, pass_r2),
        roster=base_roster,
        gates=[
            {
                "review_id": "sample-catalog-review",
                "seat": "secrev",
                "participant_ref": "reviewer-sec",
                "target_tree": tree_b,
                "gate": "accepted",
                "timestamp": "2026-12-02T12:10:00Z",
            }
        ],
    )
    assert amended_with_gate["journal_gates"] == 1
    assert amended_with_gate["active_holds"] == [
        {
            "review_id": "sample-catalog-review",
            "seat": "secrev",
            "tree": tree_a,
            "recommendation": "block",
        }
    ]

    # Cross-review hold isolation: gate for review-B must NOT clear hold for review-A
    hold_rev_b = copy.deepcopy(hold_r1)
    hold_rev_b["review_id"] = "other-review"
    cross_rev = evaluate_attempt_set(
        [hold_r1, hold_rev_b],
        evidence_by_attempt=ev_for(hold_r1, hold_rev_b),
        roster=base_roster,
        gates=[
            {
                "review_id": "other-review",
                "seat": "secrev",
                "participant_ref": "reviewer-sec",
                "target_tree": tree_a,
                "gate": "accepted",
                "timestamp": "2026-12-02T12:10:00Z",
            }
        ],
    )
    assert cross_rev["active_holds"] == [
        {
            "review_id": "sample-catalog-review",
            "seat": "secrev",
            "tree": tree_a,
            "recommendation": "block",
        }
    ]

    # Chronological hold folding: earlier accepted gate does NOT clear a later block;
    # later blocker/changes gate reopens a previously resolved hold; reject creates a hold.
    early_accept = evaluate_attempt_set(
        [hold_r1],
        evidence_by_attempt=ev_for(hold_r1),
        roster=base_roster,
        gates=[
            {
                "review_id": "sample-catalog-review",
                "seat": "secrev",
                "participant_ref": "reviewer-sec",
                "target_tree": tree_a,
                "gate": "accepted",
                "timestamp": "2026-12-02T12:07:00Z",
            }
        ],
    )
    assert len(early_accept["active_holds"]) == 1

    reopened = evaluate_attempt_set(
        [hold_r1],
        evidence_by_attempt=ev_for(hold_r1),
        roster=base_roster,
        gates=[
            {
                "review_id": "sample-catalog-review",
                "seat": "secrev",
                "participant_ref": "reviewer-sec",
                "target_tree": tree_a,
                "gate": "accepted",
                "timestamp": "2026-12-02T12:10:00Z",
            },
            {
                "review_id": "sample-catalog-review",
                "seat": "secrev",
                "participant_ref": "reviewer-sec",
                "target_tree": tree_a,
                "gate": "blocker",
                "timestamp": "2026-12-02T12:12:00Z",
            },
        ],
    )
    assert reopened["active_holds"] == [
        {
            "review_id": "sample-catalog-review",
            "seat": "secrev",
            "tree": tree_a,
            "recommendation": "blocker",
        }
    ]

    reject_rec = copy.deepcopy(attempt_004)
    reject_rec.pop("retry_of", None)
    reject_rec["report"]["recommendation"] = "reject"
    reject_res = evaluate_attempt_set(
        [reject_rec], evidence_by_attempt=ev_for(reject_rec)
    )
    assert reject_res["active_holds"] == [
        {
            "review_id": "sample-catalog-review",
            "seat": "devrev",
            "tree": tree_a,
            "recommendation": "reject",
        }
    ]

    # Colon-delimiter tuple key collision regression control
    c1 = copy.deepcopy(attempt_003)
    c1["review_id"] = "rev:part"
    c1["attempt_id"] = "att"
    c2 = copy.deepcopy(attempt_003)
    c2["review_id"] = "rev"
    c2["attempt_id"] = "part:att"
    c2["elapsed_ms"] = 180001
    colon_res = evaluate_attempt_set([c1, c2], evidence_by_attempt=ev_for(c1, c2))
    assert colon_res["distinct_attempts"] == 2

    # Landing check 4: set-level and execution-evidence negative controls
    # 4a. Breakdown exceeds total
    bad_counts = copy.deepcopy(attempt_004)
    bad_counts["report"]["counts"]["by_severity"] = {"Low": 2}
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, bad_counts],
            evidence_by_attempt=ev_for(attempt_003, bad_counts),
        ),
        "set",
        "breakdown_exceeds_total",
    )

    # 4b. Conflicting attempt_id reuse with different bytes
    conflicting = copy.deepcopy(attempt_004)
    conflicting["elapsed_ms"] = 240001
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004, conflicting], evidence_by_attempt=ev_map
        ),
        "set",
        "conflicting_attempt_id_reuse",
    )

    # 4c. Retry lineage: wrong seat, wrong round, self-link, cycle, non-earlier start
    wrong_seat_prior = copy.deepcopy(attempt_003)
    wrong_seat_prior["seat"] = "secrev"
    expect_finding(
        lambda: evaluate_attempt_set(
            [wrong_seat_prior, attempt_004], evidence_by_attempt=ev_map
        ),
        "set",
        "retry_cross_round_or_seat",
    )
    wrong_round_prior = copy.deepcopy(attempt_003)
    wrong_round_prior["round"] = 1
    expect_finding(
        lambda: evaluate_attempt_set(
            [wrong_round_prior, attempt_004], evidence_by_attempt=ev_map
        ),
        "set",
        "retry_cross_round_or_seat",
    )
    self_retry = copy.deepcopy(attempt_004)
    self_retry["retry_of"] = self_retry["attempt_id"]
    expect_finding(
        lambda: evaluate_attempt_set(
            [self_retry], evidence_by_attempt=ev_for(self_retry)
        ),
        "set",
        "retry_self_reference",
    )
    cyc_a = copy.deepcopy(attempt_003)
    cyc_a["retry_of"] = "attempt-004"
    cyc_b = copy.deepcopy(attempt_004)
    cyc_b["retry_of"] = "attempt-003"
    expect_finding(
        lambda: evaluate_attempt_set([cyc_a, cyc_b], evidence_by_attempt=ev_map),
        "set",
        "retry_cycle",
    )
    later_prior = copy.deepcopy(attempt_003)
    later_prior["started_at"] = "2026-12-03T12:00:00Z"
    later_prior["ended_at"] = "2026-12-03T12:05:00Z"
    expect_finding(
        lambda: evaluate_attempt_set(
            [later_prior, attempt_004], evidence_by_attempt=ev_map
        ),
        "set",
        "retry_not_earlier",
    )

    # 4d. Gate validation: missing roster, invalid seat, unrostered participant, cross-tree,
    # foreign token, author seat accepted, author participant accepted under another seat, unknown tree
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "participant_ref": "reviewer-blue",
                    "target_tree": tree_a,
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "missing_gate_roster",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            roster=base_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "not-a-seat",
                    "participant_ref": "reviewer-blue",
                    "target_tree": tree_a,
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "invalid_gate_seat",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            roster=base_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "participant_ref": "impostor-99",
                    "target_tree": tree_a,
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "gate_unrostered_participant",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            roster=base_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "participant_ref": "reviewer-blue",
                    "target_tree": "git-tree:sha1:" + "9" * 40,
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "gate_cross_tree_mismatch",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            roster=base_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "participant_ref": "reviewer-blue",
                    "target_tree": tree_a,
                    "gate": "accept",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "invalid_gate_token",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            roster=base_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "author",
                    "participant_ref": "author-alice",
                    "target_tree": tree_a,
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "author_cannot_accept_gate",
    )
    author_dual_roster = {
        **base_roster,
        ("sample-catalog-review", "devrev"): "author-alice",
    }
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            roster=author_dual_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "participant_ref": "author-alice",
                    "target_tree": tree_a,
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "author_cannot_accept_gate",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_unverified],
            roster=base_roster,
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "participant_ref": "reviewer-blue",
                    "target_tree": "unknown",
                    "gate": "accepted",
                    "timestamp": "2026-12-02T12:10:00Z",
                }
            ],
        ),
        "set",
        "gate_unverified_tree",
    )

    # 4e. Attempt classification exceeds joined journal ceiling
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt=ev_map,
            ceiling={"sensitivity": "0-public", "access_tier": "public"},
        ),
        "set",
        "classification_exceeds_ceiling",
    )

    # 4f. Verified intended vs observed anchor parity (base, head, tree)
    for field, bad_val in (
        ("observed_base", "git-commit:sha1:" + "9" * 40),
        ("observed_head", "git-commit:sha1:" + "9" * 40),
        ("observed_tree", "git-tree:sha1:" + "9" * 40),
    ):
        mismatch = copy.deepcopy(attempt_004)
        mismatch["target"][field] = bad_val
        expect_finding(
            lambda m=mismatch: check_attempt_semantics(m),
            "set",
            "verified_anchor_mismatch",
        )

    # 4g. Execution-evidence: omitted/None, empty map, missing dirty_worktree, moved base/head/tree, dirty snapshot
    expect_finding(
        lambda: evaluate_attempt_set([attempt_003, attempt_004]),
        "execution-evidence",
        "missing_execution_evidence",
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004], evidence_by_attempt={}
        ),
        "execution-evidence",
        "missing_execution_evidence",
    )
    incomplete_ev = copy.deepcopy(ev_map)
    del incomplete_ev[("sample-catalog-review", "attempt-004")]["dirty_worktree"]
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004], evidence_by_attempt=incomplete_ev
        ),
        "execution-evidence",
        "incomplete_execution_evidence",
    )
    for ev_key, bad_val in (
        ("actual_base", "git-commit:sha1:" + "8" * 40),
        ("actual_head", "git-commit:sha1:" + "8" * 40),
        ("actual_tree", "git-tree:sha1:" + "8" * 40),
    ):
        moved_ev = copy.deepcopy(ev_map)
        moved_ev[("sample-catalog-review", "attempt-004")][ev_key] = bad_val
        expect_finding(
            lambda ev=moved_ev: evaluate_attempt_set(
                [attempt_003, attempt_004], evidence_by_attempt=ev
            ),
            "execution-evidence",
            "false_verified_target_moved",
        )
    dirty_ev = copy.deepcopy(ev_map)
    dirty_ev[("sample-catalog-review", "attempt-004")]["dirty_worktree"] = True
    dirty_ev[("sample-catalog-review", "attempt-004")]["resolved_snapshot_digest"] = (
        "sha256:" + "1" * 64
    )
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004], evidence_by_attempt=dirty_ev
        ),
        "execution-evidence",
        "false_verified_dirty_snapshot",
    )

    # 4h. Audit outcome / recommendation mismatch & unsupported mapping_version
    bad_audit = copy.deepcopy(attempt_audit)
    bad_audit["report"]["recommendation"] = "block"
    expect_finding(
        lambda: check_attempt_semantics(bad_audit),
        "set",
        "audit_recommendation_mismatch",
    )
    bad_mv = copy.deepcopy(attempt_audit)
    bad_mv["mapping_version"] = "v999"
    expect_finding(
        lambda: check_attempt_semantics(bad_mv),
        "set",
        "unsupported_mapping_version",
    )

    print(
        "[ok] review-run-attempt set & execution-evidence controls: "
        "4 landing checks, 28 negative controls passed"
    )


if __name__ == "__main__":
    try:
        run_controls()
    except (AssertionError, ValidationFinding) as error:
        print(f"[!!] review-run-attempt controls failed: {error}", file=sys.stderr)
        sys.exit(1)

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

AUDIT_TO_RECOMMENDATION = {
    "pass": {"accept"},
    "pass-with-findings": {"accept-with-follow-ups"},
    "needs-info": {"no-verdict"},
    "fail": {"block", "request-changes"},
}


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


def check_attempt_semantics(attempt: dict[str, Any]) -> None:
    """Single-record semantic checks beyond JSON Schema shape validation."""
    started = parse_utc(attempt["started_at"])
    ended = parse_utc(attempt["ended_at"])
    if ended < started:
        raise ValidationFinding(
            "set",
            "/ended_at",
            "ended_before_started",
            "Record ended_at at or after started_at.",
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


def check_execution_evidence(attempt: dict[str, Any], evidence: dict[str, Any]) -> None:
    """Verify target.binding against runner execution evidence."""
    target = attempt["target"]
    if target["binding"] != "verified":
        return

    observed_tree = evidence.get("actual_tree")
    if observed_tree is None or target["observed_tree"] != observed_tree:
        raise ValidationFinding(
            "execution-evidence",
            "/target/binding",
            "false_verified_target_moved",
            "Mark target.binding as unverified with reason target-moved when observed tree differs from runner evidence.",
        )

    if evidence.get("dirty_worktree", False):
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
    ceiling: dict[str, str] | None = None,
    gates: list[dict[str, Any]] | None = None,
    milestones: dict[str, dict[str, Any]] | None = None,
    evidence_by_attempt: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate and summarize a joined set of run-attempt records."""
    deduped: dict[str, tuple[bytes, dict[str, Any]]] = {}
    ordered: list[dict[str, Any]] = []

    for attempt in attempts:
        check_attempt_semantics(attempt)
        raw = canonical_bytes(attempt)
        key = (attempt["review_id"], attempt["attempt_id"])
        key_str = f"{key[0]}::{key[1]}"
        if key_str in deduped:
            prev_raw, _ = deduped[key_str]
            if prev_raw != raw:
                raise ValidationFinding(
                    "set",
                    "/attempt_id",
                    "conflicting_attempt_id_reuse",
                    "Assign a fresh attempt_id for distinct attempt bytes; only identical re-delivery is idempotent.",
                )
            continue
        deduped[key_str] = (raw, attempt)
        ordered.append(attempt)

    if ceiling is not None:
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

    if evidence_by_attempt is not None:
        for attempt in ordered:
            ev = evidence_by_attempt.get(attempt["attempt_id"])
            if ev is not None:
                check_execution_evidence(attempt, ev)

    by_id = {(a["review_id"], a["attempt_id"]): a for a in ordered}
    for attempt in ordered:
        prior_id = attempt.get("retry_of")
        if prior_id is not None:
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

    known_trees_by_review: dict[str, set[str]] = {}
    for attempt in ordered:
        known_trees_by_review.setdefault(attempt["review_id"], set()).add(
            attempt["target"]["observed_tree"]
        )

    active_holds: dict[tuple[str, str], str] = {}
    validated_recommendations = 0
    for attempt in ordered:
        report = attempt["report"]
        if report["validation"] == "pass":
            validated_recommendations += 1
            if report["recommendation"] in ("block", "request-changes"):
                active_holds[(attempt["seat"], attempt["target"]["observed_tree"])] = (
                    report["recommendation"]
                )

    resolved_holds: set[tuple[str, str]] = set()
    gate_count = 0
    for gate in gates or []:
        gate_count += 1
        review_id = gate["review_id"]
        gate_tree = gate["target_tree"]
        if gate_tree not in known_trees_by_review.get(review_id, set()):
            raise ValidationFinding(
                "set",
                "/gates/target_tree",
                "gate_cross_tree_mismatch",
                "Anchor each journal gate to a target tree observed in the joined review attempts.",
            )
        if gate.get("disposition") == "accepted":
            for hold_seat, hold_tree in list(active_holds):
                if hold_seat == gate["seat"] and hold_tree == gate_tree:
                    resolved_holds.add((hold_seat, hold_tree))

    remaining_holds = [
        {"seat": seat, "tree": tree, "recommendation": rec}
        for (seat, tree), rec in sorted(active_holds.items())
        if (seat, tree) not in resolved_holds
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
        "journal_gates": gate_count,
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
    check_attempt_semantics(attempt_audit)

    # Landing check 2: retry join (attempt-003 timed-out + attempt-004 completed)
    # Also proves identical re-delivery of attempt-004 counts once.
    summary = evaluate_attempt_set(
        [attempt_003, attempt_004, copy.deepcopy(attempt_004)],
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
    hold_r1["report"]["recommendation"] = "block"

    pass_r2 = copy.deepcopy(attempt_004)
    pass_r2["attempt_id"] = "attempt-002"
    pass_r2.pop("retry_of", None)
    pass_r2["round"] = 2
    pass_r2["seat"] = "secrev"
    pass_r2["target"]["tree"] = tree_b
    pass_r2["target"]["observed_tree"] = tree_b
    pass_r2["report"]["recommendation"] = "accept"

    amended_unresolved = evaluate_attempt_set([hold_r1, pass_r2], gates=[])
    assert amended_unresolved["distinct_rounds"] == 2
    assert amended_unresolved["active_holds"] == [
        {"seat": "secrev", "tree": tree_a, "recommendation": "block"}
    ]
    # Authoritative disposition on tree_b resolves only tree_b, leaving tree_a hold attributed
    amended_with_gate = evaluate_attempt_set(
        [hold_r1, pass_r2],
        gates=[
            {
                "review_id": "sample-catalog-review",
                "seat": "secrev",
                "target_tree": tree_b,
                "disposition": "accepted",
            }
        ],
    )
    assert amended_with_gate["journal_gates"] == 1
    assert amended_with_gate["active_holds"] == [
        {"seat": "secrev", "tree": tree_a, "recommendation": "block"}
    ]

    # Landing check 4: set-level and execution-evidence negative controls
    # 4a. Breakdown exceeds total
    bad_counts = copy.deepcopy(attempt_004)
    bad_counts["report"]["counts"]["by_severity"] = {"Low": 2}
    expect_finding(
        lambda: evaluate_attempt_set([attempt_003, bad_counts]),
        "set",
        "breakdown_exceeds_total",
    )

    # 4b. Conflicting attempt_id reuse with different bytes
    conflicting = copy.deepcopy(attempt_004)
    conflicting["elapsed_ms"] = 240001
    expect_finding(
        lambda: evaluate_attempt_set([attempt_003, attempt_004, conflicting]),
        "set",
        "conflicting_attempt_id_reuse",
    )

    # 4c. Retry citing another round or seat
    wrong_seat_prior = copy.deepcopy(attempt_003)
    wrong_seat_prior["seat"] = "secrev"
    expect_finding(
        lambda: evaluate_attempt_set([wrong_seat_prior, attempt_004]),
        "set",
        "retry_cross_round_or_seat",
    )
    wrong_round_prior = copy.deepcopy(attempt_003)
    wrong_round_prior["round"] = 1
    expect_finding(
        lambda: evaluate_attempt_set([wrong_round_prior, attempt_004]),
        "set",
        "retry_cross_round_or_seat",
    )

    # 4d. Gate anchored to a different tree
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            gates=[
                {
                    "review_id": "sample-catalog-review",
                    "seat": "devrev",
                    "target_tree": "git-tree:sha1:" + "9" * 40,
                    "disposition": "accepted",
                }
            ],
        ),
        "set",
        "gate_cross_tree_mismatch",
    )

    # 4e. Attempt classification exceeds joined journal ceiling
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            ceiling={"sensitivity": "0-public", "access_tier": "public"},
        ),
        "set",
        "classification_exceeds_ceiling",
    )

    # 4f. Execution-evidence: false verified binding on moved target
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt={
                "attempt-004": {"actual_tree": "git-tree:sha1:" + "8" * 40}
            },
        ),
        "execution-evidence",
        "false_verified_target_moved",
    )

    # 4g. Execution-evidence: false verified binding on dirty worktree without resolved snapshot
    expect_finding(
        lambda: evaluate_attempt_set(
            [attempt_003, attempt_004],
            evidence_by_attempt={
                "attempt-004": {
                    "actual_tree": tree_a,
                    "dirty_worktree": True,
                    "resolved_snapshot_digest": "sha256:" + "1" * 64,
                }
            },
        ),
        "execution-evidence",
        "false_verified_dirty_snapshot",
    )

    # 4h. Audit outcome / recommendation mismatch
    bad_audit = copy.deepcopy(attempt_audit)
    bad_audit["report"]["recommendation"] = "block"
    expect_finding(
        lambda: check_attempt_semantics(bad_audit),
        "set",
        "audit_recommendation_mismatch",
    )

    print(
        "[ok] review-run-attempt set & execution-evidence controls: "
        "4 landing checks, 9 negative controls passed"
    )


if __name__ == "__main__":
    try:
        run_controls()
    except (AssertionError, ValidationFinding) as error:
        print(f"[!!] review-run-attempt controls failed: {error}", file=sys.stderr)
        sys.exit(1)

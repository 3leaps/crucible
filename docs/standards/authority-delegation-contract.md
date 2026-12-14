---
title: "Authority Delegation Contract"
description: "Portable data contract for standing delegation grants, escalation policies, deterministic candidate eligibility, and durable step progression"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-12-14"
maintainer: "core-standards"
reviewers: ["architecture", "security"]
approvers: ["lead-maintainer"]
tags: ["authority-delegation", "governance", "escalation", "contract"]
content_license: "CC0"
relatedDocs:
  - "docs/standards/org-roster-contract.md"
  - "docs/standards/approval-decision-contract.md"
  - "docs/standards/action-grant-contract.md"
  - "docs/decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md"
  - "docs/decisions/DDR-0006-org-roster-identifiers-and-invariants.md"
audience: "implementers"
---

# Authority Delegation Contract

**Proposed v0.** `contract: authority-delegation/v0` defines portable,
individually addressable records for standing delegation grants and ordered
escalation policies, together with normative candidate-eligibility and durable
step-progression rules over a companion `contract: org-roster/v0` roster. It
leaves `proposed` once an independent resolver outside this repository passes
the committed normative vectors and a real organisational roster is authored as
conforming records.

## Scope and boundaries

`authority-delegation/v0` describes **who may act on a bounded scope of actions
and resources, how approval authority widens over time when the designated
party cannot act, and when an escalation chain settles**. It does **not** carry:

- Organisational parties, units, memberships, reporting lines, or availability
  windows (defined by [Org Roster Contract](org-roster-contract.md); referenced
  one-way by exact schema ID).
- Signed approval evidence or bounded runtime execution grants (defined by
  [Approval Decision Contract](approval-decision-contract.md) and
  [Action Grant Contract](action-grant-contract.md)). A `decision_ref` pointer
  inside a delegation record grants no authority by itself.
- Resource ownership, stewardship, or usage assignments (`owner` / `steward` /
  `user` belong in a separate governance contract or profile; see
  [ADR-0022](../decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md)).
- Business calendars, notify-only steps, or parallel approval groups (deferred
  beyond `v0`).

## Wire documents and cross-family schema closure

Resolve `contract: authority-delegation/v0` through its local
[`schemas/authority-delegation/v0/contract.json`](../../schemas/authority-delegation/v0/contract.json)
manifest (`status: "proposed"`). Validation MUST run offline under Draft 2020-12
`id-strict` resolution against the complete local vendored closure of **both**
`schemas/authority-delegation/v0/` and `schemas/org-roster/v0/`. Omitting
`org-roster/v0` from the schema closure MUST fail compilation.

| Schema                           | `record_type`       | Purpose                                                                |
| -------------------------------- | ------------------- | ---------------------------------------------------------------------- |
| `common.schema.json`             | _(shared defs)_     | `action-list`, `resource-selector`, `decision-ref`                     |
| `delegation.schema.json`         | `delegation`        | Bounded transfer of authority over actions, resources, and time window |
| `escalation-policy.schema.json`  | `escalation-policy` | Ordered escalation steps, `allowed_party_kinds`, fail-closed fallback  |
| `authority-record.schema.json`   | _(entry union)_     | Entry schema over any single authority record                          |
| `authority-snapshot.schema.json` | _(container)_       | Point-in-time (`as_of`) snapshot of individually valid records         |

### Structural invariants

- **Bounded delegations:** Every `delegation` MUST carry either `validity.until`
  or `review_by` (or both). `expired` is computed from `validity` against the
  evaluation instant and MUST NOT be stored as `status`.
- **Re-delegation bounds:** `redelegation.allowed: true` requires `max_depth`
  in `1..3`; `redelegation.allowed: false` forbids `max_depth`.
- **Agent-seat delegate limits:** When `delegate.kind` is `agent_seat`,
  `agent_limits` is required (default-deny: `requires_human_confirmation` is
  required; optional `max_uses` and `excluded_actions`) and
  `redelegation.allowed` MUST be `false`.
- **No legal-entity delegate or approver:** `delegate.kind` cannot be
  `legal_entity`, and `escalation-policy.allowed_party_kinds` permits only
  `human` and `agent_seat`. Legal entities act through capable human
  representatives.
- **No fail-open fallback:** `escalation-policy.fallback.outcome` is closed to
  `deny` or `hold`. There is no `approve` fallback.
- **Explicit separation of duties:** `exclude_requester` is a required boolean
  on every `escalation-policy`.
- **Non-agent approval record:** `delegation.approval.approved_by` MUST be a
  `human` or `legal_entity` (`non-agent-party-ref`).

### Consumer-enforced record invariants

1. **Per-type record ID uniqueness:** `delegation_id` MUST be unique across all
   `delegation` records, and `policy_id` MUST be unique across all
   `escalation-policy` records in a snapshot or store.
2. **Time-window ordering:** `validity.until` (when present) and `review_by`
   (when present) MUST be strictly after `validity.from`.
3. **No amplification:** A delegate MUST NOT exercise authority the grantor does
   not hold at the enforcement point. Standing delegation records may live in a
   store, but enforcement points MUST verify issuer authority, authenticated
   record integrity, scope, validity window, and `max_uses` before issuing a
   per-action grant.

## Normative eligibility and policy selection

Before evaluating any step or candidate, a resolver MUST validate the roster
and authority records and select the governing policy:

1. **Roster, request-party, and unit-tree integrity (fail-closed):** The roster
   MUST satisfy the consumer invariants of
   [Org Roster Contract](org-roster-contract.md) (per-type unique record IDs,
   single declared organisation root unit with no `parent_unit`, acyclic
   `parent_unit` paths to that root, and no dangling parents including a removed
   `locked_off` ancestor), authority records MUST satisfy unique
   `delegation_id`/`policy_id` and `validity.until > validity.from`, and both
   `request.requester` and `request.designated` MUST resolve to existing roster
   parties whose roster `kind` matches the request reference. Any violation MUST
   fail closed (`invalid_roster`, `malformed_unit_ancestry`,
   `invalid_authority_records`, or `invalid_request_party`) before candidate
   eligibility is computed. All requester comparisons use canonical roster
   `party_id`.
2. **Policy selection (exactly one):** Filter active `escalation-policy` records
   whose `applies_to.actions` includes `request.action` and whose
   `applies_to.resources` matches `request.resource`.
   - Zero matches MUST fail closed with `policy_not_found`.
   - More than one match MUST fail closed with `policy_ambiguous`.
3. **Step target resolution:** Each step in `policy.steps` resolves a target to
   zero or more candidate party references at evaluation instant `at`:
   - `designated`: the `request.designated` party.
   - `party`: the explicitly named `target.party`.
   - `supervisor`: walks `target.levels` (`1..5`) hops up active
     `reporting-line` records effective at `at` starting from
     `request.designated`, filtering by `line_kind == "primary"` when
     `target.line_kind` is `"primary"` or omitted, or all line kinds when
     `"any"`.
   - `delegate`: follows active `delegation` records effective at `at` from
     `request.designated` matching `request.action` and `request.resource`
     (requiring `approval` when `target.require_approved == true`). Every
     grantor along the chain MUST be an active `human` in the roster (never
     `inactive`, `retired`, unknown, or — when `exclude_requester == true` —
     the requester). When `redelegation.allowed == true` for a non-agent
     delegate, re-delegation depth is bounded monotonically by
     `min(remaining_budget, sub_grant.max_depth)` so no sub-grant can extend an
     earlier grant's `max_depth`.
   - `unit`: active `membership` records effective at `at` for `target.unit_id`
     whose `capacity` matches `target.select` (`lead`, `deputy`, or
     `any_member` covering `lead`, `deputy`, and `member`).
4. **Candidate eligibility:** For each candidate party reference, look up the
   party in the roster at instant `at` and evaluate in order:
   - Party missing from roster → ineligible (`unknown_party`).
   - Party `kind` is taken from the roster record, not the reference; if
     `ref.kind != party.kind` → ineligible (`party_kind_mismatch`).
   - Party `status != "active"` → ineligible (`party_not_active`).
   - Roster `party.kind` not in `policy.allowed_party_kinds` → ineligible
     (`kind_not_allowed`).
   - `policy.exclude_requester == true` and candidate equals `request.requester`
     → ineligible (`is_requester`).
   - Active availability window covers `at` (`from <= at < until`, or open-ended
     `from <= at`) → ineligible (`unavailable`).
   - **Agent-seat checks (`party.kind == "agent_seat"`):**
     a. **Requester-affiliated agent exclusion:** When
     `policy.exclude_requester == true`, if the agent seat's
     `accountable_party` or `operated_by.party` equals `request.requester`, the
     agent is ineligible (`requester_affiliated_agent`).
     b. **Most-restrictive `agent_approval` inheritance:** Every active
     membership unit of the agent at `at`, plus `policy.governing_unit` (if
     set), plus the targeted `unit_id` (for a `unit` step) MUST resolve to
     effective `allowed`. An unset root path defaults to `default_off`;
     `locked_off` on any ancestor wins and cannot be relaxed. If no units are
     consulted or any consulted unit is not `allowed`, the agent is ineligible
     (`agent_approval_off`).
     c. **Admitting direct delegation required across all candidate paths:** For
     `v0`, an agent seat is admitted **only** when it holds an authenticated,
     active, in-scope direct `delegation` covering `request.action`,
     `request.resource`, and `at`, granted by an `active` `human` party in the
     roster who is reached by at least one step target of the governing policy
     for this request (ignoring availability) and is never `request.requester`
     when `exclude_requester == true` — regardless of whether the agent was
     reached via `designated`, `party`, `unit`, `supervisor`, or `delegate`.
     Absence of such an admitting direct delegation → ineligible
     (`missing_agent_delegation`).
     d. **Agent limits and provisional confirmation:** If `request.action` is in
     `agent_limits.excluded_actions` → ineligible (`excluded_by_agent_limits`).
     If `agent_limits.max_uses` is set and `uses_consumed >= max_uses` →
     ineligible (`agent_max_uses_exceeded`). When eligible and
     `agent_limits.requires_human_confirmation == true`, the candidate is marked
     **provisional** across all candidate paths. A provisional agent approval
     MUST be confirmed by a **confirmer**: a `human` party who is eligible to
     approve in the same evaluation in their own right and is never
     `request.requester`. Under an agent-only policy (`allowed_party_kinds:
["agent_seat"]`), no human is eligible in their own right, so a provisional
     agent approval has no confirmer and cannot be confirmed (fail-safe).

## Normative monotone widening and durable progression

1. **Step skipping and monotone widening:** Walk `policy.steps` in order at
   evaluation instant `at` with cumulative open time `t = 0`:
   - If a step has zero eligible candidates, it is skipped immediately
     (`opens_at_s: null`) and does not advance `t`.
   - If a step has one or more eligible candidates, it opens at `opens_at_s = t`
     and advances `t` by `step.wait_seconds`.
   - At elapsed time `elapsed_seconds`, `approvers_now` is the union of eligible
     candidates from all opened steps with `opens_at_s <= elapsed_seconds`
     (monotone widening).
2. **Chain end and fallback:** Let `chain_ends_at_s = min(t, max_total_seconds)`
   when `max_total_seconds` is set, else `t` (`0` if every step was skipped).
   When `elapsed_seconds >= chain_ends_at_s`, the chain is exhausted:
   `approvers_now` becomes empty and `fallback.outcome` (`deny` or `hold`)
   applies.
3. **Durable progression (no withdrawn step times or reopened terminal outcomes):**
   Consumers MUST persist each step opening time (`opens_at_s`) and skip, the
   terminal outcome (`approved`, `deny`, or `hold`), and the immutable inputs
   needed to replay the decision. Later evaluations MUST start from the
   persisted state:
   - A recorded step opening fixes **when** the step opened (`opens_at_s`) and a
     recorded skip stays skipped; neither is withdrawn or re-timed when roster
     availability changes later.
   - Candidates of an already-opened step MUST still be re-evaluated against
     current roster state at `at`; anyone who is no longer eligible (for
     example, a party who has since been `retired`) leaves `approvers_now` and
     `confirmers_now`. If an opened step is left with zero eligible candidates,
     its recorded `opens_at_s` stands and the chain continues from
     `opens_at_s + wait_seconds`.
   - Once a terminal outcome is recorded — including an immediate
     `fallback: deny` at `t = 0` when all steps were skipped — later changes to
     roster availability, memberships, or delegations MUST NOT reopen the
     settled request.

## Normative vectors and repository controls

Committed normative eligibility and progression vectors live in
[`schemas/authority-delegation/v0/vectors/resolver-vectors.json`](../../schemas/authority-delegation/v0/vectors/resolver-vectors.json)
(33 vectors covering monotone widening, immediate skip, requester exclusion,
`hold` fallback, `max_total_seconds` cap, `require_approved`, missing and
ambiguous policy failure, reopened-denial prevention, dangling parent, removed
`locked_off` ancestor, cyclic ancestry, `default_off` pool blocking, agent
direct-delegation admission and confirmation across all 5 target kinds,
`excluded_actions`, `max_uses`, up-front `invalid_request_party` for unknown or
mislabelled `requester`/`designated`, candidate `party_kind_mismatch`,
requester/unknown/inactive/outsider grantor rejection, requester-affiliated
agent exclusion, provisional confirmer selection, monotonic re-delegation depth
bounds, non-withdrawal of persisted step times, and removal of retired
approvers from opened steps). Repository harness controls run in
`scripts/test-authority-delegation-controls.py` (`make lint-contracts-1`).

## Security and privacy considerations

- **Fail-closed enforcement:** Consumers MUST reject incomplete roster inputs,
  dangling or cyclic unit ancestry, missing or overlapping policies, and
  unverified agent delegations before admitting any candidate.
- **No unsigned authority:** `delegation.approval.decision_ref` is an evidence
  pointer only; enforcement points MUST verify issuer authority and
  cryptographic signatures independently at the `approval-decision/v0` /
  `action-grant/v0` boundary.
- **Separate runtime-attestation populations:** Runtime attestation (for
  example, action `attest-runtime` on resource kind `seat`) should target a
  dedicated operators pool distinct from general approval pools unless policy
  explicitly joins them.
- **Public surface hygiene:** Keep real organisational rosters, delegation
  tables, and escalation policies out of public repositories; examples use
  synthetic placeholder entities only.

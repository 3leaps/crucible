---
id: "DDR-0006"
title: "Org Roster Identifiers, Structural Invariants, and Closed Vocabularies"
status: "proposed"
date: "2026-12-11"
last_updated: "2026-12-11"
deciders: ["@3leapsdave", "cxotech", "entarch"]
scope: "schemas/org-roster/v0/"
tags: ["org-roster", "schemas", "identifiers", "invariants"]
---

# DDR-0006: Org Roster Identifiers, Structural Invariants, and Closed Vocabularies

## Status

**Proposed.** Documents the schema-level identifier grammar, typed references,
and structural invariants chosen for `contract: org-roster/v0`.

## Context

`org-roster/v0` records must be validated both one file at a time and inside
point-in-time `roster-snapshot` bundles under offline Draft 2020-12 schema
validation (`id-strict`), without leaking personal HR data or allowing silent
role confusion between humans, legal entities, and agent seats.

## Decision

1. **Typed `party-ref` (`{kind, id}`).**
   References carry `kind` (`human`, `agent_seat`, `legal_entity`) alongside
   `id` so single-record schemas can enforce party-kind boundaries (for example,
   forbidding an `agent_seat` as `accountable_party` or `operated_by.party`)
   without requiring cross-file resolution.
2. **Reserved identifier prefixes.**
   `run-` is forbidden on all party IDs. `agent-` is required on every
   `agent_seat` and forbidden on `human` and `legal_entity`, matching existing
   estate conventions.
3. **Strict RFC 3339 instants (microsecond precision) and half-open windows.**
   All timestamps require full date, time, explicit UTC offset (`Z` or
   `±HH:MM`), and at most six fractional digits (microsecond precision); bare
   dates and sub-microsecond precision are rejected structurally so schema
   admission matches exact microsecond comparison. Effective and availability
   windows are half-open `[from, until)`.
4. **Coarse unavailability without free text.**
   `availability.unavailability` is a closed 4-value enum (`planned_absence`,
   `unplanned_absence`, `unreachable`, `suspended`) with no free-text reason
   field. Open-ended windows require `review_by` structurally via `anyOf`.
5. **Single current `operated_by` on `agent_seat`.**
   `operated_by` is a required tagged union (`kind: "party"` with
   `non-agent-party-ref`, or `kind: "unit"` with `unit_id`). Shared operational
   responsibility is modelled as a single accountable operating unit; prior
   operator assignments are preserved through versioned `roster-snapshot`
   revisions.

## Consequences

- Structural invariants fail fast at single-record validation time under
  `goneat validate data --schema-resolution id-strict`.
- Cross-record invariants (acyclic resolved unit ancestry, `locked_off`
  non-relaxation, window ordering, single active unit lead, acyclic primary
  reporting forest, and active-agent primary reporting line) remain explicit
  consumer-enforced rules exercised by `scripts/test-org-roster-controls.py`.

---
id: "ADR-0022"
title: "Separate Org Roster and Authority Delegation as Companion Proposed Contracts"
status: "proposed"
date: "2026-12-11"
last_updated: "2026-12-11"
deciders:
  - "@3leapsdave"
  - "cxotech"
  - "entarch"
scope: "Crucible foundation / organisational roster and delegation contracts"
tags:
  ["org-roster", "authority-delegation", "governance", "interchange-contract"]
relates-to:
  - "crucible DDR-0006 (org-roster identifiers and invariants)"
  - "crucible ADR-0008 (project-work contract)"
  - "crucible ADR-0011 (segmented-snapshot contract)"
---

# ADR-0022: Separate Org Roster and Authority Delegation as Companion Proposed Contracts

## Status

**Proposed.** Establishes the two-family boundary between
`contract: org-roster/v0` (slow-moving organisational structure, delivered first
as a standalone proposed contract) and the planned companion
`contract: authority-delegation/v0` (delegation grants and escalation policies,
to be proposed separately).

## Context

Organisational reporting, unit membership, and availability change at a
different cadence and serve broader consumers (such as structured org charts and
directory projections) than approval escalation policies and standing delegation
grants. Existing contracts cover adjacent but distinct concerns:

- `seat-spheres/v0` models a seat's delegated subjects and thin local coverage,
  not effective-dated organisational structure or multi-step escalation chains.
- `approval-decision/v0` and `action-grant/v0` carry signed evidence of a
  decision and bounded runtime execution grants, not roster eligibility.

Resource ownership, stewardship, and usage assertions also differ in lifecycle
and legal meaning from operational authority to act.

## Decision

1. **Two companion contract families with one-way dependency.**
   Define `contract: org-roster/v0` (`schemas/org-roster/v0/`) independently of
   the planned `contract: authority-delegation/v0` contract. When proposed,
   `authority-delegation/v0` will reference `contract:org-roster/v0/common.schema.json`
   by exact schema ID resolved through a complete local vendored schema closure.
   `org-roster/v0` carries no reverse reference and ships independently first.
2. **Keep `seat-spheres/v0` thin.**
   Do not fold organisational rosters or escalation chains into
   `seat-spheres/v0`, and do not infer implicit escalation chains from its
   fields. Consumers project between contracts only through explicit verified
   crosswalks.
3. **Exclude resource ownership / stewardship (`accountability`).**
   Resource owner, steward, and user assignments belong in a separate
   governance contract or profile rather than `org-roster/v0` or
   `authority-delegation/v0`.
4. **Distinct runtime operation vs. supervision.**
   Every `agent_seat` records both `accountable_party` (answerable for actions)
   and `operated_by` (provisions and operates runtime, single current reference;
   history is preserved via versioned roster snapshots). Populations that attest
   runtime and populations that approve actions default to separate pools unless
   policy explicitly points them at the same unit.
5. **Fail-closed `agent_approval` inheritance.**
   Unit-level `agent_approval` (`allowed` / `default_off` / `locked_off`)
   inherits down the unit tree; an unset root path defaults to `default_off`,
   `locked_off` cannot be relaxed by descendants, dangling or cyclic ancestry
   fails closed, and every consulted unit (all active membership units,
   including pools, plus any governing unit) must resolve to effective
   `allowed`.

## Consequences

- `org-roster/v0` can be adopted and validated standalone without committing to
  escalation-policy or resolver semantics.
- Consumers requiring deterministic approval resolution will adopt the planned
  `authority-delegation/v0` contract on top of a pinned `org-roster/v0`
  revision.
- Both families remain `proposed` until backed by real authored roster records
  and an independent external resolver passing the normative vectors.

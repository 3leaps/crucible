---
title: "Org Roster Contract"
description: "Portable data contract for organisational parties, units, memberships, reporting lines, and availability windows"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-12-11"
maintainer: "core-standards"
reviewers: ["architecture", "security"]
approvers: ["lead-maintainer"]
tags: ["org-roster", "governance", "contract"]
content_license: "CC0"
relatedDocs:
  - "docs/standards/seat-spheres-model.md"
  - "docs/decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md"
  - "docs/decisions/DDR-0006-org-roster-identifiers-and-invariants.md"
audience: "implementers"
---

# Org Roster Contract

**Proposed v0.** `contract: org-roster/v0` defines portable, individually
addressable records for organisational structure: parties, units, effective-dated
memberships, reporting lines, and coarse unavailability windows. It leaves
`proposed` once a consumer authors a real roster as conforming records and an
independent consumer validates them against this contract.

## Scope and boundaries

`org-roster/v0` describes **who is in an organisation, how units are structured,
who reports to whom, and when a party is unavailable**. It does **not** carry:

- Authentication, signing, or credential material (use `approval-decision/v0`
  and `action-grant/v0` for signed decisions and bounded runtime grants).
- Personal or human-resources data (no birth dates, contact details,
  compensation, health information, or free-text absence reasons).
- Resource ownership, stewardship, or usage assignments (governed by a separate
  contract or profile; see [ADR-0022](../decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md)).
- Delegation grants or escalation chains (defined by the companion
  [Authority Delegation Contract](authority-delegation-contract.md), which
  references `org-roster/v0` one way).

## Wire documents

Resolve `contract: org-roster/v0` through its local
[contract manifest](../../schemas/org-roster/v0/contract.json). Records may be
stored one file per record or exchanged together in a `roster-snapshot`. Every
record carries `"contract: org-roster/v0"` in `capabilities`.

| Record / Schema               | `record_type`    | Purpose                                                                                           |
| ----------------------------- | ---------------- | ------------------------------------------------------------------------------------------------- |
| `party.schema.json`           | `party`          | A `human`, `agent_seat`, or `legal_entity`                                                        |
| `unit.schema.json`            | `unit`           | An `organization`, `department`, `team`, `pool`, or `other` unit                                  |
| `membership.schema.json`      | `membership`     | Effective-dated assignment of a party to a unit (`lead`, `deputy`, `member`)                      |
| `reporting-line.schema.json`  | `reporting-line` | Effective-dated `primary` or `secondary` supervisor relationship                                  |
| `availability.schema.json`    | `availability`   | Coarse unavailability window (`planned_absence`, `unplanned_absence`, `unreachable`, `suspended`) |
| `roster-record.schema.json`   | _(union)_        | Entry schema over any single roster record                                                        |
| `roster-snapshot.schema.json` | _(container)_    | Point-in-time (`as_of`) snapshot of individually valid records                                    |

## Normative structural invariants

1. **Party kinds and identifiers.** `party.kind` is closed: `human`,
   `agent_seat`, or `legal_entity`. The `run-` prefix is reserved for bounded
   runs and is never a party identifier. The `agent-` prefix is required on
   every `agent_seat` and forbidden on `human` and `legal_entity`.
2. **Agent seat accountability and operation.** An `agent_seat` is never a legal
   party (`legal_capacity` is forbidden). Every `agent_seat` MUST declare both:
   - `accountable_party`: a `human` or `legal_entity` answerable for the seat's
     actions (never another `agent_seat`), and
   - `operated_by`: a `human`, `legal_entity`, or `unit` that provisions and
     operates the seat's runtime (never an `agent_seat` and never the seat
     itself).
     The two relations are distinct: `accountable_party` and the seat's primary
     reporting supervisor may also differ. Neither `accountable_party` nor
     `operated_by` may appear on a `human` or `legal_entity`.
3. **Human legal capacity.** `legal_capacity` (`full`, `limited`,
   `undetermined`) is optional and permitted on `human` records only. Consumers
   enforcing legal-capacity requirements MUST fail closed whenever
   `legal_capacity` is absent or not `full`.
4. **Coarse, reviewable unavailability.** Absence of an active `availability`
   record means available. Only the closed `unavailability` enum is stored (no
   free-text reason field). Every `availability` record MUST specify either a
   bounded `window.until` or an explicit `review_by` instant.
5. **Time representation.** All instants are strict RFC 3339 timestamps with `Z`
   or a numeric UTC offset and at most six fractional digits (microsecond
   precision); bare dates and sub-microsecond precision (`>6` fractional digits)
   are rejected structurally. Validity windows are half-open `[from, until)`
   evaluated in UTC (`at < from` is inactive, `at == from` is active,
   `at >= until` is inactive).

## Consumer-enforced semantic invariants

JSON Schema validates single records; consumers MUST enforce the following
cross-record invariants before relying on any roster snapshot or record set:

1. **Identifier uniqueness and referential integrity.** Record identifiers MUST
   be unique per record type within a roster record set or snapshot (`party_id`
   for parties, `unit_id` for units, `membership_id` for memberships, `line_id`
   for reporting lines, and `window_id` for availability windows). A typed
   `party-ref` (`{kind, id}`) is scoped to the single trusted roster in which it
   occurs and has no estate-wide scope on its own; consumers passing a reference
   across roster boundaries MUST carry the roster identity and revision
   separately. Every `party`
   reference (`party`, `subordinate`, `supervisor`, `declared_by`,
   `accountable_party`, `operated_by.party`) MUST resolve to an existing party
   of matching `kind`. Every `unit_id`, `parent_unit`, and
   `operated_by.unit_id` MUST resolve to an existing unit. Any
   `unit.legal_entity` MUST resolve to a party with `kind: "legal_entity"`.
   `operated_by` MUST NEVER name the seat itself.
2. **Window ordering.** Whenever `until` is present on a `window`, `until` MUST
   be strictly after `from`.
3. **Organisation root, unit hierarchy, and `agent_approval` inheritance.**
   - A roster record set or snapshot MUST declare **exactly one** organisation
     root: a unit with `unit_kind: "organization"` and no `parent_unit`. Zero
     roots, multiple parentless `organization` units, or any non-`organization`
     unit omitting `parent_unit` is a semantic error and MUST fail closed
     before any eligibility decision.
   - `parent_unit` links MUST be acyclic and every unit MUST resolve through an
     unbroken chain of existing parents to that single declared organisation
     root. A dangling or cyclic parent is a semantic error and MUST fail closed.
   - A unit's `status` (`inactive` or `retired`) NEVER relaxes `agent_approval`
     inheritance down the tree: `locked_off` and `default_off` continue to
     govern all descendants regardless of an ancestor's status.
   - `agent_approval` (`allowed`, `default_off`, `locked_off`) inherits down the
     unit tree. An unset path from the organisation root resolves to effective
     `default_off` (the root unit may explicitly set any of the three values).
   - `locked_off` on any ancestor wins: a descendant declaring `allowed` or
     `default_off` beneath a `locked_off` ancestor is a semantic error.
     Removing an ancestor carrying `locked_off`, or dropping `parent_unit` on a
     non-root unit, MUST fail closed and MUST NEVER leave a descendant
     effectively `allowed`.
   - When evaluating whether an agent seat is permitted under unit policy, every
     consulted unit (all of the seat's in-force membership units, including
     pools, plus any policy governing unit) MUST resolve to effective `allowed`.
     Most restrictive wins; if no units are consulted, effective `default_off`
     applies. Consumers MUST recheck the resolved path against current trusted
     inputs when an act is finalised.
4. **Status effects, membership, and reporting-line uniqueness.** A membership
   or reporting line whose subject party (`party`, `subordinate`, or
   `supervisor`) is not `status: "active"` does NOT count as in force for
   eligibility, lead uniqueness, or active-agent reporting checks. At any
   evaluation instant:
   - Each unit has at most one active in-force `lead` membership (held by an
     `active` party).
   - In-force primary reporting lines (`line_kind: "primary"`, active record,
     active parties) form an acyclic forest with at most one primary supervisor
     per subordinate.
   - No party may supervise itself (`subordinate.id != supervisor.id`).
   - Every active `agent_seat` MUST have an in-force primary reporting line to
     an `active` supervisor.

## Privacy and disclosure

Even though this contract is public, instance data (an organisation's roster,
memberships, and availability windows) is sensitive. Producers and consumers
MUST minimise disclosure, authorise availability writers by policy, and apply
deployment-appropriate access and publication controls outside the schema.

## Verification

Run the repository controls with:

```sh
python3 scripts/test-org-roster-controls.py
```

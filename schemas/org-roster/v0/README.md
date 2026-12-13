# `org-roster/v0` (Proposed)

Proposed data contract (`contract: org-roster/v0`) for organisational parties,
units, memberships, reporting lines, and availability windows.

See [`docs/standards/org-roster-contract.md`](../../../docs/standards/org-roster-contract.md)
for normative semantics and [`docs/decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md`](../../../docs/decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md)
and [`docs/decisions/DDR-0006-org-roster-identifiers-and-invariants.md`](../../../docs/decisions/DDR-0006-org-roster-identifiers-and-invariants.md)
for design decisions.

| File | Purpose |
| --- | --- |
| `contract.json` | Contract manifest (`status: proposed`) |
| `common.schema.json` | Shared identifiers, typed party refs, RFC 3339 instants, windows, and operator refs |
| `party.schema.json` | Human, agent seat (`accountable_party` + `operated_by`), or legal entity |
| `unit.schema.json` | Organisation, department, team, pool, or other unit with inherited `agent_approval` |
| `membership.schema.json` | Effective-dated party assignment to a unit with capacity (`lead`, `deputy`, `member`) |
| `reporting-line.schema.json` | Effective-dated `primary` / `secondary` supervisor relationship |
| `availability.schema.json` | Coarse unavailability window (`planned_absence`, `unplanned_absence`, `unreachable`, `suspended`) |
| `roster-record.schema.json` | Entry union schema over individual roster records |
| `roster-snapshot.schema.json` | Point-in-time container of individually addressable roster records |

Run the repository checks with:

```sh
python3 scripts/test-org-roster-controls.py
```

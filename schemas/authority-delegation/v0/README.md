# Authority Delegation Schemas (`v0`, Proposed)

Portable JSON Schemas (Draft 2020-12) for `contract: authority-delegation/v0`.
Companion to [`schemas/org-roster/v0/`](../../org-roster/v0/README.md) with a
one-way `$ref` dependency on `contract:org-roster/v0/common.schema.json`.

See the normative specification in
[`docs/standards/authority-delegation-contract.md`](../../../docs/standards/authority-delegation-contract.md)
and [`ADR-0022`](../../../docs/decisions/ADR-0022-org-roster-and-authority-delegation-contracts.md).

## Files

| File | Role |
| --- | --- |
| `contract.json` | Contract manifest (`status: proposed`, `entry_schema: authority-record.schema.json`) |
| `common.schema.json` | Shared definitions (`action-list`, `resource-selector`, `decision-ref`) |
| `delegation.schema.json` | Bounded delegation grant with optional approval record and required `agent_limits` for agent seats |
| `escalation-policy.schema.json` | Ordered escalation chain with explicit `exclude_requester`, `allowed_party_kinds`, and fail-closed fallback |
| `authority-record.schema.json` | Entry union schema over individual authority records |
| `authority-snapshot.schema.json` | Point-in-time container of individually addressable authority records |
| `examples/` | Worked snapshot (`authority-snapshot.example.json`) and agent-seat delegation (`delegation-agent-seat.example.json`) |
| `rejects/` | Structural negative controls (`delegation/` and `escalation-policy/`) |
| `vectors/resolver-vectors.json` | Normative eligibility and durable progression test vectors (20 vectors) |

## Verification

```bash
python3 scripts/test-authority-delegation-controls.py
```

Validation requires both `schemas/authority-delegation/v0/` and
`schemas/org-roster/v0/` in the offline `--ref-dir` closure under
`goneat validate data --schema-resolution id-strict`.

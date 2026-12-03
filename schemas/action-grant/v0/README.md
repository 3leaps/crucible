# `action-grant/v0` Schemas

Status: `proposed`

Signed delegated action grants (pinned adapters and typed in-process
operations), durable admission/consumption records, and runtime effect receipts.
Imports shared signer profiles, assurance dimensions, confirmation decisions,
and signed floor exceptions from `approval-decision/v0`.

See the normative specification in
[`docs/standards/action-grant-contract.md`](../../../docs/standards/action-grant-contract.md).

## Schemas

| File | Role |
| --- | --- |
| `action-grant.schema.json` | Signed delegated action grant (`3leaps.action-grant.v0`) |
| `grant-consumption.schema.json` | Durable admission and budget reservation at the receiver's serialization boundary |
| `grant-receipt.schema.json` | Runtime receipt reporting applied, withheld, and unknown effects, floor posture, and review status |

## Example Proofs

Example `proof` objects in `examples/` are synthetic offline placeholders that
no real cryptographic key produced (`proof_model: synthetic_offline_binding`,
`runtime_qualification: none`). Real-signature test vectors for each active
signer profile are a condition of promotion beyond `proposed`.

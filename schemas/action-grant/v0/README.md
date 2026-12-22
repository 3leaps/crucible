# `action-grant/v0` Schemas

Status: `proposed`

Signed delegated action grants (pinned adapters and typed in-process
operations), durable admission/consumption records, and runtime effect receipts.
Imports shared signer profiles, assurance dimensions, confirmation decisions,
and signed floor exceptions from `approval-decision/v0`.

See the normative specification in
[`docs/standards/action-grant-contract.md`](../../../docs/standards/action-grant-contract.md).

## Schemas

| File                            | Role                                                                                               |
| ------------------------------- | -------------------------------------------------------------------------------------------------- |
| `action-grant.schema.json`      | Signed delegated action grant (`3leaps.action-grant.v0`)                                           |
| `grant-consumption.schema.json` | Durable admission and budget reservation at the receiver's serialization boundary                  |
| `grant-receipt.schema.json`     | Runtime receipt reporting applied, withheld, and unknown effects, floor posture, and review status |

## Illustrative Examples vs. Canonical Wire Vectors

Files in `examples/` are formatted structural examples for human reading, with
synthetic offline proof placeholders (`proof_model: synthetic_offline_binding`,
`runtime_qualification: none`). Their indented `payload` subobjects are
non-canonical on disk and MUST be refused (`non_canonical_payload`) if passed
directly to a wire-byte verifier.

Machine-readable canonical wire envelopes (`vectors/*.ndjson`), frozen
`3leaps.action-grant-execution.v0` execution-subject projections, and
non-canonical wire negative controls live under `vectors/`. No example or
vector grants authority; real-signature test vectors for each active signer
profile remain a condition of promotion beyond `proposed`.

# `approval-decision/v0` Schemas

Status: `proposed`

Independently verifiable portable approval/denial decisions, receiver-sealed
requests, shared signer-profile registry, review-disposition and
evidence-disposition companions, and signed scoped ceremony-floor policy
exceptions.

See the normative specification in
[`docs/standards/approval-decision-contract.md`](../../../docs/standards/approval-decision-contract.md).

## Schemas

| File                                      | Role                                                                                                |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `approval-request.schema.json`            | Receiver-sealed approval request with challenge and recomputable fingerprint                        |
| `approval-decision.schema.json`           | Portable signed `allow` or `deny` decision over canonical intent (`3leaps.approval-decision.v0`)    |
| `review-decision-companion.schema.json`   | Scoped review-disposition subject binding commit, typed tree digest, and decision reference         |
| `evidence-decision-companion.schema.json` | Scoped evidence-disposition subject binding content evidence, establishment, intent, and commitment |
| `policy-exception.schema.json`            | Signed, finite, revocable ceremony/lifetime floor exception (`3leaps.policy-exception.v0`)          |
| `signer-profile-registry.schema.json`     | Schema for `config/approval-decision/signer-profiles.json`                                          |

## Illustrative Examples vs. Canonical Wire Vectors

Files in `examples/` are formatted structural examples for human reading, with
synthetic offline proof placeholders (`proof_model: synthetic_offline_binding`,
`runtime_qualification: none`). Their indented `intent` and `payload`
subobjects are non-canonical on disk and MUST be refused
(`non_canonical_payload`) if passed directly to a wire-byte verifier, and
`examples/signer-profile-registry-composite.json` is an additive illustration
fixture rather than the default trusted registry
(`config/approval-decision/signer-profiles.json`).

Machine-readable canonical wire envelopes (`vectors/*.ndjson`), registry
file-byte pin assertions, and non-canonical wire negative controls live under
`vectors/`. No example or vector grants authority; real-signature test vectors
for each active signer profile remain a condition of promotion beyond
`proposed`.

# `approval-decision/v0` Schemas

Status: `proposed`

Independently verifiable portable approval/denial decisions, receiver-sealed
requests, shared signer-profile registry, review-disposition companions, and
signed scoped ceremony-floor policy exceptions.

See the normative specification in
[`docs/standards/approval-decision-contract.md`](../../../docs/standards/approval-decision-contract.md).

## Schemas

| File | Role |
| --- | --- |
| `approval-request.schema.json` | Receiver-sealed approval request with challenge and recomputable fingerprint |
| `approval-decision.schema.json` | Portable signed `allow` or `deny` decision over canonical intent (`3leaps.approval-decision.v0`) |
| `review-decision-companion.schema.json` | Scoped review-disposition subject binding commit, typed tree digest, and decision reference |
| `policy-exception.schema.json` | Signed, finite, revocable ceremony/lifetime floor exception (`3leaps.policy-exception.v0`) |
| `signer-profile-registry.schema.json` | Schema for `config/approval-decision/signer-profiles.json` |

## Example Proofs

Example `proof` objects in `examples/` are synthetic offline placeholders that
no real cryptographic key produced (`proof_model: synthetic_offline_binding`,
`runtime_qualification: none`). Real-signature test vectors for each active
signer profile are a condition of promotion beyond `proposed`.

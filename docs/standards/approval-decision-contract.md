# Portable Approval Decision Contract (`approval-decision/v0`)

Status: Proposed (`v0`)

## Purpose and Scope

`approval-decision/v0` defines an independently verifiable, portable decision
envelope (`allow` or `deny`), its receiver-sealed request, the shared
signer-profile registry and assurance dimensions, a review-journal disposition
companion, and a signed scoped policy-exception record.

A relying application — such as an action-grant verifier (`action-grant/v0`) or
a structured review journal (`review-journal/v0`) — imports this contract to
verify who made a decision, under what signer profile and ceremony assurance,
and over which exact immutable subject. This family carries **evidence of a
decision**, not execution admission or replay state; the relying application
owns its transaction boundary and idempotency ledger.

## Shared Signer Verification and Assurance Dimensions

`approval-decision/v0` and `action-grant/v0` share the versioned signer-profile
registry (`config/approval-decision/signer-profiles.json`) and three
categorical assurance dimensions under `config/classifiers/dimensions/`:

| Dimension           | Values                                                                                              |
| ------------------- | --------------------------------------------------------------------------------------------------- |
| `key-custody`       | `unknown`, `not-applicable`, `software`, `os-managed`, `hardware-backed`, `virtual-hardware-backed` |
| `user-presence`     | `unknown`, `not-applicable`, `unestablished`, `verified`                                            |
| `user-verification` | `unknown`, `not-applicable`, `unestablished`, `verified`                                            |

Display order has no security meaning. Each assessment is scoped to the signer,
credential, verification profile, audience, challenge, signed statement, and
verification time:

- **Registry membership grants no default assurance.** Key type or registry
  membership alone never establishes fresh interaction or actor identity.
- **Parsed-flag rule:** for `sk-ssh/v0` and `webauthn-es256/v0`, a verifier MAY
  report `user-presence: verified` or `user-verification: verified` **only**
  when it independently parses and verifies the cryptographic presence/UV flags
  from the signature proof. A verifier that checks signature validity without
  parsing those flags (for example stock `ssh-keygen -Y verify` alone, which
  accepts keys created with `no-touch-required`) MUST report `unestablished`.
  Proof objects (`proof_sk_ssh`, `proof_secure_enclave`) MUST NOT carry
  producer-declared presence, verification, or access-control booleans;
  verifiers derive those properties solely from verified signature or
  attestation bytes and record the outcome only in the verifier-derived
  `assessment`.
- **Machine signers:** `machine-ed25519/v0` (and the proposed composite
  `machine-mldsa65-ed25519-sha512/v0` profile documented in
  [`composite-mldsa65-ed25519-profile.md`](composite-mldsa65-ed25519-profile.md))
  represent enrolled delegated service or seat principals. They supply zero
  evidence of human presence or human user verification
  (`user-presence: not-applicable`, `user-verification: not-applicable`). A
  policy requiring a separately verifiable human decision MUST refuse a
  machine-only record. Receiver policy chooses which suites are permitted; no
  default suite change applies to existing adopters.
- **Shared grant-issuer verification:** an `action-grant/v0` issuer signature
  is verified under these same shared signer profiles and assurance dimensions
  over the grant domain (`3leaps.action-grant.v0`). For `single_use` +
  `pre_authorized` grants, the signed grant is the sole required ceremony and
  no separate `approval-decision` record exists.
- **Virtual hardware custody** (`virtual-hardware-backed`) cannot satisfy a
  `hardware-backed` requirement. `unknown`, `unestablished`, stale, and
  conflicting evidence cannot satisfy a positive requirement.
- **Explicit acceptable tuples:** each policy enumerates explicit acceptable
  `(key_custody, user_presence, user_verification)` tuples; the effective
  requirement is the intersection across policy, grant, and control surface. An
  observed tuple outside that intersection refuses with
  `assurance_insufficient`.

### Signer-Profile Registry Pinning (`signer_profile`)

Every signed decision, policy exception, and action grant pins its verification
profile via `signer_profile: {id, digest}`:

- **`signer_profile.id`:** selects an `active` profile entry within a
  receiver-trusted signer-profile registry. Duplicate or ambiguous `profile_id`
  entries in a registry are invalid and MUST be refused
  (`unknown_signer_profile`). A verifier MUST NEVER load, trust, or repin a
  registry from an incoming signed record.
- **`signer_profile.digest`:** lowercase `sha256:<64 hex>` computed over the
  **entire exact raw UTF-8 artifact bytes** of that receiver-trusted registry
  file as received and vendored, including formatting whitespace and final
  newline (for example
  `sha256:ba2545992eb2b881a00c11bf30cf388da6f31e5987f53cc3cd6bcb3f3762b46b`
  for `config/approval-decision/signer-profiles.json`, not a JCS
  reserialization of the registry JSON). Consumers vendoring the registry MUST
  preserve raw bytes unchanged; even a whitespace-only edit to the registry
  artifact changes its digest and refuses records carrying the old pin with
  `unknown_signer_profile`.
- **Composite illustration fixture vs. default trusted registry:**
  `schemas/approval-decision/v0/examples/signer-profile-registry-composite.json`
  (`sha256:0e0264fc4ea40f8b1f4ae5191645541f0ecd1b2c650007c347484af06fb5f5ea`)
  is a separate synthetic example fixture illustrating the proposed additive
  composite profile. An `"active"` entry in an example fixture does not alter
  the default trusted registry (`config/approval-decision/signer-profiles.json`)
  or grant production authority.

## Canonical Encoding and Domain Separation

Signed payloads use RFC 8785 (JCS) canonical JSON encoded as UTF-8, hashed with
SHA-256 and formatted as lowercase `sha256:<64 hex>` (non-normative ecosystem
provider: [`3leaps/canonprims`](https://github.com/3leaps/canonprims); see
[`docs/catalog/capabilities.md`](../catalog/capabilities.md)). Distinct domain strings
separate every signed record kind:

| Record                           | Domain                        |
| -------------------------------- | ----------------------------- |
| Portable approval decision       | `3leaps.approval-decision.v0` |
| Action grant (`action-grant/v0`) | `3leaps.action-grant.v0`      |
| Signed policy exception          | `3leaps.policy-exception.v0`  |

Signing input is `<domain>\n` concatenated with the RFC 8785 canonical JSON
bytes of the signed payload (`intent` for approval decisions, `payload` for
action grants and policy exceptions). Object keys are sorted by UTF-16 code
units per RFC 8785 §3.2.3. All timestamps in this family are UTC RFC 3339
instants ending in `Z` (up to microsecond precision). A record's own proof,
signature, computed digest, and verifier-derived `assessment` sit outside the
signed payload; outer `decision_id`, `grant_id`, and `exception_id` fields MUST
equal their signed counterparts, and replay/revocation tracking keys on signed
content rather than unsigned envelope metadata.

When signing or verifying with the proposed composite profile
`machine-mldsa65-ed25519-sha512/v0`
([`composite-mldsa65-ed25519-profile.md`](composite-mldsa65-ed25519-profile.md)):

- Message `M` is the exact signing input above (`<domain>\n` concatenated with
  the RFC 8785 canonical JSON bytes of `intent` for approval decisions or
  `payload` for policy exceptions).
- Application context `ctx` is the exact UTF-8 ASCII bytes of the record's
  domain string:
  - Portable approval decision: `3leaps.approval-decision.v0` (27 bytes)
  - Signed policy exception: `3leaps.policy-exception.v0` (26 bytes)

Verifiers MUST reject duplicate JSON object keys, invalid Unicode, and
non-canonical numeric representations before verifying or checking a digest. A
verifier MUST NEVER normalize non-canonical signed payload bytes into
acceptance (`non_canonical_payload`). Any existing `application-control/v0`
request fingerprint is preserved independently.

### Wire Byte Boundary and Illustrative Examples

In the embedded JSON wire representation defined by `v0` (no detached-payload
wire transport is defined by this specification):

- **Strict outer parse and exact inner value span:** a verifier validates the
  received UTF-8 document under strict JSON rules — rejecting invalid UTF-8,
  unpaired surrogates, duplicate object member names anywhere in the outer
  envelope or nested values, non-finite constants, negative zero (`-0`),
  non-integer floats, and integers outside `[-(2^53 - 1), 2^53 - 1]` — and
  extracts the **exact original UTF-8 byte span** of the signed member's JSON
  object value (`intent` for `approval-decision`, `payload` for
  `policy-exception` and `action-grant`), from its opening `{` through its
  matching closing `}` inclusive, excluding surrounding outer whitespace.
- **Original inner bytes must already equal JCS:** those extracted `intent` or
  `payload` bytes MUST already be byte-for-byte identical to the RFC 8785 (JCS)
  canonical UTF-8 encoding of that object before `<domain>\n` is prepended. Any
  inner whitespace, pretty-printing, non-canonical key order, or non-canonical
  token inside the `intent` or `payload` value span MUST be refused immediately
  with `non_canonical_payload`.
- **Outer envelope formatting vs. whole-record digests:** the surrounding outer
  envelope need not be canonically formatted. Reformatting outer whitespace
  preserves the signed member's domain-bound digest while changing any
  whole-record byte digest (such as `companion.decision_ref.digest`,
  `companion.countersignature_refs[].digest`, or
  `grant.constraints.exception_ref.digest`). Verifiers MUST keep whole-record
  artifact digests and domain-bound signed-payload digests distinct.
- **Illustrative examples vs. wire vectors:** pretty-formatted files under
  `schemas/approval-decision/v0/examples/*.json` and
  `schemas/action-grant/v0/examples/*.json` are structural presentation
  examples (`proof_model: "synthetic_offline_binding"`,
  `runtime_qualification: "none"`); their indented `intent` and `payload`
  subobjects are non-canonical on disk and MUST be refused
  (`non_canonical_payload`) by a wire-byte verifier. Machine-readable canonical
  wire fixtures and negative non-canonical wire controls live under
  `schemas/approval-decision/v0/vectors/` and
  `schemas/action-grant/v0/vectors/`. No example or vector grants runtime
  authority.

## Records

### Approval Request (`approval-request.schema.json`)

The relying receiver seals the request and issues an audience-bound challenge
over the request's immutable subject, purpose, intended approver, policy pin
(when applicable), and validity bounds (`issued_at < expires_at`).

- `request_fingerprint` is independently recomputed by the receiver as
  `SHA-256("3leaps.approval-request.v0\n" || JCS({audience, challenge,
expires_at, intended_approver, issued_at, policy_ref, purpose, request_id,
subject}))` (omitting `policy_ref` only when absent).
- `dedupe_key` may coalesce notifications; only the durable `idempotency_key`
  identifies an earlier attempt. Reusing an idempotency key for different
  content refuses with `request_conflict`.

### Portable Approval Decision (`approval-decision.schema.json`)

Every portable decision — including a `deny` — requires an independently
verifiable signed record over `intent`, binding `decision_kind`,
`decision_version`, `request_id`, `request_fingerprint`, `subject`
(`profile_id`, `profile_digest`, `subject_digest`), `intended_approver`,
`audience`, `challenge`, `policy_ref`, `outcome`, `issued_at`, and `expires_at`.

- **Enrollment and authority:** only receiver-trusted enrollment and delegation
  resolve a verified credential to an actor and authorize that actor for the
  specific purpose and audience.
- **Session vs. signed record:** a receiver session may initiate an approval
  ceremony, but every portable decision requires the signed record.
- **Renderer and relay isolation:** a display renderer, UI shell, or
  notification relay may present and deliver the request. Delivery, read
  receipt, and dismissal carry zero decision authority (`approval_missing`),
  and a renderer credential alone is ineligible to enroll or approve
  (`renderer_unauthorized`).
- **WebAuthn proof requirements (`webauthn-es256/v0`):** carries exact
  `client_data_json_b64`, `authenticator_data_b64`, `signature_b64`, `origin`,
  `rp_id`, and `credential_id`. Verifiers MUST check `type == "webauthn.get"`,
  challenge binding to the canonical intent digest, exact origin, `rpIdHash ==
SHA-256(rp_id)`, credential-to-principal mapping, and observed UP/UV flags.
- **Integrity vs. admission:** a verifier distinguishes historical signature
  integrity from eligibility at a new admission. Admission checks current
  principal authority, revocation, exact binding, freshness against the
  receiver's trusted clock, and audience (`audience_mismatch`).

### Review Decision Companion (`review-decision-companion.schema.json`)

A structured review journal may adopt `approval-decision/v0` directly without
`action-grant/v0`. The companion references the signed decision (`decision_ref`)
and binds:

- `repository_id`, `base_commit`, `head_commit`, and typed `tree_digest`
  (`head_commit` is bound separately from `tree_digest` because distinct commits
  can share one tree),
- `review_id`, `round`, `seat`, `participant`, `gate`, `claim_scope`,
  `disposition`, and `evidence_digest`.

The non-circular canonical disposition subject digest is computed over
`3leaps.review-disposition.v0\n` concatenated with the RFC 8785 canonical JSON
of `{base_commit, claim_scope, disposition, evidence_digest, gate, head_commit,
participant, repository_id, review_id, round, seat, tree_digest}` (excluding
`companion_id`, `journal_event_id`, `decision_ref`, and `countersignature_refs`).
Both `decision_ref` and any `countersignature_refs` MUST match the exact SHA-256
digests of the referenced decision bytes and bind that exact subject digest.

A human countersignature is a second signed `approval-decision` by a separate
principal over the same disposition subject (`countersignature_refs`). A
successor commit or tree requires a new decision (`target_changed` /
`stale_plan`). Merge, tag, and publish authority remain separate.

### Signed Policy Exception (`policy-exception.schema.json`)

Default destructive-effect ceremony and lifetime floors refuse hard. A lower
floor is usable only with a signed, finite, revocable `policy-exception`
(`domain: "3leaps.policy-exception.v0"`) issued by a principal with delegated
policy authority, proved at the assurance level of the **original** floor.

The exception binds `policy_ref`, `audience`, `effect_class`, `operation_id`,
bounded `target_scope` (`scope_id` carrying the filesystem `root_id` with
optional `path_prefix`, or `resolver_type` plus `scope_id` carrying the broker
`resolved_identity`),
`original_floor` (which MUST match the receiver's trusted policy floor — never
self-weakened), exact `replacement_assurance_tuples` and/or `allowed_lifetime`,
`issued_at < expires_at`, and optional positive `max_uses`. Verifiers check
delegated policy-officer authority, scope, expiry, revocation, and remaining
cap at admission and current eligibility at every effect boundary, serializing
cap debit with admission.

- An exception cannot waive core authorization invariants (verified authority,
  exact binding, truthful assurance, one-time consumption, refusal on uncertain
  consumption, runtime revocation checks, or evidence non-widening).
- A grant relying on an exception may produce effects only while that exception
  is effective.
- Receipts cite `exception_ref` and set `floor_posture:
"below_recommended_floor"`.
- The contract maximum exception lifetime is **`2592000` seconds** (30 days),
  measured as the signed span `expires_at - issued_at` in exact UTC seconds. A
  longer span is refused as `exception_expired` and is not issuable. Deployments
  may impose a shorter ceiling; `2592000` seconds is the contract maximum, not
  the recommended lifetime for a destructive-effect exception.

## Refusal Reasons

| Reason                             | Refused when                                                                                                                                                                     |
| ---------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `approval_missing`                 | Required signed decision is absent or only delivery/read/dismissal metadata was supplied                                                                                         |
| `approval_replayed`                | A previously consumed decision is presented for a new run                                                                                                                        |
| `assurance_insufficient`           | Observed `(key_custody, user_presence, user_verification)` tuple is outside the policy/grant/surface intersection, or signature flags were not parsed for a presence requirement |
| `audience_mismatch`                | Signed audience differs from the receiver's audience                                                                                                                             |
| `decision_expired`                 | Decision is expired or not yet valid at the receiver's trusted clock                                                                                                             |
| `exception_expired`                | Cited policy exception is expired or exceeds the contract lifetime ceiling                                                                                                       |
| `exception_insufficient_assurance` | Policy exception issuer proof does not meet the original floor's assurance requirement                                                                                           |
| `exception_out_of_scope`           | Cited policy exception does not match the policy, audience, effect, operation, or target scope                                                                                   |
| `exception_revoked`                | Cited policy exception has been revoked                                                                                                                                          |
| `non_canonical_payload`            | Signed payload bytes violate RFC 8785 canonical JSON, repeat keys, or carry invalid Unicode                                                                                      |
| `renderer_unauthorized`            | A display renderer or notification relay credential attempts to enroll or approve a decision                                                                                     |
| `request_conflict`                 | An idempotency key is reused for a different request payload                                                                                                                     |
| `request_expired`                  | Approval request is expired at admission                                                                                                                                         |
| `unknown_signer_profile`           | Signer profile ID/digest is unknown, deprecated, or unsupported by the verifier                                                                                                  |
| `webauthn_binding_mismatch`        | WebAuthn challenge, origin, RP ID hash, or credential mapping fails verification                                                                                                 |
| `wrong_principal`                  | Verified signer principal does not match the authorized/intended principal                                                                                                       |

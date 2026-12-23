# Action Grant Contract (`action-grant/v0`)

Status: Proposed (`v0`)

## Purpose and Scope

`action-grant/v0` defines signed delegated permissions for bounded operations,
durable admission/consumption records, and runtime effect receipts. It imports
`approval-decision/v0` for shared signer-profile verification, assurance
dimensions, per-run confirmation decisions, and signed ceremony-floor
exceptions.

A receiver evaluates **one** signed grant per run and intersects it with the
authenticated principal's current authority, application surface ceiling,
deployment policy, target policy, required evidence, and available limits.
Combining partial grants to reach a wider scope or budget is forbidden
(`partial_grant_forbidden`).

## One Grant, One Action Scope (`action-grant.schema.json`)

The signed grant payload (`domain: "3leaps.action-grant.v0"`) is verified from
the exact original UTF-8 byte span of `payload` (`{` through `}` inclusive,
already RFC 8785 JCS canonical on the wire, refusing non-canonical inner bytes
with `non_canonical_payload`) against a receiver-trusted signer-profile
registry whose exact raw file bytes match `signer_profile.digest` (see
[`approval-decision-contract.md`](approval-decision-contract.md); non-normative
ecosystem provider: [`3leaps/canonprims`](https://github.com/3leaps/canonprims),
listed in [`docs/catalog/capabilities.md`](../catalog/capabilities.md)). It binds:

(When signed under the proposed composite profile
`machine-mldsa65-ed25519-sha512/v0` in
[`composite-mldsa65-ed25519-profile.md`](composite-mldsa65-ed25519-profile.md),
message `M` is the exact signing input `"3leaps.action-grant.v0\n"`
concatenated with the RFC 8785 canonical JSON bytes of `payload`, and
application context `ctx` is the exact 22-byte UTF-8 ASCII string
`3leaps.action-grant.v0`.)

- **Identity:** `grant_id`, `issuer`, `grantee`, `audience`, and `issued_at`.
  Issuer and grantee are authenticated separately; the issuer must hold current
  delegation authority for the exact action, target, and grantee.
- **Operation (discriminated, pinned by `operation_profile` `{id, digest}`):**
  - `pinned_adapter`: binds `adapter_id`, `adapter_version`,
    `executable_sha256`, typed `argv_template`, `effect_class`, and `target`.
    Each `literal` or `placeholder` element expands to exactly one argument.
    Shell strings, unbound placeholders, unknown slots, extra arguments, and
    values that alter the selected operation are refused before dispatch
    (`unsafe_argv_expansion`). Executable digest drift refuses with
    `adapter_digest_mismatch`.
  - `typed_in_process`: binds `operation_id`, `implementation_id`,
    `implementation_version` (and optional `implementation_digest`), pinned
    `operation_profile`, `effect_class`, bounded scalar `inputs`, and `target`.
    Contains no executable path or `argv_template`.
- **Target:**
  - `filesystem`: registered `root_id` and `relative_name` conforming to
    `filesystem-access/v0/root-relative-name.schema.json`. The executor verifies
    the resolved target inside that root at use.
  - `broker`: pinned `resolver_type`, `resolver_version`, bounded scalar
    `params`, `resolved_identity`, and `generation`, re-verified before
    dispatch.
- **Constraints:** `lifetime`, `confirmation_posture`, validity bounds
  (`expires_at` or `review_by`), optional `max_uses`, `exact_plan` (required
  for `single_use`), `allowed_parameters`, `required_evidence`,
  `acceptable_assurance_tuples`, `limits` (with large byte budgets encoded as
  canonical unsigned decimal strings), `policy_ref`, and optional
  `exception_ref`.

## Lifetime, Confirmation, and Ceremony Floors

| Lifetime        | Rule                                                                                                                                                                                                                                                                           |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `single_use`    | Requires `exact_plan` (`plan_digest`, `candidate_set_digest`) and finite policy-bounded `expires_at > issued_at`. First durable admission consumes the grant even if the effect later fails or becomes uncertain. A new run gets `grant_already_consumed`.                     |
| `expires`       | Requires `issued_at < expires_at`, bounded by policy. Optional positive `max_uses` caps admitted runs. Refuse admission or subsequent batches at or after expiry (`grant_expired`).                                                                                            |
| `until_revoked` | Requires `review_by > issued_at` within the policy review horizon and omits `expires_at`. At or after `review_by`, receipts and inventory set `review_due: true` without revoking the grant. Forbidden by default for `deletes-possibly-unrecoverable` (`lifetime_forbidden`). |

Confirmation postures:

- `pre_authorized`: uses an eligible signed grant directly at admission. For
  `single_use + pre_authorized`, the issuer's signed grant is the sole required
  ceremony (verified under the shared signer-profile registry and assurance
  dimensions); no separate `approval-decision` record exists.
- `confirm_each`: requires a fresh portable `approval-decision/v0` with
  `outcome: "allow"` and `decision_kind: "action_grant_confirmation"` bound to
  the grant, grantee, recomputed request fingerprint, resolved plan (and pinned
  credential profile for issuance), policy, and receiver-issued challenge. A
  signed `deny` never admits a run (`approval_missing`). That decision is
  consumed with the admitted run and cannot authorize a second run
  (`approval_replayed`).

### Execution Subject Projection (`3leaps.action-grant-execution.v0`)

For `confirm_each`, the operation execution subject (`approval-request.subject`
and `approval-decision.intent.subject`) is distinct from both the request
fingerprint (`3leaps.approval-request.v0`) and the decision signing digest
(`3leaps.approval-decision.v0`):

1. **Grant digest:** `grant_digest` is
   `SHA-256("3leaps.action-grant.v0\n" || JCS(grant.payload))`, formatted as
   lowercase `sha256:<64 hex>`.
2. **Execution subject projection object:** construct a JSON object with the
   following members (omitting absent optional members and NEVER inserting
   `null`):
   - `batch_bytes`: integer in `[0, 2^53 - 1]`, exact **per-batch** byte count
     (`0` when the operation tracks object counts or credential mints rather
     than byte totals; total run byte usage is `batches * batch_bytes`, checked
     against `max_run_bytes` when declared, and distinct from decimal-string
     budget ceilings in `grant.payload.constraints.limits`).
   - `batch_objects`: integer in `[1, 2^53 - 1]`, exact **per-batch** count of
     target objects or mint units (checked per batch against `batch_size_max`;
     total run object count is `batches * batch_objects`, checked against
     `max_objects_per_run` when declared, with `applied_count` incrementing by
     `batch_objects` for each completed batch).
   - `batches`: integer in `[1, 2^53 - 1]`, exact batch count for the run.
     (For `effect_class == "issues-credential"`, one admission authorizes
     exactly one credential mint with `batches == 1`, `batch_objects == 1`, and
     `batch_bytes == 0`; any other quantity tuple refuses before consumption
     with `limit_exceeded`.)
   - `grant_digest`: `sha256:<64 hex>` digest of `grant.payload` from step 1.
   - `grant_id`: `grant.payload.grant_id`.
   - `grantee`: signed `grant.payload.grantee` (`{id, kind, scope}`).
   - `operation_id`: `grant.payload.operation.operation_id`.
   - `params`: object mapping parameter names to resolved values — for
     `pinned_adapter`, the resolved argument map bound to `argv_template`
     placeholders (`{}` when none); for `typed_in_process`, the signed
     `grant.payload.operation.inputs` object.
   - `policy_ref`: signed `grant.payload.constraints.policy_ref`
     (`{id, digest}`).
   - `target`: signed `grant.payload.operation.target`.
   - `issued_credential_profile` _(conditional)_: included (`{id, digest}`) if
     and only if present on `grant.payload.operation` (required when
     `effect_class == "issues-credential"`).
   - `plan_digest` _(conditional)_: included (`sha256:<64 hex>`) when supplied
     by plan resolution (always present for `single_use` grants via
     `exact_plan.plan_digest`, and included for `expires` or `until_revoked`
     runs whenever plan resolution seals a plan digest).
   - `candidate_set_digest` _(conditional)_: included (`sha256:<64 hex>`) when
     supplied by candidate-set resolution (always present for `single_use`
     grants via `exact_plan.candidate_set_digest`; omitted when no candidate
     set is sealed).
3. **Domain-bound execution `subject_digest`:** compute
   `SHA-256("3leaps.action-grant-execution.v0\n" || JCS(projection))`,
   formatted as lowercase `sha256:<64 hex>`.
4. **Subject profile selection (`subject.profile_id`,
   `subject.profile_digest`):** when
   `grant.payload.operation.effect_class == "issues-credential"`, select
   `grant.payload.operation.issued_credential_profile` (`id` and `digest`);
   for all other effect classes, select
   `grant.payload.operation.operation_profile` (`id` and `digest`).

At `confirm_each` admission, the receiver recomputes `subject_digest`, the
selected subject profile, and `policy_ref` from the resolved parameters, plan
observations, and run quantities, refusing any mismatch against the sealed
request or signed decision with `stale_plan` independently of budget-ceiling
checks (`limit_exceeded`). Frozen inputs and expected digests (including projection-only `pre_authorized`
vectors on `action-grant-exact-plan.json` for `1x1` and multi-batch `2x3x512`,
and the `confirm_each` `action-grant-credential-issuance.json` vector with
resolved `plan_digest`
`sha256:7171717171717171717171717171717171717171717171717171717171717171` and
`{batches: 1, batch_objects: 1, batch_bytes: 0}` reproducing
`sha256:26c4b97fabc46687b98a39be913a87e069fb3abadc7f930627c609b6b15cbc4e` in
`schemas/approval-decision/v0/examples/approval-request.json`)
are recorded in `schemas/action-grant/v0/vectors/wire-and-execution-vectors.json`.

### Destructive-Effect Floors

Delete and reclaim operations use the `effect-reversibility` dimension
(`reclaims-space-no-delete`, `deletes-rebuildable`,
`deletes-possibly-unrecoverable`). The receiver verifies the declared effect
against its pinned operation catalog and resolved target; callers cannot lower
an operation's effect class (`unknown_effect_class`).

For `deletes-possibly-unrecoverable`, default policy permits only three
lifetime/posture pairs: `single_use + pre_authorized`, `single_use +
confirm_each`, and `expires + confirm_each`. All three require
`hardware-backed` custody and `verified` user presence at issuance (and freshly
bound on each confirmation for `confirm_each`). Lowering this floor requires a
valid signed `policy-exception` under `approval-decision/v0`; outside that
exception's exact scope, `lifetime_forbidden` and `assurance_insufficient`
remain hard refusals.

## Credential Issuance Operations

For `effect_class: "issues-credential"` (`typed_in_process`), the operation
binds `issued_credential_profile` (`{id, digest}`), pointing to the issued
credential's description without inlining credential shapes into the grant
layer. The resolved plan, approval decision, and issuance receipt MUST cite the
same pinned reference; changing it changes the approved plan (`stale_plan`).

The broker records durable admission of one mint (`batches == 1`,
`batch_objects == 1`, `batch_bytes == 0`; any multi-mint or non-zero-byte
quantity tuple is refused before durable admission or confirmation consumption
with `limit_exceeded`), attenuates scope and expiry
to the admitted plan (never exceeding the grant's remaining lifetime), and
emits a `grant-receipt` carrying `issued_credential.credential_profile` and a
safe `ticket_ref` (ID and digest only — never presentation secrets). Resource
usage is enforced and reported separately at the resource gateway.

## Consumption, Batches, Evidence, and Receipts

1. **Serialization:** admission, revocation, budget reservation, and exception
   cap debit serialize through one authority or an equivalent atomic protocol
   (`grant-consumption.schema.json`). Two concurrent workers MUST NOT both
   admit the same `single_use` grant (`grant_already_consumed`) or oversubscribe
   `max_uses` / run limits (`limit_exceeded`).
2. **Pre-batch rechecks:** before every batch (including the first), recheck
   issuer delegation, grant/key/enrollment/exception revocation, trusted clock,
   evidence age, policy, executable or implementation pin, resolved target
   generation, and remaining budget. Reserve worst-case effect before dispatch.
   Revocation observed before a later batch withholds that batch while
   preserving prior effects in the receipt (`grant_revoked`).
3. **Evidence predicates:** each `required_evidence` entry names a provider,
   pinned contract, maximum age, and typed predicate. Missing, stale,
   wrong-subject, invalid, or false evidence refuses admission or withholds the
   affected batch (`evidence_unsatisfied`). Evidence may narrow candidates
   before plan sealing, but NEVER widens authority or budgets. After an exact
   plan is sealed, any candidate or target-generation change refuses with
   `stale_plan`.
4. **Uncertain writes and idempotency:** exact duplicate delivery returns the
   original receipt without redispatch. An uncertain consumption write blocks
   dispatch pending authoritative reconciliation (`persistence_uncertain`). A
   committed admission with an uncertain dispatch remains spent and charged;
   never infer an unexecuted effect from a missing receipt.
5. **Receipts (`grant-receipt.schema.json`):** record `applied_count`,
   `withheld_count`, and `unknown_count` (and byte totals when applicable)
   separately, along with `floor_posture`, `exception_ref` (required when
   `below_recommended_floor`), and `review_due`. A refusal or pending
   confirmation carries no `consumption_ref`.

## Integration with `application-control/v0`

`application-control/v0` authorization-decision payloads may carry optional
references to the `action-grant`, `approval-decision`, and committed
`grant-consumption` records while preserving existing closed envelopes. Where
interactive confirmation is required by policy, grant, or effect floor but
prohibited by the control surface, the run MUST be refused.

## Refusal Reasons

In addition to all `approval-decision/v0` refusal reasons:

| Reason                    | Refused when                                                                                                                                                                                                                                                          |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `adapter_digest_mismatch` | Observed adapter executable SHA-256 or implementation pin differs from the grant                                                                                                                                                                                      |
| `evidence_unsatisfied`    | Required evidence is missing, stale, wrong-subject, invalid, or fails its predicate                                                                                                                                                                                   |
| `grant_already_consumed`  | A `single_use` grant has already been durably admitted/consumed                                                                                                                                                                                                       |
| `grant_expired`           | Grant has reached or passed `expires_at` at admission or a batch boundary                                                                                                                                                                                             |
| `grant_revoked`           | Grant, issuer key, or enrollment has been revoked before admission or a later batch                                                                                                                                                                                   |
| `lifetime_forbidden`      | Grant lifetime is forbidden for the effect class without a valid signed policy exception                                                                                                                                                                              |
| `limit_exceeded`          | `max_uses`, `runs_per_window`, `batch_size_max`, `max_run_bytes`, or `max_objects_per_run` would be exceeded                                                                                                                                                          |
| `partial_grant_forbidden` | Caller attempts to combine multiple partial grants to authorize one run                                                                                                                                                                                               |
| `persistence_uncertain`   | Consumption or external dispatch persistence is uncertain; blocks dispatch pending reconciliation                                                                                                                                                                     |
| `stale_plan`              | Exact plan digest, candidate set, target generation, pinned credential profile, or `confirm_each` execution-subject projection (resolved parameters, `batches`, per-batch `batch_objects` / `batch_bytes`, grant digest, target, or policy pin) changed after sealing |
| `unknown_effect_class`    | Operation declares an unsupported or mismatched effect class                                                                                                                                                                                                          |
| `unsafe_argv_expansion`   | Adapter argv template uses a shell string, unbound placeholder, unknown slot, or out-of-bounds value                                                                                                                                                                  |

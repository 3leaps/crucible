---
title: "Using Portable Approval Decisions and Action Grants"
description: "Reader tour of approval-decision/v0 and action-grant/v0 — separating verifiable approval evidence from bounded single-grant execution, ceremony floors, and byte-exact wire verification"
author: "prodmktg"
author_of_record: "Dave Thompson <dave.thompson@3leaps.net>"
supervised_by: "@3leapsdave"
date: "2026-12-23"
last_updated: "2026-12-23"
status: "draft"
category: "guide"
tags:
  - authorization
  - approvals
  - grants
  - security
  - contracts
  - how-to
---

# Using Portable Approval Decisions and Action Grants

**Status:** Non-normative adopter guide (`proposed` contract families).

The [Portable Approval Decision Contract](../standards/approval-decision-contract.md)
(`approval-decision/v0`), the
[Action Grant Contract](../standards/action-grant-contract.md)
(`action-grant/v0`), and the
[Composite ML-DSA-65 + Ed25519 Profile](../standards/composite-mldsa65-ed25519-profile.md)
are the normative specifications. This guide explains how the two families
divide responsibility, how `pre_authorized` and `confirm_each` admissions work,
and why `v0.2.25` specifies raw wire byte-span verification, raw signer-registry
file pins, and deterministic execution-subject projections. Where this guide and
the normative standards disagree, the standards win.

Companion schemas, illustrative examples, and frozen wire/execution vectors live
under [`schemas/approval-decision/v0/`](../../schemas/approval-decision/v0/README.md)
and [`schemas/action-grant/v0/`](../../schemas/action-grant/v0/README.md).

## One-sentence version

`approval-decision/v0` defines portable signed records for **who approved or
denied what exact immutable subject and under what verified signer ceremony**,
while `action-grant/v0` specifies **one bounded action scope per run,
serialized budget consumption, and applied, withheld, and unknown runtime
effect receipts** — so that UI relays, partial-grant stacking, and JSON
normalization cannot widen authority under a conforming verifier.

## How the two families fit together (and stand apart)

Not every approval triggers an immediate command execution, and not every
delegated grant needs an interactive prompt on every run. Keeping decision
evidence (`approval-decision/v0`) separate from execution admission and receipts
(`action-grant/v0`) lets adopters use either family cleanly:

- **Standalone decision evidence (`approval-decision/v0` without
  `action-grant/v0`):** A code or architecture review ledger (such as
  `review-journal/v0`) can pair `approval-decision` directly with
  `review-decision-companion` (`3leaps.review-disposition.v0`), cryptographically
  binding a reviewer's `allow` or `deny` disposition (plus optional human
  `countersignature_refs`) to an exact `repository_id`, `base_commit`,
  `head_commit`, and typed `tree_digest`.
- **Pre-authorized bounded execution (`action-grant/v0` with shared signer
  verification):** For a `single_use` + `pre_authorized` grant, the issuer's
  signed `action-grant` (`3leaps.action-grant.v0`, carrying `exact_plan`) is the
  sole required ceremony — verified against the shared signer-profile registry
  and assurance dimensions with no separate `approval-decision` record.
- **Per-run interactive confirmation (`action-grant/v0` +
  `approval-decision/v0` under `confirm_each`):** When a standing or high-impact
  grant sets `confirmation_posture: "confirm_each"`, the receiver seals an
  `approval-request` over the resolved `3leaps.action-grant-execution.v0`
  execution subject and admits the run only with a fresh signed
  `approval-decision` (`outcome: "allow"`,
  `decision_kind: "action_grant_confirmation"`) consumed atomically with that
  single run.

```mermaid
flowchart LR
  REG["Receiver-trusted registry<br/>config/approval-decision/signer-profiles.json<br/>(pinned by raw file-byte SHA-256)"] --> GRANT["Signed Action Grant<br/>(3leaps.action-grant.v0)"]
  GRANT --> POSTURE{"confirmation_posture"}
  POSTURE -->|"pre_authorized<br/>(e.g. single_use + exact_plan)"| ADM["Serialized Admission &<br/>Grant Consumption"]
  POSTURE -->|"confirm_each"| PROJ["Execution Subject Projection<br/>(3leaps.action-grant-execution.v0)"]
  PROJ --> REQ["Receiver-sealed<br/>Approval Request"]
  REQ --> DEC["Signed Approval Decision<br/>(3leaps.approval-decision.v0)"]
  REG --> DEC
  DEC -->|"Recompute subject_digest;<br/>refuse mismatch as stale_plan"| ADM
  ADM -->|"Pre-batch rechecks &<br/>budget reservation"| RCPT["Grant Receipt<br/>(applied / withheld / unknown)"]
```

| Record family & artifact                         | Job in an adopting system                                                                                                                                        | Boundary / non-goal                                                                                                            |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| **`approval-request`** (`approval-decision/v0`)  | Receiver-sealed challenge and recomputable `3leaps.approval-request.v0` fingerprint over immutable subject, purpose, intended approver, audience, and expiry.    | Notification `dedupe_key` never replaces `idempotency_key`; delivery, read, or UI dismissal carries zero authority.            |
| **`approval-decision`** (`approval-decision/v0`) | Portable signed `allow` or `deny` over `intent` (`3leaps.approval-decision.v0`) plus verifier-derived `(key-custody, user-presence, user-verification)`.         | Carries decision evidence only — relying receivers own transaction serialization, freshness clocks, and replay ledgers.        |
| **`policy-exception`** (`approval-decision/v0`)  | Signed, scoped, revocable, time-bounded (`<= 2592000`s / 30-day ceiling) ceremony or lifetime floor exception proved at the **original** policy floor.           | Cannot waive verified authority, exact binding, truthful assurance, one-time consumption, or runtime revocation checks.        |
| **`action-grant`** (`action-grant/v0`)           | One signed delegated action scope (`pinned_adapter` executable + safe `argv_template`, or `typed_in_process` operation / `issues-credential` profile) per run.   | Never combined with partial sibling grants (`partial_grant_forbidden`); never expands shell strings (`unsafe_argv_expansion`). |
| **`grant-consumption` & `grant-receipt`**        | Atomic admission/budget reservation before dispatch, followed by explicit `applied_count`, `withheld_count`, `unknown_count`, `floor_posture`, and `ticket_ref`. | Missing receipts never imply unexecuted effects; credential issuance receipts carry ID/digest `ticket_ref` only (no secrets).  |

## Four verification guardrails every adopter should know

### 1. Truthful ceremony assurance and destructive-effect floors

Key type or registry membership never grants default assurance. Under
`sk-ssh/v0` and `webauthn-es256/v0`, a verifier reports
`user-presence: verified` or `user-verification: verified` **only** when it
independently parses and verifies the cryptographic presence/UV flags from the
signature or attestation bytes (for example, stock `ssh-keygen -Y verify` alone
accepts `no-touch-required` keys and therefore yields `unestablished`). Proof
objects forbid producer-declared presence booleans.

Enrolled machine signers (`machine-ed25519/v0` and the proposed additive
`machine-mldsa65-ed25519-sha512/v0` profile) always evaluate to
`user-presence: not-applicable` and `user-verification: not-applicable`, so a
policy requiring a human approval refuses machine-only records with
`assurance_insufficient`. Likewise, `virtual-hardware-backed` custody never
satisfies a `hardware-backed` floor. For `deletes-possibly-unrecoverable`
effects, `until_revoked` lifetime is forbidden by default (`lifetime_forbidden`)
and default policy requires `hardware-backed` custody plus `verified` user
presence unless covered by an active, in-scope `policy-exception` (which marks
resulting receipts `floor_posture: "below_recommended_floor"`).

### 2. Deterministic `confirm_each` execution-subject binding (`3leaps.action-grant-execution.v0`)

When a human or delegated approver confirms a `confirm_each` run, the decision
must bind the exact resolved run rather than an abstract grant ID. The receiver
projects a canonical `3leaps.action-grant-execution.v0` object (omitting absent
optional fields rather than inserting `null`) over:

- `grant_id`, `grant_digest` (`3leaps.action-grant.v0`), `grantee`,
  `operation_id`, `target`, `policy_ref`, and resolved `params`;
- explicit `batches` and per-batch `batch_objects` and `batch_bytes` (checked
  against `batch_size_max`, `max_objects_per_run`, and `max_run_bytes`);
- conditional `issued_credential_profile` (also selected as the request/decision
  `subject.profile_id` + `profile_digest` when `effect_class ==
"issues-credential"`, otherwise `operation_profile`), `plan_digest`, and
  `candidate_set_digest`.

For `effect_class == "issues-credential"`, one admission authorizes strictly one
credential mint (`batches == 1`, `batch_objects == 1`, `batch_bytes == 0`); any
other quantity tuple refuses with `limit_exceeded` **before** durable admission
or confirmation consumption. Any mismatch between the sealed decision's
`subject_digest` and the receiver's recomputed projection refuses with
`stale_plan`.

### 3. Byte-exact wire spans (`{`..`}`) and raw signer-registry file pins

Cross-language JSON parsers that normalize, re-order keys, or re-serialize
signed payloads before hashing create subtle verification splits and parser
differential attacks. `v0.2.25` specifies two exact byte boundaries:

- **Inner wire span must already be RFC 8785 JCS:** On the wire, a verifier
  parses the UTF-8 envelope under strict JSON rules (rejecting duplicate keys
  anywhere, unpaired surrogates, `-0`, non-integer floats, and integers outside
  `[-(2^53 - 1), 2^53 - 1]`), extracts the **exact original UTF-8 byte span** of
  the signed `intent` or `payload` object from `{` through `}` inclusive, and
  verifies that those raw inner bytes already match RFC 8785 JCS byte-for-byte
  before prepending `<domain>\n`. Pretty-printed or key-misordered inner bytes
  are never normalized into acceptance (`non_canonical_payload`). Outer envelope
  whitespace remains free to vary for domain-bound payload signatures while
  changing whole-record byte digests (`decision_ref.digest`,
  `countersignature_refs[].digest`, `exception_ref.digest`).
- **Raw file-byte `signer_profile.digest`:** Every signed record pins
  `signer_profile: {id, digest}` against a receiver-trusted registry (never
  loaded from incoming untrusted input). `digest` is the SHA-256 of the **entire
  exact raw UTF-8 file bytes** of the vendored registry artifact—including
  whitespace and trailing newline—so any accidental reformatting of
  [`config/approval-decision/signer-profiles.json`](../../config/approval-decision/signer-profiles.json)
  fails closed (`unknown_signer_profile`) rather than drifting silently.

### 4. Illustrative `examples/*.json` vs. canonical `vectors/*.ndjson`

Because human-readable documentation benefits from indentation while wire
verifiers must reject non-canonical inner whitespace, the schema bundles keep
the two artifacts strictly separate:

- `schemas/approval-decision/v0/examples/*.json` and
  `schemas/action-grant/v0/examples/*.json` are **illustrative presentation
  JSON** (`proof_model: "synthetic_offline_binding"`). Passing them directly to
  a wire-byte verifier **must fail** with `non_canonical_payload` (and
  `examples/signer-profile-registry-composite.json` is an additive illustration
  fixture, distinct from the default trusted registry).
- `schemas/approval-decision/v0/vectors/*.ndjson` (indexed by
  `wire-and-registry-vectors.json`) and
  `schemas/action-grant/v0/vectors/*.ndjson` (indexed by
  `wire-and-execution-vectors.json`) provide the frozen canonical wire
  envelopes, outer-whitespace positive controls, decoy-string and non-canonical
  inner-byte negative controls, and `3leaps.action-grant-execution.v0`
  projection digests.

> [!IMPORTANT]
> **Maturity and qualification boundary (`proposed` / `draft`):**
> `approval-decision/v0` and `action-grant/v0` are `proposed` (and the additive
> `machine-mldsa65-ed25519-sha512/v0` composite profile is `draft`; `v0`
> shapes may change before promotion; pin the signed
> [`v0.2.25`](../releases/v0.2.25.md) tag and published registry digest). All
> in-tree examples and `.ndjson` wire vectors carry synthetic offline proof
> placeholders (`runtime_qualification: "none"`) and confer zero authority.
> Committed real-signature conformance vectors for each active signer profile
> (plus dual-oracle vectors for the composite profile) and receiver-side
> durable serialization qualification remain required before promotion beyond
> `proposed`.

## Where to pin and verify

- Normative contracts:
  [`docs/standards/approval-decision-contract.md`](../standards/approval-decision-contract.md),
  [`docs/standards/action-grant-contract.md`](../standards/action-grant-contract.md),
  and
  [`docs/standards/composite-mldsa65-ed25519-profile.md`](../standards/composite-mldsa65-ed25519-profile.md)
- Default receiver-trusted signer-profile registry (raw bytes pinned in
  [`docs/releases/v0.2.25.md`](../releases/v0.2.25.md)):
  [`config/approval-decision/signer-profiles.json`](../../config/approval-decision/signer-profiles.json)
- Offline schema, wire-span, registry-pin, and execution-subject controls:
  `python3 scripts/test-action-grant-controls.py`

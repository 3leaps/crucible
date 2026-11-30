---
title: "Identity Evidence Request Contract"
description: "Portable envelope wrapping an unmodified identity-evidence/v0 report with issuer freshness, audience, and optional session-key possession proof"
category: "standards"
status: "draft"
version: "0.1.0"
lastUpdated: "2026-11-30"
maintainer: "3leaps-core"
reviewers: ["architecture", "security"]
approvers: ["lead-maintainer"]
tags: ["identity", "evidence", "request", "contracts"]
content_license: "CC0"
audience: "implementers"
---

# Identity Evidence Request Contract

`identity-evidence-request/v0` is a proposed, product-neutral envelope contract
that wraps an unmodified observation-only
[`identity-evidence/v0`](identity-evidence-contract.md) report for presentation
to an issuer. It adds issuer-supplied freshness, explicit audience binding,
honest binding self-description, and optional session-key possession proof
metadata without modifying the closed `identity-evidence/v0` report schema
([DDR-0005](../decisions/DDR-0005-identity-evidence-request-contract-boundary.md)).

This contract neither grants authority nor defines an issuer's policy engine,
approval ceremony, or issued-credential format.

## Objects and fields

The closed schema lives at
[`schemas/identity-evidence-request/v0/request.schema.json`](../../schemas/identity-evidence-request/v0/request.schema.json)
and its pinned manifest lives at
[`schemas/identity-evidence-request/v0/profile.json`](../../schemas/identity-evidence-request/v0/profile.json).
All timestamps are whole-second UTC RFC 3339 instants
(`YYYY-MM-DDTHH:MM:SSZ`).

| Field | Required | Purpose |
| --- | --- | --- |
| `contract` | yes | Exact constant `"identity-evidence-request/v0"` |
| `request_id` | yes | Collision-resistant request identifier (`1..128` ASCII `[A-Za-z0-9._-]`) |
| `created_at` | yes | Whole-second UTC creation timestamp (claimed by producer) |
| `audience` | yes | Target issuer descriptor `{namespace, value}` |
| `fresh_value` | yes | Issuer-supplied nonce `{value, issuer: {namespace, value}, issued_at, expires_at}` |
| `evidence` | yes | `{report_id, report_digest, report}` wrapping an unmodified observation-only `identity-evidence/v0` report |
| `tool` | yes | Descriptive producer software `{name, version}` — carries no release-signature field |
| `bindings` | yes | Honest self-description `{fresh_value: "issuer-supplied", session_key: "present" \| "deferred" \| "not-possible"}` |
| `session_key` | when `bindings.session_key == "present"` | `{key_ref, representation_profile: {id, revision}, public_key_digest}` |
| `proof` | when `bindings.session_key == "present"` | `{suite: {id, revision}, transcript_digest, signature_digest}` (detached signature bytes live outside canonical request JSON) |

### Why `tool` carries no release signature field

A binary's release signature tells an operator which binary they installed. It
tells a remote issuer nothing about what produced a serialized request file,
because any caller can copy a published signature. The closed `tool` object
therefore has no signature field (`additionalProperties: false`).

## What each path proves — and does not prove

| Path | Proves to the issuer | Does not prove |
| --- | --- | --- |
| Observed `identity-evidence/v0` report alone (no request) | Nothing. A tool at a stated version says it collected named sources at a time. Copyable. | That the tool produced it; that it came from that host; that it is recent. |
| Request with `fresh_value`, `bindings.session_key: "deferred"` | This request was constructed after the issuer issued `fresh_value`, by a caller that held `fresh_value` (with no key/proof present; `"deferred"` is the caller's declared reason). | Anything about a key holder; that the host was not cloned; that the tool was unmodified. |
| Request with `fresh_value`, `bindings.session_key: "present"` and verified `proof` | The holder of `session_key` answered this issuer's `fresh_value` for this `audience` and states the wrapped evidence. | That the tool collected honestly; exclusive physical-machine identity; absence of clone or snapshot restore; any authority or grant. |
| Request carrying `declaration` evidence (`evidence[].method == "declaration"`) with `fresh_value`, `bindings.session_key: "not-possible"` | A caller that held `fresh_value` constructed this request after the issuer issued `fresh_value` (with no key/proof present; `"not-possible"` is mandatory whenever any `declaration` record is present). | Who or what operator-side process produced the request; the origin or collection time of the wrapped report; that the file is unique to the host or was not copied by a neighbor. |

## Evidence binding and observation-only invariant

1. `evidence.report` MUST be an unmodified `identity-evidence/v0` report that
   passes `schemas/identity-evidence/v0/report.schema.json` and the inner
   report wire limits (`262,144` bytes, JSON nesting depth `16`).
2. `evidence.report_id` MUST equal `evidence.report.report_id`.
3. `evidence.report_digest` MUST equal `"sha256:" + hex(SHA-256(JCS(evidence.report)))`
   where `JCS` is RFC 8785 canonical JSON. Any byte-level modification to the
   embedded report MUST fail admission with `request-evidence-digest-mismatch`.
4. `evidence.report` MUST be observation-only: `assessments` MUST be `[]` and
   `evaluator` MUST be absent. Otherwise admission MUST fail with
   `request-evidence-not-observation-only`.
5. `evidence.report` MUST pass the existing `identity-evidence/v0` semantic
   admission / necessary-condition checks
   ([`identity-evidence-contract.md`](identity-evidence-contract.md)) — including
   unique IDs across collections, resolved `subject_ref` / `identifier_ref` /
   `key_ref` / `claim_refs` / `boundary.comparison_subject_refs`, matching
   `time_attribution.instant`, non-future `collected_at` / `observed_at`, and
   recursive `input_reports` provenance resolution against a caller-supplied
   bounded local resolution map (no automatic network retrieval). Resolved input
   reports MUST themselves be admitted through the unchanged `identity-evidence/v0`
   wire (`<= 262,144` received/canonical bytes, depth `<= 16`, no duplicate keys
   or lone surrogates) and `report.schema.json` intake boundary (either admitted
   by the caller prior to resolution or verified by the resolver), MUST match
   their `report_id` and full RFC 8785 canonical SHA-256 digest, MUST preserve
   carried-forward `origin` records and referenced descriptors, and MUST obey
   the parent `report-admission` provenance DAG bounds (max dependency depth `4`,
   max `32` shared retrieval attempts, and cycle refusal). Any inner semantic
   admission, source intake, or provenance failure MUST fail outer admission
   with `request-evidence-invalid` before replay commit.
6. Each `evidence[]` record inside `evidence.report` MUST resolve its pinned
   `format_profile` by complete `(id, revision)` pair against the verifier's
   accepted profile map and match its declared evidence method
   (`os-observation` vs. `declaration`). Unresolved profiles, revision
   mismatches, or presenting a declaration profile under `os-observation` (or
   vice versa) MUST fail admission with `request-evidence-method-mismatch`.

## Fresh value, clock skew, and replay rules

1. **Required in `v0`:** Every request carries an issuer-supplied `fresh_value`
   even when `bindings.session_key` is `"deferred"` or `"not-possible"`.
2. **Entropy and encoding:** `fresh_value.value` MUST be canonical unpadded
   URL-safe Base64 (`^[A-Za-z0-9_-]{22,256}$`, `len % 4 != 1`, canonical
   round-trip without non-zero trailing padding bits) decoding to at least 16
   bytes (128 bits).
3. **Window and expiry:**
   - `fresh_value.issued_at < fresh_value.expires_at`.
   - `expires_at - issued_at <= max_fresh_value_seconds` (`300` seconds in
     `profile.json`; issuers may enforce a tighter ceiling).
   - `fresh_value.issued_at <= now + max_future_skew_seconds` (`5` seconds);
     otherwise refuse with `request-fresh-value-not-yet-valid`.
   - `now < fresh_value.expires_at` (strictly-before-expiry; `now == expires_at`
     is expired); otherwise refuse with `request-fresh-value-expired`.
4. **Issuer issuance and audience binding:**
   - `audience` MUST match the verifier's expected `{namespace, value}`;
     otherwise refuse with `request-audience-mismatch`.
   - `fresh_value.issuer` MUST match the relying party's expected issuer, AND
     `fresh_value` MUST match a challenge record issued by that issuer for that
     exact `audience` (binding issuance to the `(issuer, audience)` association
     rather than checking `audience` and nonce membership independently);
     otherwise refuse with `request-fresh-value-unknown`.
5. **Admission order and atomic replay commit point (fail-closed):**
   - Verifiers MUST perform **all side-effect-free validation checks first**
     (wire limits, outer/inner schema, audience and `(issuer, audience)`-bound
     issuance, window/skew/expiry, evidence digest, observation-only invariant,
     inner semantic admission, profile/method pin checks, bindings recomputation,
     and session-key / possession-proof verification when present) **before**
     mutating the replay store. An invalid submission MUST NOT consume
     `fresh_value` or `request_id`.
   - Immediately before returning success, verifiers MUST execute **one atomic
     commit** that re-checks `now < fresh_value.expires_at` at commit time
     (`request-fresh-value-expired` without consuming either key if elapsed) and
     atomically claims **both** `(fresh_value.issuer, fresh_value.value)`
     (`request-fresh-value-replayed`) and `(fresh_value.issuer, request_id)`
     (`request-id-replayed`) together. If either key is already claimed, neither
     key is mutated; under concurrent duplicate submissions, at most one
     submission MAY be admitted.
   - Persistence stays outside this contract, but MUST survive restore
     boundaries where snapshot-restored VMs are in scope.
   - If the replay store is unavailable or uncertain, admission MUST refuse
     with `request-replay-store-unavailable` and NEVER fall open.

## Bindings recomputation (exactness)

`bindings` is never trusted at face value. The verifier MUST recompute the
verifiable binding constraints from the request content and refuse with
`request-bindings-mismatch` on any discrepancy:

- `bindings.fresh_value` MUST be `"issuer-supplied"`.
- **Verifiable presence/absence vs. declared reason:** Whether `session_key` and
  `proof` are present or absent is verifiable from the envelope. When both are
  absent on an `os-observation`-only report, the choice between `"deferred"` and
  `"not-possible"` records the **caller's declared reason** (rollout stage vs.
  host environment limitation), not an independently verifiable host property.
- If `bindings.session_key == "present"`: both `session_key` and `proof` MUST
  be present, AND the wrapped report MUST NOT contain any `declaration` evidence
  record.
- If `bindings.session_key` is `"deferred"` or `"not-possible"`: both
  `session_key` and `proof` MUST be absent.
- **Any `declaration` evidence (declaration-only or mixed-method reports):** If
  any record in `evidence.report.evidence[]` has `method: "declaration"` —
  whether the report is declaration-only or mixes `os-observation` and
  `declaration` records — `bindings.session_key` MUST be `"not-possible"` (not
  `"present"` and not `"deferred"`). Callers wishing to present `os-observation`
  evidence with `bindings.session_key` `"present"` or `"deferred"` MUST wrap
  that evidence in a report without `declaration` records.

## Canonical `request_digest`, `public_key_digest`, and transcript framing

To prevent circular dependencies and cross-protocol replay:

1. **Unsigned request core (`request_digest`):**
   Remove the top-level `"proof"` member (if present) from the request object,
   serialize the remaining object using RFC 8785 canonical JSON, and compute:
   ```text
   request_digest = "sha256:" + lowercase_hex(SHA-256(JCS(unsigned_request_core)))
   ```
2. **Domain-separated `public_key_digest`:**
   `session_key.representation_profile.id` MUST be printable ASCII without
   whitespace or NUL (`^[\x21-\x7E]{1,512}$`), ensuring unambiguous NUL-delimited
   framing. `session_key.public_key_digest` MUST bind `representation_profile.id`
   and the canonical public-key bytes (never bare `sha256(pubkey_bytes)`):
   ```text
   public_key_digest = "sha256:" + lowercase_hex(SHA-256(
       "3leaps-public-key-digest-v0" || 0x00
       || ascii(session_key.representation_profile.id) || 0x00
       || canonical_pubkey_bytes
   ))
   ```
   A bare `sha256(canonical_pubkey_bytes)` value MUST be rejected with
   `request-key-digest-mismatch`.
3. **Complete `(id, revision)` pinning for suites and key representations:**
   When a concrete cryptographic suite is enabled, verifiers MUST authorize
   `proof.suite` and `session_key.representation_profile` by exact `(id, revision)`
   pair, never by bare `id` alone.
4. **Canonical possession-proof transcript (`proof.transcript_digest`):**
   Construct the transcript object with a dedicated request-only domain tag
   (never shared with `local-process-session:v0` or evaluator provenance):
   ```json
   {
     "audience": { "namespace": "...", "value": "..." },
     "contract": "identity-evidence-request/v0",
     "domain": "3leaps.identity-evidence-request.possession-proof.v0",
     "fresh_value": { "...": "complete fresh_value object" },
     "proof_suite": { "id": "...", "revision": "sha256:..." },
     "request_digest": "sha256:...",
     "session_key": {
       "key_ref": "...",
       "public_key_digest": "sha256:...",
       "representation_profile": { "id": "...", "revision": "sha256:..." }
     }
   }
   ```
   Serialize with RFC 8785 canonical JSON; `proof.transcript_digest` MUST equal
   `"sha256:" + lowercase_hex(SHA-256(JCS(transcript)))`.
5. **Detached signature:**
   Detached signature bytes live outside the canonical request JSON;
   `proof.signature_digest` MUST equal `"sha256:" + lowercase_hex(SHA-256(detached_sig_bytes))`.
6. **Staged suite status (`crypto_profile_status: "not-selected"`):**
   While `profile.json` sets `crypto_profile_status: "not-selected"`, any
   request with `bindings.session_key == "present"` MUST be refused with
   `request-session-key-unsupported` and never silently accepted. When a
   concrete suite profile is enabled via a caller-registered `SignatureVerifier`
   seam, verifiers MUST distinguish `unsupported-crypto-suite`,
   `unsupported-key-representation`, `proof-verifier-unavailable`,
   `request-key-digest-mismatch`, `request-proof-malformed`, and
   `request-proof-invalid`.

## Wire admission limits

| Boundary | Max bytes | Max JSON nesting depth | Additional rules |
| --- | --- | --- | --- |
| Outer `identity-evidence-request/v0` envelope | `327,680` (`320 KiB`) | `18` | UTF-8, no duplicate object keys, no lone surrogates |
| Inner `evidence.report` (`identity-evidence/v0`) | `262,144` (`256 KiB`) | `16` | Unmodified report; canonical RFC 8785 bytes `<= 262,144`; provenance DAG depth `<= 4`, shared retrieval attempts `<= 32`, acyclic |

## Refusal codes

Implementations MUST emit the exact refusal codes defined in `profile.json` and
exercised in `vectors.json`:

| Code | Trigger |
| --- | --- |
| `request-wire-invalid` | Envelope exceeds `320 KiB` or depth `18`, inner report exceeds `256 KiB` or depth `16`, duplicate JSON keys, or invalid UTF-8 / lone surrogate |
| `request-shape-invalid` | Schema violation (missing required field, unknown property such as a `tool` signature, malformed timestamp/digest) |
| `request-evidence-digest-mismatch` | Embedded `evidence.report_id` or canonical `evidence.report_digest` disagrees with `evidence.report` |
| `request-evidence-not-observation-only` | Embedded `evidence.report` carries `evaluator` or non-empty `assessments` |
| `request-evidence-invalid` | Embedded `evidence.report` fails `identity-evidence/v0` semantic admission / necessary-condition checks (e.g., duplicate IDs, unresolved references, future timestamps) |
| `request-evidence-method-mismatch` | Embedded `evidence[]` method disagrees with its `format_profile` evidence method |
| `request-fresh-value-missing` | `fresh_value` or `fresh_value.value` absent, empty, or below minimum encoding length |
| `request-fresh-value-unknown` | `fresh_value` was not issued by `fresh_value.issuer` in verifier context |
| `request-fresh-value-expired` | `now >= fresh_value.expires_at` (strictly-before boundary) or window exceeds `max_fresh_value_seconds` |
| `request-fresh-value-not-yet-valid` | `fresh_value.issued_at > now + max_future_skew_seconds` |
| `request-fresh-value-replayed` | `(fresh_value.issuer, fresh_value.value)` already claimed |
| `request-id-replayed` | `(fresh_value.issuer, request_id)` already claimed |
| `request-replay-store-unavailable` | Replay store returned unavailable / uncertain (fail-closed) |
| `request-audience-mismatch` | Request `audience` does not match expected verifier audience |
| `request-bindings-mismatch` | Recomputed bindings disagree with `bindings`, or declaration claims `present`/`deferred` key |
| `request-session-key-unsupported` | `bindings.session_key == "present"` while `crypto_profile_status == "not-selected"` |
| `unsupported-crypto-suite` | `proof.suite` not in verifier's accepted suite set |
| `unsupported-key-representation` | `session_key.representation_profile` not in verifier's accepted key-representation set |
| `proof-verifier-unavailable` | Suite enabled, `bindings.session_key == "present"`, but no `SignatureVerifier` registered or verifier errored |
| `request-key-digest-mismatch` | `session_key.public_key_digest` does not match domain-separated digest of supplied canonical public key |
| `request-proof-malformed` | Detached signature missing, wrong length/encoding, or `signature_digest`/`transcript_digest` mismatch |
| `request-proof-invalid` | Cryptographic verification of detached signature over canonical transcript failed |

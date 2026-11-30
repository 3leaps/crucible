---
id: "DDR-0005"
title: "Identity Evidence Request as a Separate Envelope Contract"
status: "proposed"
date: "2026-11-30"
last_updated: "2026-11-30"
deciders: ["@3leapsdave", "cxotech", "entarch"]
scope: "identity-evidence-request/v0 and its boundary with identity-evidence/v0"
tags: ["identity", "evidence", "contracts", "envelope", "cryptography"]
---

# DDR-0005: Identity Evidence Request as a Separate Envelope Contract

## Status

Proposed for design review in `v0.2.16`.

## Context

`identity-evidence/v0` defines an immutable, closed-schema snapshot report
(`schemas/identity-evidence/v0/report.schema.json`) for recording host, process,
and key observations without requiring an issuer, challenge round trip, or
signing protocol. Many consumers use observation-only reports directly (for
example, local diagnostics, same-host supervision, or run records) without ever
constructing a request to an issuer.

Cross-boundary enrollment and verification workflows need additional request
state that an observation-only report deliberately excludes:

- an issuer-supplied `fresh_value` (nonce) with issuance and expiry timestamps,
- an explicit `audience` (`{namespace, value}`),
- descriptive `tool` metadata without a release-signature field,
- an explicit self-description of `bindings` (`fresh_value` and `session_key`
  disposition: `present`, `deferred`, or `not-possible`), and
- optional `session_key` and detached `proof` metadata bound over a
  domain-separated canonical transcript.

Folding these fields into `schemas/identity-evidence/v0/report.schema.json`
would modify a closed schema pinned by digest in downstream vendored corpora
and couple non-request report consumers to issuer-protocol concepts.

## Decision

1. **Separate contract family (`identity-evidence-request/v0`):**
   Define the evidence request as its own contract under
   `docs/standards/identity-evidence-request-contract.md` and
   `schemas/identity-evidence-request/v0/`. A request wraps an **unmodified**
   `identity-evidence/v0` observation-only report by both digest
   (`evidence.report_digest`, SHA-256 of the report's RFC 8785 canonical JSON
   bytes) and embedded object (`evidence.report`). Neither
   `schemas/identity-evidence/v0/report.schema.json` nor any existing
   `identity-evidence/v0` profile artifact is modified.

2. **Outer vs. inner wire budget headroom:**
   Because `request.evidence.report` embeds an unmodified `identity-evidence/v0`
   report at JSON nesting depth +2 (`request -> evidence -> report`) alongside
   request metadata, enforce the inner `identity-evidence/v0` admission budget
   (`262,144` bytes / depth `16`) on `evidence.report` and grant the outer
   `identity-evidence-request/v0` envelope explicit headroom (`327,680` bytes /
   depth `18`). A valid max-size or max-depth `identity-evidence/v0` report is
   therefore never rejected merely because it was wrapped in a request.

3. **Cycle-free `request_digest` and domain-separated transcript:**
   Define `request_digest` as `sha256:` over the RFC 8785 canonical JSON of the
   **unsigned request core** (the request object with the top-level `proof`
   member removed), avoiding any circular dependency with
   `proof.transcript_digest`. Bind possession proofs over a dedicated
   request-only domain tag
   (`3leaps.identity-evidence-request.possession-proof.v0`) covering
   `contract`, `request_digest`, `fresh_value`, `audience`, `proof_suite`, and
   `session_key` (`representation_profile` + `public_key_digest`).

4. **Domain-separated `public_key_digest` preimage:**
   Define `session_key.public_key_digest` over
   `"3leaps-public-key-digest-v0\0" || ascii(representation_profile.id) || "\0" || canonical_pubkey_bytes`
   rather than bare `sha256(canonical_pubkey_bytes)`, preventing identical-length
   keys from different curve representations from sharing a digest.

5. **Staged cryptographic suite selection (`crypto_profile_status: "not-selected"`):**
   In `v0` initial draft, keep `crypto_profile_status: "not-selected"` (matching
   `local-process-session:v0`): define the complete `session_key` and `proof`
   schema, transcript framing, and refusal taxonomy now, admit `deferred` and
   `not-possible` requests, and fail closed with
   `request-session-key-unsupported` for `present` requests until a concrete
   suite profile is pinned and qualified via caller-injected verifier seams.

## Consequences

- Existing `identity-evidence/v0` schemas, digests, examples, and vendored
  corpora remain byte-for-byte unchanged.
- Pure-logic evidence libraries can implement request construction, wire
  admission, digest/freshness/audience/bindings/replay checks, and canonical
  transcript construction without bundling asymmetric cryptography, delegating
  signature verification to a caller-supplied verifier callback once a suite is
  pinned.
- Later cryptographic suite pinning (`ed25519`, `es256`) requires zero breaking
  changes to the request envelope or transcript layout.

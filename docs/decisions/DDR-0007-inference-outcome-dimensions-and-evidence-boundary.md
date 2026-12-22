---
id: "DDR-0007"
title: "Inference Outcome Dimensions and the Dispatch Evidence Boundary"
status: "proposed"
date: "2026-12-09"
last_updated: "2026-12-22"
deciders: ["@3leapsdave", "entarch"]
scope: "inference-invocation/v0 outcome record"
tags: ["inference", "contracts", "outcome", "dispatch", "evidence"]
relates-to:
  - "schemas/inference-invocation/v0/semantic-validation.md (normative decision table)"
  - "schemas/inference-invocation/v0/transports/http-1.1.md (HTTP/1.1 transport profile)"
  - "schemas/inference-invocation/v0/dialect-profile.schema.json (dialect profile manifest)"
  - "schemas/inference-path-taxonomy/v0 (declared path identity)"
  - "EPR-0005 (test evidence independence)"
---

# DDR-0007: Inference Outcome Dimensions and the Dispatch Evidence Boundary

## Status

Proposed with `contract: inference-invocation/v0`.

## Context

A caller of an inference provider needs more from a failed call than an
error. It needs to know whether retrying could duplicate a billed or
side-effecting request, whether the provider ever answered, and whether the
answer is usable. Provider SDKs and command-line wrappers usually fold these
into one error type, and the folding differs per provider, per transport, and
per client library, so a host cannot write one retry or audit policy across
paths.

Two independent implementations (Go and Rust) must also agree on every
outcome, which requires each dimension to rest on evidence both can observe
under an explicitly selected transport and dialect profile.

## Decision

### 1. Three orthogonal outcome dimensions plus explicit profile identity

The outcome record carries three independent outcome fields alongside the
selected profile binding:

- **`status`** with its closed **`reason`**: what happened to the invocation
  (completed, refused, incomplete, provider failure, and so on).
- **`dispatch`**: what the implementation can prove about delivery:
  `not_sent`, `possibly_sent`, or `response_received`.
- **`attempts`**: how many host hand-offs the invocation made, `0` or `1`.
- **`profile`** (`{transport, dialect_id, revision}`): the pinned transport
  and dialect profile selected before dispatch under which the outcome was
  decided, required whenever `attempts` is `1` or
  `transport_failure_before_send` is reported (and optional on pre-selection
  local refusals).

The outcome dimensions are separate because they answer separate questions.
Cancellation, for example, is a status; whether the cancelled request may have
reached the provider is a dispatch fact. Retry safety is decided from
`dispatch`, never from `status`. Naming `profile` on the outcome prevents a
record under `http-1.1` from silently omitting `provider.http_status` while
keeping non-HTTP transport profiles free of fabricated HTTP status codes. The
schema forbids combinations that cannot occur; the decision table in
[semantic-validation.md](../../schemas/inference-invocation/v0/semantic-validation.md)
and the transport bindings (such as
[transports/http-1.1.md](../../schemas/inference-invocation/v0/transports/http-1.1.md))
are normative and are not repeated here.

### 2. Dispatch rests on positive evidence

`not_sent` (`attempts: 0`) is claimed only in the four cases where the host
knows positively that no hand-off occurred: `invalid_request` (local strict
JSON, schema, size, or turn-role check), `unsupported` (output-schema subset
or declared requirement declined locally), pre-attempt `cancelled` (cancelled
or deadline expired before hand-off), and `transport_failure_before_send`
(transport preflight or setup failed before hand-off).

`response_received` (`attempts: 1`) is claimed only when positive
final-response evidence defined by the selected transport profile was observed
(for `http-1.1`, a complete, valid final response head within the head bound;
a local subprocess launch or zero exit code alone is never evidence of a
provider response). Every other post-handoff case is `possibly_sent`
(`attempts: 1`). An implementation never infers `not_sent` from a generic
client or process error.

### 3. The attempt boundary is host hand-off

An attempt begins at the selected transport profile's hand-off boundary (for
`http-1.1`, when the request is handed to a connection, new or reused). On
HTTP stacks, the first written wire byte is not portably observable across
implementations, whereas connection hand-off is observable and conservative:
one hand-off may produce no request at the endpoint, and the host must never
re-dispatch an unstarted request on a second connection. When a transport
crosses into an opaque remote service or external process, `attempts` counts
host hand-offs (`0` or `1`) and makes no unverified claim about
provider-internal retries; qualification withholds v0 conformance from any
wrapper that may retry internally, invoke tools, or carry prior session state.

### 4. Copied provider facts do not override the decision

Transport protocol statuses (such as the HTTP status code in `DEC-09` and
`DEC-10`) and dialect-mapped native completion signals (`DEC-13` through
`DEC-15`) are inputs to the ordered decision table. By contrast, the copied
`outcome.provider.*` fields (`http_status`, `native_finish_reason`,
`native_error_type`, `request_id`, `reported_model`, `retry_after_ms`, and
`usage`) are filtered diagnostic facts carried beside the portable reason,
checked for pattern, numeric range, and credential non-disclosure. Omitting a
rejected fact or preserving an observed fact never overrides the `status`,
`reason`, or `dispatch` produced by the decision table. Native names stay in
`provider` (interpreted through `outcome.profile`), and local process exit
codes, signals, and stderr remain in host observation records outside
`outcome.provider`.

## Consequences

- Hosts write one retry and audit policy across providers and transports:
  retry is safe after `not_sent`, needs idempotency reasoning after
  `possibly_sent`, and is a new request after `response_received`.
- Vendor and harness dialect specifications can evolve in external dialect
  packages indexed by `dialect_profile` manifests without editing the portable
  core schemas, while new transports still require an explicit transport
  profile and independent qualification.
- Implementations whose HTTP stack cannot prove single hand-off must constrain
  their connection pool, own their connections, or propose a weaker contract
  openly.
- A declared path identity remains identity only; nothing in the outcome is
  evidence of where inference ran.

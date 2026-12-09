---
id: "DDR-0007"
title: "Inference Outcome Dimensions and the Dispatch Evidence Boundary"
status: "proposed"
date: "2026-12-09"
last_updated: "2026-12-09"
deciders: ["@3leapsdave", "entarch"]
scope: "inference-invocation/v0 outcome record"
tags: ["inference", "contracts", "outcome", "dispatch", "evidence"]
relates-to:
  - "schemas/inference-invocation/v0/semantic-validation.md (normative decision table)"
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
answer is usable. Provider SDKs usually fold these into one error type, and
the folding differs per provider and per client library, so a host cannot
write one retry or audit policy over several providers.

Two independent implementations (Go and Rust) must also agree on every
outcome, which requires each dimension to rest on something both can observe.

## Decision

### 1. Three orthogonal dimensions

The outcome record carries three independent fields:

- **`status`** with its closed **`reason`**: what happened to the
  invocation (completed, refused, incomplete, provider failure, and so on).
- **`dispatch`**: what the implementation can prove about delivery:
  `not_sent`, `possibly_sent`, or `response_received`.
- **`attempts`**: how many attempts the invocation made, 0 or 1.

They are separate because they answer separate questions. Cancellation, for
example, is a status; whether the cancelled request may have reached the
provider is a dispatch fact. Retry safety is decided from `dispatch`, never
from `status`. The schema forbids combinations that cannot occur; the
decision table in
[semantic-validation.md](../../schemas/inference-invocation/v0/semantic-validation.md)
is normative and is not repeated here.

### 2. Dispatch rests on positive evidence

`not_sent` is claimed only when the implementation knows no request could
have been written: the invocation ended in local checks, or connection
establishment failed before the request was handed to a connection.
`response_received` is claimed only when a final response head was read.
Every other case is `possibly_sent`. An implementation never infers
`not_sent` from a generic client error.

### 3. The attempt boundary is connection hand-off

An attempt begins when the request is handed to a connection, new or reused.
The first written byte would be a tighter boundary, but common HTTP stacks
do not expose it, and two implementations cannot agree on a boundary only
one of them can see. Hand-off is conservative: one attempt may produce no
request at the endpoint. It is also stronger than "at most one request at
the endpoint": an implementation must not re-dispatch an unstarted request
on a second connection, which some HTTP clients do by default. Qualification
therefore counts local hand-offs and endpoint requests separately.

### 4. Provider facts never decide the outcome

HTTP status and provider-native fields are carried as facts beside the
portable reason, filtered by pattern, range, and credential content. They
never change `status`, `reason`, or `dispatch`. Native names stay in facts so
the portable fields need no provider-name branches.

## Consequences

- Hosts write one retry and audit policy over every provider: retry is safe
  after `not_sent`, needs idempotency reasoning after `possibly_sent`, and is
  a new request after `response_received`.
- Implementations whose HTTP stack cannot prove single hand-off must
  constrain their connection pool, own their connections, or propose a
  weaker contract openly.
- A declared path identity remains identity only; nothing in the outcome is
  evidence of where inference ran.

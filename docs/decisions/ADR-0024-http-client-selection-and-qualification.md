---
id: "ADR-0024"
title: "HTTP client selection by required guarantee, with qualification obligations"
status: "proposed"
date: "2026-12-09"
last_updated: "2026-12-22"
deciders:
  - "@3leapsdave"
  - "entarch"
scope: "Crucible foundation / Rust HTTP clients in prims and tools"
tags: ["http", "transport", "cancellation", "qualification", "rust"]
relates-to:
  - "crucible ADR-0018 (multi-language prims)"
  - "crucible DDR-0007 (inference outcome dimensions and the dispatch evidence boundary)"
  - "schemas/inference-invocation/v0/transports/http-1.1.md (HTTP/1.1 transport profile)"
  - "crucible EPR-0005 (test evidence independence)"
---

# ADR-0024: HTTP client selection by required guarantee, with qualification obligations

## Status

**Proposed.** Acceptance needs review by maintainers of at least two
existing blocking-client consumers and one async consumer.

## Context

Rust prims and tools call HTTP services with different needs. Some make a
bounded blocking call and can tolerate waiting for a blocking operation to
end before cancellation takes effect. Others must regain control promptly
while a remote peer is silent, or must prove how many requests reached a
peer. One client cannot serve all of these without imposing a runtime on
consumers that do not need one, and a blanket migration of working clients
would change no promised behavior.

What consumers depend on are guarantees: bounded time, bounded bytes, no
replay, and an honest account of whether a request may have been delivered.
Those guarantees are easy to lose through client-library defaults, such as
redirect following, retries, transparent decompression, and recovery of
requests on stale pooled connections.

## Decision

### 1. Select the client by the guarantee the consumer promises

| Promised guarantee                                                                                                       | Client                                                                                                                                                                                                                                                                                           |
| ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A bounded blocking call; cancellation may wait for the blocking operation to end, and that latency is documented         | Blocking `ureq` with default features disabled (or pinned and inspected) and `rustls` selected.                                                                                                                                                                                                  |
| Prompt return of control on cancellation or deadline while the peer is silent                                            | Async `reqwest` with default features disabled and `rustls` selected, as an optional, feature-gated adapter that runs on the caller's Tokio runtime. A library does not start its own runtime or ship a blocking twin.                                                                           |
| Proof of connection-level behavior, or an observation or control the contract requires, that a higher-level client hides | A connection-owned transport, owning connection, TLS, and body lifecycle. Direct `hyper` is one example. Prefer established HTTP components; a narrowly implemented protocol subset is justified with evidence of what the higher layer hides, a named maintenance owner, and conformance tests. |

A library that offers live transport keeps request encoding, capability
checks, and response interpretation usable without I/O or a runtime.

### 2. Make every policy explicit; disable what a promised guarantee forbids

Each client is configured explicitly, and the resolved dependency features
are pinned and inspected. Every client states and enforces its policy for:

- redirects;
- retries, including protocol-level retry policies and recovery of
  unstarted requests on stale pooled connections;
- content encoding, with transparent decompression disabled (identity
  encoding only) unless the consumer explicitly authorizes content
  decoding;
- TLS, requiring `https` with verified certificate chains and hostname
  matching by default, failing closed before request dispatch unless the
  caller explicitly configures a loopback or private test-fixture
  exception;
- proxy handling, with ambient environment proxy discovery disabled unless
  explicitly opted in, and with credentials and authorization headers never
  sent across untrusted proxy or cleartext boundaries;
- the deadline, as one absolute monotonic budget over the whole exchange,
  including body reads;
- body size, with success and error bodies read incrementally to the cap
  plus one byte (`Content-Length` is never proof that a body fits), and
  when content decoding is enabled, enforcing that incremental cap-plus-one
  limit on decoded bytes as well as wire bytes.

A client that promises single-attempt or no-replay behavior disables
redirect following and every retry path, and either disables
stale-connection recovery or uses a pool profile under which
stale-connection recovery cannot occur. Another consumer that does not
promise single-attempt or no-replay behavior may explicitly authorize a
bounded retry or redirect policy, for example for an idempotent GET, and
records it as its own policy. Any authorized redirect policy forbids scheme
downgrade (such as `https` to `http`), constrains permitted destination
hosts, and strips credentials and authorization headers across origin
changes.

### 3. Qualify against shared fixtures before advertising a guarantee

A client configuration is qualified, per enabled HTTP version and over new
and reused connections, against out-of-process loopback fixtures matching
every guarantee it advertises.

Every qualified client configuration proves:

- cancellation before send yields zero requests at the endpoint;
- one monotonic whole-exchange deadline holds across head and body reads,
  and repeated small chunks cannot extend it;
- a body one byte over the cap fails closed for success and error statuses,
  and when content decoding is enabled, a compressed body whose decoded
  output exceeds the cap by one byte also fails closed.

A configuration that advertises single-attempt or no-replay behavior also
proves:

- a connection closed after a complete request yields exactly one request at
  the endpoint;
- redirect responses (`301`, `302`, `303`, `307`, and `308` with `Location`)
  never cause a second request;
- where a contract counts attempts locally, local assignment is counted
  independently of the endpoint's request count.

A configuration that advertises bounded redirects proves:

- redirect count limits hold, scheme downgrades and disallowed destination
  hosts fail closed without dispatch, and cross-origin redirects strip
  credentials and authorization headers.

A configuration that advertises prompt cancellation proves:

- stalled response heads and stalled response bodies return control promptly
  on cancellation or deadline expiry while the peer is silent.

Fixtures sequence events with server-side barriers and run under an
independent watchdog. A deliberately retrying or redirect-following subject
verifies that the grader detects violations. If a pinned build fails a
fixture and offers no control, the failure is recorded and the consumer
either constrains its configuration, moves to the next row of the table, or
revises its contract openly.

### 4. No fleet migration

Existing blocking clients keep their behavior. A client is revisited when its
consumers need a stronger guarantee or a test shows an advertised guarantee
is unmet.

## Consequences

- Async runtime cost is paid only by consumers that need prompt control.
- Guarantees are claimed from qualification evidence, not from feature flags
  or source reading.
- Consumers that need connection-level proof take on more transport code, by
  explicit decision.
- The connection-owned row is an exception for consumers whose contracts need
  it. It does not prescribe a custom HTTP implementation for other prims.

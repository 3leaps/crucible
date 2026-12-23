---
title: "Using Bounded Inference Invocations and Qualified Transports"
description: "Reader tour of contract: inference-invocation/v0, inference-path-taxonomy/v0, DDR-0007, and ADR-0024 — honest dispatch certainty for retry decisions, external dialect manifests, and guarantee-qualified Rust HTTP clients"
author: "prodmktg"
author_of_record: "Dave Thompson <dave.thompson@3leaps.net>"
supervised_by: "@3leapsdave"
date: "2026-12-23"
last_updated: "2026-12-23"
status: "draft"
category: "guide"
tags:
  - inference
  - http
  - transport
  - contracts
  - qualification
  - how-to
---

# Using Bounded Inference Invocations and Qualified Transports

**Status:** Non-normative adopter guide (`proposed` contract family).

The normative specifications are
[`schemas/inference-invocation/v0/`](../../schemas/inference-invocation/v0/README.md)
([`semantic-validation.md`](../../schemas/inference-invocation/v0/semantic-validation.md),
[`transports/http-1.1.md`](../../schemas/inference-invocation/v0/transports/http-1.1.md),
and
[`output-schema-subset.md`](../../schemas/inference-invocation/v0/output-schema-subset.md)),
[`schemas/inference-path-taxonomy/v0/`](../../schemas/inference-path-taxonomy/v0/README.md),
[DDR-0007](../decisions/DDR-0007-inference-outcome-dimensions-and-evidence-boundary.md),
and [ADR-0024](../decisions/ADR-0024-http-client-selection-and-qualification.md).
This guide explains why those pieces exist, how they fit together for retry,
audit, and transport selection, and what they deliberately leave outside the
contract. Where this guide and the normative specifications disagree, the
specifications win.

## One-sentence version

When a host sends one bounded, tool-free structured-output request to an
inference provider, it gets back a schema-checked result **or** an explicit
separation between _what happened_ (`status` + `reason`), _whether request
bytes could have crossed the wire_ (`dispatch`), and _which transport and
dialect rules decided that verdict_ (`outcome.profile`) — paired with
`ADR-0024`'s selection and qualification rules for Rust HTTP clients.

## Four building blocks (and what each is not)

Provider SDKs and CLI wrappers routinely collapse local input bugs, TLS
preflight failures, silent-peer timeouts, HTTP 429/503 responses, safety
refusals, and malformed JSON outputs into one opaque error string, while
silently retrying or following redirects underneath the caller. Crucible splits
the problem into four distinct layers so hosts can write one uniform retry,
billing-audit, and validation policy across providers:

| Building block                                                                                                                     | What it solves for an adopter                                                                                                                                                                             | What it is **not**                                                                                                                                             |
| ---------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **`contract: inference-path-taxonomy/v0`** ([schemas](../../schemas/inference-path-taxonomy/v0/README.md))                         | Gives reusable, vendor-neutral identities for `party`, `model_family`, exact source-native `model_pin`, and declared `path_identity` (with optional OpenTelemetry GenAI party aliases).                   | Not runtime telemetry, route-health monitoring, billing attribution, or evidence of where inference actually executed.                                         |
| **`contract: inference-invocation/v0`** ([schemas](../../schemas/inference-invocation/v0/README.md), DDR-0007)                     | Defines one bounded structured-output `invocation`, its three-dimensional `outcome` (`status`, `dispatch`, `attempts`) plus `outcome.profile`, and external `dialect_profile` indexes.                    | Not a multi-turn agent loop, tool-calling protocol, streaming protocol, retry/fallback router, or carrier for endpoints and credentials.                       |
| **`http-1.1` transport profile** ([`transports/http-1.1.md`](../../schemas/inference-invocation/v0/transports/http-1.1.md))        | Binds `DEC-06`..`DEC-12` onto HTTP/1.1 (`TR-HTTP-01`..`TR-HTTP-10`): single connection hand-off, no replay/redirects, identity encoding, and strict head (`65536` B) and body caps.                       | Not a license to assume HTTP/2, HTTP/3, or subprocess wrappers share HTTP/1.1 semantics (`^http` is reserved to `"http-1.1"` in `v0`).                         |
| **Guarantee-driven Rust HTTP client qualification** ([ADR-0024](../decisions/ADR-0024-http-client-selection-and-qualification.md)) | Specifies selecting and configuring Rust HTTP clients by promised guarantee (bounded blocking, prompt silent-peer cancellation, or connection-owned proof) and qualifying them against loopback fixtures. | Not a forced fleet migration of working blocking clients, and not reliance on library defaults (which often enable retries, redirects, or auto-decompression). |

## Why retry and audit logic must key on `dispatch`, not `status`

A caller seeing `status: "cancelled"` after a deadline expires still cannot tell
whether retrying is free. If cancellation fired during local schema validation
or before connection hand-off, zero bytes reached the provider; if it fired
while waiting for a slow model response, the provider may already be generating
and billing tokens.

`DDR-0007` solves this by keeping `status`, `dispatch`, and `attempts`
orthogonal across the ordered decision table (`DEC-01`..`DEC-18` in
[`semantic-validation.md`](../../schemas/inference-invocation/v0/semantic-validation.md)):

```mermaid
flowchart LR
  INV["Invocation<br/>(strict JSON, INV-01..07)"] --> PRE{"Local & pre-send checks<br/>(DEC-01..DEC-06)"}
  PRE -->|"Rejected or cancelled<br/>before hand-off"| NS["dispatch: not_sent<br/>attempts: 0"]
  PRE -->|"Single host hand-off<br/>(attempts: 1)"| WIRE{"Positive final-response<br/>evidence observed?"}
  WIRE -->|"No (cancelled pre-head<br/>or connection closed: DEC-07/08)"| PS["dispatch: possibly_sent<br/>attempts: 1"]
  WIRE -->|"Yes (valid final head<br/>received: DEC-07, DEC-09..18)"| RR["dispatch: response_received<br/>attempts: 1"]
  RR --> DEC18{"Valid envelope, normal finish,<br/>output matches output.schema?<br/>(DEC-18)"}
  DEC18 -->|"Yes"| OK["status: completed<br/>(exposes validated result)"]
  DEC18 -->|"No (DEC-07 mid-body,<br/>DEC-09..17)"| FAIL["Typed failure / refusal /<br/>incomplete / invalid_output<br/>(no result exposed)"]
```

Hosts drive retry and accounting from `dispatch` first, and only then inspect
`status` and `reason`:

| Observed `dispatch` (`attempts`) | What the host knows positively                                                                                                                               | Retry and audit posture                                                                                                                                 |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **`not_sent` (`0`)**             | Request failed local validation (`invalid_request`, `unsupported`), pre-attempt cancellation (`DEC-05`), or pre-send transport setup (`DEC-06`, e.g. `tls`). | **Safe to retry or reroute** after fixing the local cause; zero request bytes were handed to a connection.                                              |
| **`possibly_sent` (`1`)**        | Hand-off occurred, then cancellation (`DEC-07` pre-head) or connection loss (`DEC-08`, `completion_unknown`) happened before a valid final response arrived. | **Ambiguous delivery.** Do not blind-retry non-idempotent or budget-capped calls; reconcile against caller idempotency or budget policy first.          |
| **`response_received` (`1`)**    | Positive final-response evidence was observed (under `http-1.1`, a complete valid final head within `65536` bytes, recording `provider.http_status`).        | **Provider answered.** Retrying sends a second distinct request; branch on `status` + `reason` (`rate_limited`, `overloaded`, `refused`, `incomplete`). |

Three boundaries keep outcomes trustworthy across Go, Rust, and other language
implementations:

1. **Whole-document strict JSON, zero prose scraping:** Every parsed JSON artifact
   (invocation, outcome, output schema, dialect manifest, provider envelope, and
   model output text) requires RFC 8259 syntax, valid UTF-8 without unpaired
   surrogates, no duplicate keys after unescaping, max depth `128`, and bounded
   number tokens (`<= 1024` chars, `<= 4` significant exponent digits). No rule
   ever extracts JSON from surrounding prose or Markdown code fences, and
   `result` is exposed **only** under `DEC-18` (`completed`).
2. **Copied `provider.*` facts never override the decision table:** Observed
   `request_id`, `reported_model`, `native_finish_reason`, `native_error_type`,
   `retry_after_ms`, and `usage` are length-, range-, and credential-filtered
   diagnostic facts carried beside the portable reason. Under `http-1.1`,
   `provider.http_status` is required whenever `dispatch == "response_received"`
   and forbidden on non-HTTP profiles.
3. **Host telemetry stays in host records:** `path.path_ref` identifies a
   declared `inference-path-taxonomy/v0` path — never proof of where inference
   ran. Local subprocess PIDs, exit codes, signals, stderr, wall-clock latency,
   and caller correlation IDs belong in host observation records (such as
   `process-run/v0`), never inside `outcome.provider`. Model `result` payloads,
   prompts, credentials, and endpoint URLs must not be written to logs.

## Keeping vendor churn out of foundation schemas (`dialect_profile`)

Provider wire formats evolve constantly. Instead of baking vendor-specific
request/response envelopes into `3leaps/crucible`, `inference-invocation/v0`
keeps vendor specifications, conformance vectors, and wire fixtures in external
dialect packages indexed by [`dialect-profile.schema.json`](../../schemas/inference-invocation/v0/dialect-profile.schema.json):

- **Release-pinned contract digests (`contract_pins`):** Every `dialect_profile`
  manifest pins the exact SHA-256 digests of five Crucible artifacts
  (`semantic-validation.md`, `invocation.schema.json`, `outcome.schema.json`,
  `dialect-profile.schema.json`, and the bound transport profile such as
  `transports/http-1.1.md`). While `inference-invocation/v0` is `proposed`,
  changes to those pinned files are batched onto tagged Crucible releases
  (starting with [`v0.2.25`](../releases/v0.2.25.md)) so external dialect
  authors pin release tags rather than moving working trees.
- **Portable finish and content mappings (with optional `envelope_projection`):**
  The manifest indexes `schema_name_transmitted`, optional
  `http_overload_statuses`, finish-class mappings (`normal`, `refusal`,
  `content_filter`, `length_limit`, `context_limit`, `tool_request`, `pause`,
  `unknown`), content-item classifications (`max_output_text_items: 1`), and
  safe `provider_fact_sources` (never reading `Location`, `Set-Cookie`,
  credential headers, or URLs). Dialects with scalar or nested heterogeneous
  envelopes declare a digest-pinned `envelope_projection` that preserves
  refusals, tool calls, output cardinality, and unmapped items.
- **No silent spec/manifest split:** A dialect package whose `dialect_profile`
  manifest disagrees with its normative specification or conformance vectors on
  any binding or mapping is invalid and fails qualification.

## Selecting and qualifying Rust HTTP clients by promised guarantee (`ADR-0024`)

Contract rules such as `attempts <= 1` (`TR-HTTP-01`), no replay or redirect
following (`TR-HTTP-02`), identity encoding (`TR-HTTP-04`), and incremental
response caps (`TR-HTTP-06`) fail silently if an underlying HTTP library follows
`302` redirects, retries a closed pooled socket, transparently decompresses a
gzip bomb, or ignores cancellation while a peer stalls.

For **Rust** primitives and tools, `ADR-0024` specifies selecting the simplest
client tier capable of meeting the consumer's advertised guarantee, configuring
every policy explicitly (verified `https` by default, ambient environment
proxies disabled unless opted in, identity encoding by default or incremental
`cap + 1` limits on both decoded and wire bytes, one monotonic whole-exchange
deadline, and zero redirects, retries, or stale-pool recovery on single-attempt
paths), and qualifying each advertised guarantee against out-of-process loopback
fixtures without forcing a fleet migration of working blocking callers:

| Promised guarantee                                                                               | Required transport posture                                                                      | Rust client selection (`ADR-0024`)                                                                                              |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| **Bounded blocking call** (cancellation may wait for the blocking read within documented bounds) | Synchronous client with explicit deadline, incremental `cap + 1` body reader, and verified TLS. | Blocking `ureq` (`default-features = false` or pinned/inspected, `rustls`).                                                     |
| **Prompt return of control on cancellation or deadline while the peer is silent**                | Non-blocking client integrated with the caller's async scheduler; no hidden background pool.    | Async `reqwest` (`default-features = false`, `rustls`) as an optional feature-gated adapter running on the caller's Tokio loop. |
| **Connection-level dispatch proof or wire observation hidden by higher-level clients**           | Connection-owned transport managing socket, TLS, framing, and pool reuse directly.              | Connection-owned transport (for example direct `hyper`), justified by what higher layers hide plus conformance tests.           |

> [!IMPORTANT]
> **Maturity and qualification boundary (`proposed`):**
> `inference-invocation/v0`, `inference-path-taxonomy/v0`, `DDR-0007`, and
> `ADR-0024` are `proposed` (`v0` shapes may change before promotion; pin the
> signed [`v0.2.25`](../releases/v0.2.25.md) tag and artifact digests). The
> synthetic profiles in `schemas/inference-invocation/v0/examples/`
> (`synthetic-http.dialect.json` and `synthetic-local.dialect.json`) are
> vendor-free offline witnesses for schema and profile-binding controls—they do
> not qualify live provider adapters or HTTP client stacks, and public
> wire-level behavioral vectors for a synthetic `http-1.1` dialect remain a
> required gate before `inference-invocation/v0` leaves `proposed` status.

## Where to pin and verify

- Schemas and normative semantics:
  [`schemas/inference-invocation/v0/`](../../schemas/inference-invocation/v0/README.md)
  and
  [`schemas/inference-path-taxonomy/v0/`](../../schemas/inference-path-taxonomy/v0/README.md)
- Release-pinned `contract_pins` SHA-256 digests:
  [`docs/releases/v0.2.25.md`](../releases/v0.2.25.md)
- Offline contract and profile-binding controls:
  `scripts/test-inference-invocation-controls.sh` and
  `scripts/test-inference-invocation-controls.py`

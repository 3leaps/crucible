---
title: "Data Acquisition Contract"
description: "Proposed source policy, selected acquisition scope, and shared-capacity registration outcomes"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-10-17"
maintainer: "core-standards"
reviewers: ["architecture", "security", "data-engineering"]
approvers: ["lead-maintainer"]
tags: ["acquisition", "data", "budgets", "provenance", "contract"]
content_license: "CC0"
relatedDocs:
  - "docs/standards/data-artifact-contract.md"
  - "schemas/coverage-attestation/v0/README.md"
  - "docs/standards/durable-record-contract.md"
  - "docs/standards/segmented-snapshot-contract.md"
  - "docs/decisions/ADR-0014-data-acquisition-contract.md"
audience: "implementers"
---

# Data Acquisition Contract

## Maturity and boundary

`contract: data-acquisition/v0` is a **proposed experimental** contract for
upstream acquisition policy, a selected work scope, and a shared-capacity
registration outcome. It is independent of programming language, scheduler,
transport implementation and storage engine. A structural match is not a
qualified runner, authenticated review, lawful-access determination or export
authorization. No implementation is certified by publishing these schemas.

The governed objects are:

- **Source policy:** the entity/source parent budget, supplied terms review,
  transport declarations, target vocabulary and redistribution boundary.
- **Acquisition plan:** exact policy and work-manifest pins, original and selected
  scope, cadence, and any attributed compromise.
- **Registration result:** an unavailable, rejected, indeterminate or persisted
  allocation outcome. It never substitutes for per-attempt runtime admission.

This family does not define a downloader, price model, scheduler, authentication
protocol, data parser, storage layout or distributed lease algorithm. The first
meter profile is rolling-window only. Multi-host authority, fixed-window and
token-bucket semantics require separately reviewed profiles. Do not infer those
profiles from a backend's product name.

## Identity and trusted resolution

Resolve the hostless capability through a trusted, pinned `contract.json`.
Instances MUST NOT choose their own schema registry. All objects are closed;
unknown fields, enum values, duplicate JSON keys and invalid pins fail closed.
Many JSON parsers silently keep the last duplicate member, and JSON Schema
validators see only the parsed value, so a consumer MUST detect duplicate keys
while reading the bytes, before shape validation.

A pin is `{id, digest}`. Its `sha256:` digest binds the **exact UTF-8 document
bytes**, including whitespace. Resolve both fields and verify the bytes before
using the object. Reformatting produces a new pin. This family makes no RFC 8785
canonicalization claim. Source identity, plan identity, capture observation and
content identity remain distinct. A repeated content hash does not collapse
separate observations or terms versions.

`entity` identifies the consumer whose activity shares a source's budget;
`source` identifies the upstream policy domain. All jobs and machines using that
authority MUST share its parent budget. Creating another plan, credential or
worker does not create more capacity. A source domain must cover the provider's
actual policy scope, including aliases or endpoints that share a limit.

### Instants

Every timestamp, including timestamp-valued variants, is an RFC 3339 date-time
with an uppercase `Z` UTC designator. Consumers compare exact parsed instants,
never strings. A consumer that cannot represent a value's precision exactly
MUST refuse it rather than truncate or round, so a sub-resolution ordering can
never pass. The wire format sets no precision limit. The fixture checker in this
repository resolves microseconds, refuses non-zero digits beyond six, and accepts
trailing zero digits. Its parser is the strict RFC 3339 profile, not a permissive
ISO 8601 reader. A consumer with finer exact resolution may accept a value this
checker refuses; see [checker profile](#checker-profile).

## Source policy

Schema: `source-policy.schema.json`.

### Access terms and review

`access_terms` carries a supplied current terms digest, reviewed digest,
reviewer role/seat and UTC review time. Equality is a necessary gate, not proof
that the observed digest is current or that a review was authorized. A runner
MUST verify current terms through its trusted observation/review mechanism before
new work. A changed digest, missing review or unavailable required observation
blocks new admission. Historical captures retain their original policy pin.

A terms or meter review after the plan's start is not prior approval. Actor
identifiers are opaque, scope-qualified role/seat records, not signatures.
Credentials MUST be referenced by name. Inline values are forbidden.
`credential_ref.name` is an opaque reference token resolved by the runner's
trusted secret store or environment. A name that carries secret material, such
as a token, a password or a URL with userinfo, is non-conformant. Neither the
schema nor the fixture checker can detect that; they constrain only shape.

When `credential_ref.kind` is `environment` or `secret_store`, an optional
`placement` object declares how the runner applies the resolved secret at
request time (HTTPS-only):

- `in: "header"`: sends the credential in `header_name` (RFC 9110 token,
  forbidding hop-by-hop, framing, and runner-managed transport headers:
  `Host`, `Content-Length`, `Transfer-Encoding`, `Connection`, `Upgrade`,
  `Proxy-Authorization`, `TE`, `Trailer`, `Keep-Alive`, `Range`, `If-Range`,
  `If-None-Match`, `Accept-Encoding`, `Accept`, `User-Agent`, and `Cookie`,
  matched case-insensitively). When `scheme` is present, the header value is
  `<scheme> <resolved_secret>` (e.g. `Bearer <token>`); when `scheme` is
  absent, the header value is `<resolved_secret>`.
- `in: "query"`: RFC 3986 percent-encodes `param_name` and `<resolved_secret>`
  (leaving only unreserved `ALPHA / DIGIT / "-" / "." / "_" / "~"` unescaped)
  and appends `param_name=<encoded_secret>` to the request query string.
  `param_name` MUST satisfy the same invisible/whitespace/control/format
  prohibition as `endpoint_uri`. Query-string placement is **weaker** than
  header placement because intermediate proxies, load balancers, and server
  access logs commonly record request query strings; use header placement
  whenever the provider supports it, and record `placement.in`
  (`credential_placement_class`) in run evidence so downstream readers know
  which exposure class applied.

Normative credential-application rules:

- The resolved secret value MUST NEVER appear in journals, manifests, ledgers,
  artifact provenance, errors, or logs — including any rendered request URL or
  `Link`-derived URL. Redaction MUST cover every surface where a URL is recorded
  or emitted; for query-placed credentials, the redacted URL replaces the
  credential value with `[REDACTED]` (percent-encoded as `%5BREDACTED%5D`).
- **Target request identity** (distinct from registration `request_id` /
  idempotency keys) is `sha256:` followed by lowercase hex over the UTF-8 bytes
  of the canonical request URL as declared, excluding the resolved secret value
  (for targets without `parameter_profile`, the endpoint URI alone; with
  `parameter_profile`, `endpoint_uri + "?" + canonical_query`). Two runs with
  different credentials against the same target and parameter profile produce
  the same target request identity; targets without `parameter_profile` or
  `placement` keep their existing identity unchanged.
- Before dispatch, the runner MUST verify that the resolved secret value is at
  least 8 UTF-8 bytes long (rejecting empty and short secrets to avoid
  false-positive echo detection) and contains no CR (`\r`), LF (`\n`), or NUL
  (`\0`) characters; any violation or missing secret refuses before dispatch as
  `credential_resolution_failed` (not started / permanent; zero requests
  charged) without echoing the secret value.
- Runners MUST refuse HTTP 3xx redirects by default. A credential is ONLY ever
  sent to the target's confined HTTPS origin; never forward it across redirects
  or unconfined `Link` next-page origins.

v0 target URLs are https and exclude userinfo, query strings and fragments. The
`?` and `#` delimiters are refused even when the query or fragment is empty.
No invisible character may appear anywhere in the URL: any Unicode whitespace
(including U+00A0, U+0085 and U+2028), any C0 or C1 control or DEL, and any
format character (Unicode category Cf, such as zero-width and bidirectional
marks). Target and `Link` hostnames use one deterministic host-normalization
profile for both comparison and dispatch: ASCII-only hostnames compared
case-insensitively after ASCII lowercasing (uppercase ASCII such as
`XN--FA-HIA.INVALID` is accepted; internationalized domains MUST already be
encoded as ASCII punycode `xn--...` labels; raw non-ASCII Unicode hosts,
percent-encoded host octets (any `%` in the host, such as `fa%C3%9F.invalid`),
and trailing-dot FQDNs such as `example.invalid.` are refused with
`unsafe_target_url` on targets and `unsafe_next_page_url` on `Link` URLs so
comparison and transport serialization never diverge). Percent-escaped octets
such as `%3F` in the path remain ordinary path content. Query parameters belong in a
digest-pinned parameter profile (`parameter-profile.schema.json`), referenced by
`target.parameter_profile` (`{id, digest}` over exact UTF-8 bytes):

- Every declared `target.parameter_profile` pin MUST be resolved and
  byte-verified against the referenced profile bytes before semantic acceptance;
  missing profile bytes or a digest/ID mismatch refuses with
  `parameter_profile_pin_mismatch`.
- Parameters are an ordered list of `{name, value}` pairs (at most 64 entries;
  `name` 1–128 chars, `value` 0–1024 chars). Every `name` MUST satisfy the same
  invisible/whitespace/control/format-character prohibition as `endpoint_uri`
  (no ASCII space `U+0020` or any other whitespace). Every `value` MUST NOT
  contain any C0 or C1 control, DEL, format (`Cf`), or non-space whitespace
  character (`\t`, `\r`, `\n`, `U+00A0`, `U+0085`, `U+2028`, etc.); ordinary
  printable ASCII space (`U+0020`) IS permitted in `value` and is canonically
  percent-encoded as `%20`. Violations in parameter-profile or paging query
  parameter names (`offset_param`, `limit_param`, `cursor_param`) refuse with
  `unsafe_parameter_value`. The same `name` hygiene rule applies to
  `credential_ref.placement.param_name`, which refuses with
  `unsafe_credential_placement`.
- `duplicate_names` declares whether repeated parameter names are forbidden
  (`forbid`, refusing duplicates with `duplicate_parameter_name`) or preserved
  in order (`preserve_order`).
- **Canonical query serialization:** encode each `name` and `value` with
  RFC 3986 percent-encoding (leaving only unreserved `ALPHA / DIGIT / "-" / "." / "_" / "~"`
  unescaped; all other UTF-8 octets encoded as uppercase `%XX`), preserve the
  declared order, and join `name=value` pairs with `&`. Target request identity
  covers this canonical serialization.
- Secret-bearing values are forbidden in parameter profiles (use
  `credential_ref` with `placement`). Query parameter names MUST be distinct
  across the three sources — a target's `parameter_profile` (when present), a
  query-placed `credential_ref.placement.param_name`, and any declared paging
  query parameters (`offset_param`, `limit_param`, `cursor_param`) — and
  credential/paging parameter names MUST be pairwise distinct from one another
  independently of whether `parameter_profile` is present. Repetition within
  `parameter_profile` is governed by `duplicate_names`. Any cross-source or
  credential/paging collision refuses with `parameter_name_collision`. This is not a general detector of secrets hidden in paths or
  arbitrary text. Passing these checks is not a claim that a URL is safe to
  request: loopback, link-local, private and metadata destinations remain
  syntactically valid, and a qualified runner applies its own destination policy
  before any fetch.

### Budgets and defaults

`meters.requests` is required. Body-byte and error meters may be absent only
when `meter_review.unconfigured` lists exactly those absent meters. Absence means
**unconfigured and reviewed**, not unlimited provider permission. An explicit
zero refuses new work. A zero concurrency limit also refuses new work.

Each meter declares `rolling_window`, a positive window in seconds and a limit.
A declared burst MUST be positive and cannot exceed its rolling-window limit.
This condition alone does not prove that a transport respects every rolling
interval. The runtime governor must enforce the selected window semantics.

When omitted, `headroom_bps` is **2000**: reserve 20% and plan against 80% of the
stated ceiling. Effective quantities MUST be recorded and rounded conservatively;
round capacity downward, required time upward. A caller may choose more headroom.
An explicit value is part of the reviewed policy, never silently overwritten.
JSON Schema default annotations do not apply values; an adapter must do so.

An omitted byte-meter `basis` means `response_body`. `transfer` is a distinct
basis. A runner MUST refuse a basis it has not qualified. Body bytes do not imply
headers, transport framing, prefetch or unread response bodies. The per-response
body cap bounds permitted exposure; declared or observed size is not a reason to
omit an overrun-detection allowance when the implementation consumes one.

Before sending each request, the runtime must reserve its request charge,
worst-case qualified byte exposure and potential error exposure atomically
against the parent authority. Outstanding exposure MUST NOT expire merely
because its admission window elapsed. A sent request remains charged, including
429 responses. Unknown outcomes retain conservative exposure until reconciled.
Retry-After and source cooldown apply across all children. Local storage failures
and upstream failures may have separate classifications, but consumed bytes and
request charges remain accounted for.

This family does not select one settlement-time convention. An adopter profile
MUST name which timestamps charge requests, bytes and errors and demonstrate that
all retries, partials and crash recovery follow that convention.

### Targets and availability

A versioned target set declares stable target IDs, endpoints and a closed set of
variant dimensions. Each target assigns every declared dimension exactly once;
`variants` is empty only when no dimensions are declared. v0 has no omitted-
dimension wildcard or default expansion, and optional or not-applicable
dimensions need a future explicit model rather than inference. Enum values must
be members of their declared vocabulary; revision values are opaque; timestamp
values are UTC instants under the rules below. Unknown dimensions and duplicate
target/dimension identifiers are refused.

A policy catalog holds at most 4096 targets; one plan scope selects at most 256.
These are separate bounds. A plan claims only its own selected scope, never the
whole catalog, and a consumer MUST NOT silently split an oversized selection
into several plans. Separate plans for one entity/source still share its parent
budget.

Every paged endpoint declares a completion rule and page-size ceiling. Cursor and
total-count rules name their required fields. Successful HTTP status is not proof
that a response is complete, valid or within the intended target grid. Required
probe evidence and response validators belong to a digest-pinned adopter profile;
absence of a qualified validator cannot become a completeness claim.

When a paged endpoint declares `paging.style`, the runner executes page walking
under these normative rules:

- **Response format and field addressing:** `offset_limit`, `cursor`, and
  `link_next` with `completion_rule: "empty_page"` operate on JSON response
  bodies. `cursor_field` (string cursor or `null`/absent), `total_field`
  (non-negative integer within the I-JSON safe integer range `0` to `2^53 - 1`,
  i.e. `9007199254740991`), and `items_pointer` (JSON array; `""` for a root
  array or `/...` for a nested array) use RFC 6901 JSON Pointer syntax with
  ASCII-only array indices (`0` or `[1-9][0-9]*`). Any non-conforming response
  — invalid JSON when JSON is required, a `cursor_field` value that is neither
  string nor `null`/absent, a missing or non-array `items_pointer`, a
  missing/non-integer/negative/`> 2^53 - 1` `total_field`, a `total_field`
  value that changes between pages, or more than `page_size_max` items returned
  — is a response-validation failure and ends the walk as `aborted` without
  committing that page.
- **Query parameter ordering (non-`Link` paged requests):** serialize query
  parameters in deterministic order: (1) `parameter_profile` parameters in
  declared order (if present), (2) paging parameters (`offset_param` before
  `limit_param` for `offset_limit`; `cursor_param` for `cursor`), and (3) a
  query-placed credential `param_name` last.
- **Valid `style × completion_rule` matrix and required bounds:** `max_pages`
  and `artifact_mode` (`per_page` in v0; multi-page assembly belongs to
  downstream consumers) are REQUIRED whenever `style` is declared.
  - `offset_limit` (`completion_rule`: `empty_page` or `total_count`; requires
    `offset_param`, `limit_param`, `items_pointer`, and `total_field` for
    `total_count`): each request sends `limit_param=<page_size_max>` and
    `offset_param=<current_offset>` starting at `initial_offset` (default `0`),
    advancing `offset` by the number of items returned. For `total_count`, the
    walk is `complete` once `offset` after advancing is `>= total`.
  - `cursor` (`completion_rule`: `no_next_cursor` or `empty_page`; requires
    `cursor_param`, `cursor_field`, and `items_pointer` for `empty_page`): page
    1 omits `cursor_param`; subsequent pages pass the extracted string cursor
    until the cursor is absent/`null`/`""` (`no_next_cursor`) or the items array
    is empty (`empty_page`).
  - `link_next` (`completion_rule`: `no_next_link` or `empty_page`; requires
    `link_rel: "next"`, and `items_pointer` for `empty_page`): parses RFC 8288
    `Link` response headers, supporting multiple `Link` headers, multiple
    comma-separated link values per header, and multi-token `rel` attributes
    (e.g. `rel="next last"`). If multiple `Link` entries declare `rel="next"`
    with differing URI references, refuse with `unsafe_next_page_url` (identical
    duplicate targets deduplicate to one URI).
- **No-progress and incomplete-continuation protection:** if a provider returns
  a cursor or resolved next URL that equals one already used in the current walk
  (including an empty `Link` target resolving to the request just sent), or
  returns zero items on an `offset_limit` + `total_count` page before
  `offset >= total`, or omits continuation (`cursor` or `Link`) on an
  `empty_page` walk while the page's items array is still non-empty, end the
  walk as `aborted` rather than looping to `max_pages` or falsely reporting
  `complete`. (Across a crash resume, a runner only knows the journaled
  position, so duplicate-token detection across the crash boundary is
  best-effort.)
- **HTTP status handling, per-page charging, retries, and crash resume:** every
  page request atomically reserves and charges the parent authority's meters
  (`requests`, `body_bytes` reserved at `response_body_cap_bytes` before
  dispatch, `errors`). Only HTTP `2xx` responses may commit a page. `429` and
  `5xx` responses (including `503` with `Retry-After`) are transient page
  failures: retry the same page index, with each retry charged and honoring
  `Retry-After` through the governor. `3xx` (default redirect refusal),
  `401`/`403` (credential/permanent failure, with no secret echoed), other
  `4xx`, and `1xx` responses MUST NOT commit a page (even if the error body is
  JSON) and end the walk as `aborted`.
  Paged API requests are unconditional and MUST NOT use HTTP `Range` resume
  across pages. A runner with a **local private crash-resume journal**
  (protected at credential-class handling at rest) MAY store the raw cursor or
  resolved next URL (with any echoed query credential `param_name` stripped) so
  execution can resume after a crash without silent loss. A runner without a
  private crash-resume journal cannot resume after a crash: that walk ends as
  terminal `aborted`, and restarting from page 1 is a new walk/attempt.
- **Cursor and next-page token hygiene:** provider cursors and `Link` next URLs
  may embed signed tokens or credentials. Public surfaces (manifests, ledgers,
  artifact provenance, evidence, errors, and logs) MUST NEVER echo raw cursor
  values or raw next-page query strings; record only an opaque reference or
  `sha256:` digest.
- **Origin and path confinement (`link_next`):** relative `Link` URI references
  (e.g. `/api/v1/series?page=2`, `?page=2`) are resolved against the request URL
  just sent per RFC 3986 §5 BEFORE confinement checks. Followed `Link` URLs are
  used as given — the runner MUST NOT re-apply `parameter_profile` to them. If a
  provider echoes a query-placed credential's `param_name` in a followed `Link`
  URL (matched after percent-decoding parameter names, e.g. `api%5Fkey` ==
  `api_key`), the runner MUST strip all occurrences of `param_name` before
  journaling or recording and re-apply the runner's resolved credential once at
  dispatch without duplication. Before requesting ANY followed next-page URL,
  the runner MUST verify on every page that:
  1. The URL is `https`, carries no userinfo, fragment, backslash (`\`), or
     invisible characters.
  2. Its host satisfies the deterministic ASCII-only case-insensitive
     normalization profile (no raw non-ASCII Unicode hosts, no percent-encoded
     host octets `%`, no trailing-dot FQDNs) and matches the target's exact
     declared origin (scheme, normalized host, explicit or default port `443`).
  3. Its raw path contains no empty interior segments (`//`), no exact dot
     segments (any path segment equal to `.` or `..`; dotted filenames such as
     `file.v2.json` or `/.well-known/` are allowed), and no percent-encoded dot,
     slash, or backslash sequences (`%2e`, `%2f`, `%5c`, case-insensitive);
     after RFC 3986 §6.2.2 normalization, its path matches `allowed_path_prefix`
     (defaulting to the target `endpoint_uri` path) on a segment boundary
     (`path == prefix` or `path.startswith(prefix.rstrip("/") + "/")`).
     Any violation refuses with `unsafe_next_page_url` before dispatch, and
     credentials are never sent to an unconfined URL.
- **Response secret-echo refusal:** before keeping or committing any `2xx` page
  when a resolved credential secret is active, the runner MUST check for secret
  echo in the response and refuse the page without rewriting it:
  1. For `link_next` with query-parameter placement, strip all occurrences of
     the declared placement `param_name` (matched raw or percent-encoded, e.g.
     `api%5Fkey`) from the resolved next URL first.
  2. For header placement, strip nothing from the next URL.
  3. Let `s` be the resolved secret's UTF-8 bytes. A byte haystack `h` echoes
     `s` if `h` contains a contiguous sequence matching each byte `b` of `s`
     either literally (`b`) or as its single-layer percent-encoded triplet
     `%XX` (ASCII case-insensitive hex digits). Any haystack byte, including
     `%`, may match the same secret byte literally; a `%` that does not begin
     a valid `%XX` is a literal byte. When `s` contains `%`, implementers MUST
     explore both the literal `%` and `%25` alternatives (for example with an
     NFA matcher), because a greedy single-choice matcher diverges on secrets
     such as `%25abcde` vs `%abcdefg`. Check the following haystacks:
     - **Body:** the raw response body bytes, plus every decoded JSON object
       key and string value (recursively, encoded as UTF-8; JSON numbers,
       booleans, and `null` are covered only by the raw-bytes check). Invalid
       JSON bodies are refused as `aborted` regardless of echo-check order.
     - **Cursor:** the extracted `cursor` string encoded as UTF-8.
     - **Next URL:** the remaining next URL after step 1 (fragments are already
       refused by confinement as `unsafe_next_page_url`).
       If any haystack echoes `s`, refuse the page before keeping or committing
       it and end the walk as `aborted`. Earlier already-committed pages remain
       effects. Double-encoding (`%25XX`), `+`-for-space, HTML entities, base64,
       case-changed secrets, secrets split across JSON strings, and numeric
       re-forms are out of scope (source-side residuals). Low-entropy secrets
       (even at 8+ bytes) or APIs that legitimately echo the secret value as an
       identifier can abort valid walks.
- **Typed completion states and provenance:** paging that stops early MUST NEVER
  look like a complete capture. Non-terminal continuation is `in_progress`. A
  terminated walk MUST record one of four terminal states in both the journal
  and artifact provenance:
  - `complete`: the declared `completion_rule` was satisfied (not a
    data-completeness claim; semantic completeness still requires a qualified
    adopter validator).
  - `truncated_max_pages`: stopped because `pages_fetched >= max_pages` while
    more pages remained (stop reason `paging_limit_exceeded`).
  - `truncated_budget`: parent budget exhausted before the completion rule was
    satisfied.
  - `aborted`: crash without resume, response-validation failure, or unrecovered
    error; resume is impossible.

  Truncated walks seal committed pages individually (`artifact_mode:
"per_page"`) with their typed partial state and MUST NOT count as complete
  coverage for recurring cadence. Run provenance records:

  | Field                        | Meaning                                                                                                                                                                                       |
  | ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
  | `completion_state`           | `complete`, `truncated_max_pages`, `truncated_budget`, or `aborted`                                                                                                                           |
  | `pages_fetched`              | Count of committed pages (non-negative integer)                                                                                                                                               |
  | `page_digests`               | Ordered list of `sha256:` digests, one per committed page, computed over the exact response body bytes as received (after transfer decoding, identity content-coding), not re-serialized JSON |
  | `credential_placement_class` | `none`, `header`, or `query` (exposure class applied)                                                                                                                                         |
  | `artifact_mode`              | `per_page`                                                                                                                                                                                    |

A declared source deletion window is a planning bound. Recurring effective
cadence MUST be strictly shorter than that window. This does not prove that an
already old object survives until the next capture. Runtime source-age checks,
late publication, gaps and deletion-lag alarms remain separately qualified.

### Redistribution

Access review and redistribution review are separate. `redistribution` always
retains `block_export` as the default; a reviewed terms reference does not grant
an export capability. Export authorization comes from a separate trusted policy.
Removal/correction signals may require a tombstone and export hold; a missing
index entry alone is not proof of the reason for disappearance.

## Acquisition plan

Schema: `acquisition-plan.schema.json`.

The plan pins the source policy and a work manifest, names the exact target-set
version, and records its creation/start times. A work manifest is resolved under
a trusted adopter profile that declares its schema, target expansion, request
count, size bounds and completion rules. This family does not fetch or execute
instance-supplied references. A plan with unresolved required inputs is not ready
for registration or execution.

`original_scope` and `effective_scope` contain between 1 and 256 unique target
IDs and a time-scope token. Both use the policy's target vocabulary. A recurring plan declares original and
effective cadence. One-off plans declare neither.

A changed scope or cadence requires `compromise`: chooser, prior choice time,
reason, kind, effective limit and explicit exclusions. The declared limit MUST
match the actual effective scope/cadence. The initial kinds are:

- `lower_frequency`: only cadence increases; target/time scope is unchanged.
- `fewer_targets`: effective targets are a strict subset; time/cadence unchanged.
- `time_scope`: a different time-scope token, unchanged targets/cadence. The
  adopter profile must validate that the new time scope actually narrows work.

A choice never bypasses budget feasibility. Plans remain advisory with
`execution_authorization: none`. Before execution they require entity/source
registration **and** per-attempt admission under a qualified authority.

Scope exclusions, chooser, time and reason MUST propagate into downstream
coverage evidence. A declaration of planned scope uses unknown acquisition
coverage, with no acquired-volume or completeness claim. Actual captures and
extraction later establish their own observed evidence. In particular, choosing
weekly snapshots cannot be reported as complete daily-vintage coverage.

## Registration result

Schema: `registration-result.schema.json`.

The result binds request/idempotency identities, entity/source, policy and plan
pins, and UTC recorded time. Consumers verify those pins against the submitted
request and trusted authority; a matching shape alone is insufficient.

| Outcome         | Meaning                                                                                                                  |
| --------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `unavailable`   | No qualified registration service was available; no allocation receipt is returned.                                      |
| `rejected`      | The authority explicitly refused the proposal; no allocation receipt is returned.                                        |
| `indeterminate` | The caller cannot establish whether a write occurred; a reconciliation key is required. No new capacity may be inferred. |
| `registered`    | The named authority durably recorded the named allocation under its declared failure model.                              |

Only `registered` carries an authority and allocation. The first authority shape
is `single_owner`, with epoch, digest-pinned authority profile and declared
failure model. The profile must explain how ownership is enforced and how stale
owners are fenced. Naming an epoch or using an object bucket is not fencing.

An allocation binds a positive-duration, half-open time interval
`[opens_at, closes_at)` and request quantity, plus
a quantity for each configured byte/error meter and none for an unconfigured
meter. Each quantity MUST NOT exceed that meter's ceiling for the interval: the
headroom-adjusted limit, rounded down, times the number of windows that the
interval spans, rounded up. This is a necessary bound on one allocation in
isolation. It is not evidence that a request schedule is feasible or that every
rolling window inside the interval is respected.

A set of allocations shares the parent budget. Allocations that touch, such as
one closing at the instant the next opens, share every rolling window that
straddles their boundary. Unused capacity does not carry over to a later
interval, and usage late in one interval still counts against the windows that
cover the start of the next. For any span from one allocation's `opens_at` to
another's `closes_at`, the summed quantities of the allocations wholly inside
that span MUST NOT exceed the meter's ceiling for the span. That is a necessary
condition the fixture ledger checks, not a full rolling-window schedule proof.
The authority MUST check all overlapping plans against the same parent policy
and persist the decision before returning `registered`.

### Replay and request identity

An idempotency key is scoped to the entity/source of the registration, not to an
authority instance, process or epoch. Within that scope:

- `request_id` names one logical registration request. Every attempt to submit
  that request, including retries after timeouts and after an indeterminate
  result, carries the same `request_id` and the same `idempotency_key`. A
  request id never moves to another key and a key never names another request.
- The key binds the full proposal: request id, policy pin and plan pin. Reusing
  a key for a different proposal is refused.
- Once a key has a `registered` or `rejected` result, every replay returns that
  exact original result. A later `unavailable` or `indeterminate` entry for that
  key is not a conforming replay and is refused; observations of transport
  failure after finality need a separate model. A later authority epoch inherits the keys and results
  of earlier epochs; ownership changes never reissue, rewrite or forget them.
- `unavailable` and `indeterminate` are attempt outcomes, not final results.
  An attempt that later resolves records the resolved result under the same key.

An uncertain write requires reconciliation; silence does not mean rejection. No
default expiry may release unknown sent-attempt exposure. Scheduling allocation
and runtime attempt exposure are distinct lifecycles.

### Reconciliation (deferred)

v0 defines no portable reconciliation request or result. An `indeterminate`
result names a `reconcile_key` only. A qualified authority profile MUST define
the lookup identity, return the exact original result for a write it accepted,
state its retention of reconcilable results, and say how late or in-flight
writes are handled. An unknown or absent lookup is neither a rejection nor fresh
capacity. A caller MUST NOT expire, or retry under a fresh idempotency key, an
indeterminate registration. A stub `unavailable` result stays valid because it
allocates nothing. The fixtures in this repository make no reconciliation
conformance claim.

Even a registered result carries `execution_authorization: none`: it records
capacity, not a transferable permission to send requests. A runner still checks
trusted current policy, terms, ownership and each attempt's remaining budget.
Unavailable or stub adapters MUST NOT fabricate registered/admitted outcomes.

## Checker profile

The fixture checker in this repository runs one profile: exact timestamps to
the microsecond and the `response_body` byte basis. The contract allows other
consumers to represent finer timestamps exactly or to qualify the `transfer`
basis. Vectors whose outcome depends on the profile carry a `checker-profile.json`
label naming the profile dimension and the reason, or acceptance, that a consumer
outside the profile would produce. An adopter with a different profile uses those
labels rather than treating the vector as a universal refusal.

## Composition and qualification

- `data-artifact/v0` describes sealed captured representations and protection.
- `coverage-attestation/v0` describes observed or declared coverage and gaps.
- `durable-record/v0` may carry revisioned policy/plan/result records; adopting
  it requires its own exact revision and receipt semantics.
- `segmented-snapshot/v0` may publish a sealed graph of immutable artifacts;
  it is not a mutable queue or live governor journal.
- Application-control's information-source catalog describes an application's
  emitted state/telemetry, not this upstream acquisition policy.

Bucket-compatible adopters can create immutable blobs, sealed event segments and
manifests. A listing yields candidate heads; claims about latest or complete
history require a declared listing/consistency profile and verified committed
chains. Replay uses an explicit committed cut. Retention must preserve all bytes,
bases and deltas needed for every promised historical cut. Physical deletion is
a scoped operation with evidence; a tombstone changes the logical view only.

The fixture controls check structure, pins and selected semantic rules. They do
not exercise a source, prove every rolling interval, allocate capacity, observe
live terms, authenticate actors or qualify durability. Adopters must publish
profile-specific refusal and failure-boundary evidence before claiming those
behaviors. Proposed v0 schemas and publication are not stable promotion.

## Refusal reasons

The reasons below are a portable vocabulary for fixtures and adopter evidence,
not a precedence algorithm. A runtime may use richer diagnostics provided it can
map them to these reasons. An input that breaks exactly one rule MUST be refused
with that rule's reason; an input that breaks several may be refused with any
applicable one. Duplicate member names are always refused while reading bytes,
before shape validation. Every reason has at least one single-fault vector under
`rejects/semantic/` or, for reasons about a record of several results,
`rejects/ledger/`; `rejects/multiple/` holds multiple-fault vectors with their
applicable reasons.

| Reason                            | Refused when                                                                                                                                                     |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `duplicate_key`                   | Any object repeats a member name                                                                                                                                 |
| `utc_required`                    | A timestamp is not written as a UTC `Z` instant                                                                                                                  |
| `unrepresentable_precision`       | A timestamp is finer than the consumer can represent exactly                                                                                                     |
| `invalid_time`                    | A timestamp does not parse as a strict RFC 3339 instant                                                                                                          |
| `plan_time_order`                 | The plan is created after its start                                                                                                                              |
| `terms_changed`                   | Current and reviewed terms digests differ                                                                                                                        |
| `review_after_start`              | A terms or meter review is later than the plan start                                                                                                             |
| `unreviewed_meter_absence`        | `unconfigured` does not list exactly the absent meters                                                                                                           |
| `zero_meter`                      | A configured meter has a zero limit                                                                                                                              |
| `burst_exceeds_window`            | A burst is zero or exceeds its window limit                                                                                                                      |
| `unsupported_meter_basis`         | The byte basis is not qualified by the consumer                                                                                                                  |
| `zero_concurrency`                | The transport concurrency limit is zero                                                                                                                          |
| `duplicate_dimension`             | A target set declares a dimension name twice                                                                                                                     |
| `duplicate_target`                | A target set declares a target id twice                                                                                                                          |
| `unsafe_target_url`               | A target URL is not https, uses a non-ASCII/percent-encoded/trailing-dot host, or carries userinfo, query or fragment                                            |
| `unknown_variant`                 | A target uses an undeclared dimension                                                                                                                            |
| `missing_variant`                 | A target does not assign every declared dimension                                                                                                                |
| `variant_outside_vocabulary`      | An enum variant value is not declared                                                                                                                            |
| `policy_pin_mismatch`             | The plan's policy pin does not bind the policy bytes                                                                                                             |
| `target_set_version`              | The plan names a different target-set version                                                                                                                    |
| `undeclared_target`               | A plan scope names a target outside the target set                                                                                                               |
| `compromise_required_or_spurious` | Scope or cadence changed without a compromise, or a compromise has no change                                                                                     |
| `choice_after_plan`               | The compromise was chosen after the plan was created                                                                                                             |
| `scope_limit_mismatch`            | The declared limit does not match the effective scope or cadence                                                                                                 |
| `invalid_frequency_choice`        | `lower_frequency` does not only lengthen a recurring cadence                                                                                                     |
| `invalid_target_choice`           | `fewer_targets` is not a strict target subset with unchanged time and cadence                                                                                    |
| `invalid_time_scope_choice`       | `time_scope` changes targets or cadence, or not the time scope                                                                                                   |
| `cadence_reaches_deletion`        | Effective cadence is not shorter than the deletion window                                                                                                        |
| `registration_policy_binding`     | The result's policy pin, entity or source differs from the policy                                                                                                |
| `registration_plan_binding`       | The result's plan pin does not bind the plan bytes                                                                                                               |
| `registration_time_order`         | The result is recorded before the plan was created                                                                                                               |
| `invalid_allocation_window`       | The allocation interval is empty or opens before the plan start                                                                                                  |
| `zero_allocation`                 | A registered allocation grants zero requests                                                                                                                     |
| `allocation_missing_meter`        | A configured meter has no allocation quantity                                                                                                                    |
| `allocation_unconfigured_meter`   | An allocation carries a quantity for an unconfigured meter                                                                                                       |
| `allocation_exceeds_policy`       | One allocation exceeds its meter's ceiling for the interval                                                                                                      |
| `allocations_exceed_policy`       | Allocations wholly inside a span together exceed its ceiling                                                                                                     |
| `duplicate_allocation`            | Two distinct registered results reuse an allocation id                                                                                                           |
| `request_identity_mismatch`       | A request id and idempotency key do not map one-to-one                                                                                                           |
| `replay_mismatch`                 | A key is reused for another proposal, or a replay differs from the original result                                                                               |
| `parameter_profile_pin_mismatch`  | A target's `parameter_profile` pin is missing profile bytes or does not bind the profile's exact UTF-8 bytes                                                     |
| `duplicate_parameter_name`        | A parameter profile with `duplicate_names: "forbid"` repeats a parameter name                                                                                    |
| `unsafe_parameter_value`          | A parameter or paging parameter name contains whitespace/invisible/control/format characters, or a value contains non-space whitespace/control/format characters |
| `parameter_name_collision`        | Query parameter names collide across `parameter_profile`, query-placed credential, and paging parameters (or repeat across credential/paging parameters)         |
| `unsafe_credential_placement`     | A credential placement uses a forbidden header name or unsafe query parameter name                                                                               |
| `credential_resolution_failed`    | A configured credential cannot be resolved before dispatch, is shorter than 8 UTF-8 bytes, or contains CR/LF/NUL (not started / permanent)                       |
| `unsafe_next_page_url`            | A followed `Link` next-page URL violates HTTPS, origin, ASCII-only/no-`%` host, trailing-dot, path-prefix, encoded/backslash traversal, or hygiene confinement   |
| `paging_limit_exceeded`           | Paging reached `max_pages` before the completion rule was satisfied (`truncated_max_pages`)                                                                      |

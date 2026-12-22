# Inference invocation semantic validation

JSON Schema fixes the record shapes, the reason codes allowed for each
status, and the structural invariants relating `status`, `dispatch`,
`attempts`, `profile`, and `provider`. A conforming implementation
additionally follows the rules below and the selected transport profile.

## 1. Strict JSON profile

Every JSON document an implementation or consumer parses under this contract
(an invocation document, an outcome document, the result schema, a dialect
profile manifest, a provider response envelope, and the output text) is parsed
under this profile:

- RFC 8259 syntax, exactly one value, surrounded only by JSON whitespace;
- valid UTF-8, and no unpaired surrogate escapes;
- no duplicate member names in any object, compared by code points after JSON
  unescaping;
- nesting depth of arrays and objects at most 128;
- each number token at most 1024 characters, with at most 4 significant
  exponent digits (leading zeros in the exponent do not count), evaluated
  without eager exponent zero-expansion.

A document outside the profile is rejected as a whole. Implementations do not
repair, truncate, or partially accept it. When an invocation document itself
violates the strict JSON profile, local validation rejects it before profile
selection or dispatch under `DEC-01` (`status: "invalid_request"`,
`reason: "schema"`, `dispatch: "not_sent"`, `attempts: 0`).

## 2. Invocation rules

1. **`INV-01` — Turn order and final user turn.** The final message has role
   `user`. Messages are sent in order. Consumers do not merge, reorder, drop,
   or re-role turns.
2. **`INV-02` — Native system channel.** `input.system`, when present, is sent
   through the provider's native system channel. It is never folded into a
   user turn.
3. **`INV-03` — Input byte bounds.** Each of `input.system` and every message
   `text` is at most `262144` UTF-8 bytes, and their total is at most
   `1048576` UTF-8 bytes.
4. **`INV-04` — Portable output schema subset.** `output.schema` follows
   [output-schema-subset.md](./output-schema-subset.md).
5. **`INV-05` — Schema name handling.** `output.schema_name` (`1..64` ASCII
   `[A-Za-z0-9_-]` characters) is the caller-supplied identifier for
   `output.schema`. When the selected dialect profile sets
   `schema_name_transmitted` to `true`, `output.schema_name` is transmitted
   verbatim in the dialect's schema-name slot; when `schema_name_transmitted`
   is `false`, `output.schema_name` is validated locally and omitted on the
   wire. It never changes local validation of `output.schema`.
6. **`INV-06` — Structured model placement.** `path.model` is passed only in
   the dialect's structured model field in the request payload. It is never
   interpolated into a URL path, query string, HTTP header, or command string.
7. **`INV-07` — Host-owned routing and response cap.** The invocation carries
   no endpoint, credential, retry, or fallback setting. When
   `limits.max_response_bytes` is absent, the response cap is `1048576` bytes.

`INV-01` through `INV-05` and the subset check are evaluated in process. They
perform no name resolution, connection, subprocess launch, or credential use.

## 3. Profile selection and host transport obligations

Each invocation executes under one pinned `(transport, dialect_id, revision)`
profile selected by the host **before** transport setup or hand-off,
independently of `path.path_ref` and independently of observed output.

- **Explicit profile discriminator.** `outcome.profile` records the selected
  `{transport, dialect_id, revision}` binding. It is required whenever
  `attempts` is `1` and on `transport_failure_before_send`, and may be omitted
  on pre-selection local refusals (`DEC-01` through `DEC-05`).
  `profile.revision` is the independently versioned dialect profile revision,
  distinct from upstream provider API version dates, `path.path_ref.revision`,
  and the transport profile token.
- **Structural validation versus qualification.** Validating a bare `outcome`
  against `outcome.schema.json` checks core and transport-token structural
  constraints only. Conformance qualification validates
  `(invocation, outcome, pinned dialect_profile)` together against the
  pre-selected manifest and its retained digest; an unknown transport token or
  a mismatched `outcome.profile` never qualifies.

Every transport profile enforces four host obligations at hand-off:

1. **At most one host hand-off.** An attempt (`attempts: 1`) begins at the
   selected transport profile's hand-off boundary, when request data may have
   left local preflight. The host performs at most one hand-off per invocation
   and disables host-controlled retries, redirects, authentication
   resubmission, and fallback routes. When a transport crosses into an opaque
   external service or process, `attempts` counts host hand-offs and makes no
   unverified claim about provider-internal retries. An execution wrapper that
   may retry internally, invoke tools, or carry prior session state cannot
   claim v0 conformance without positive evidence that single-attempt,
   tool-free, isolated execution is enforced.
2. **Positive-evidence `dispatch`.** `not_sent` (`attempts: 0`) is reported
   only when the host knows positively that no hand-off began.
   `response_received` (`attempts: 1`) is reported only when the selected
   transport profile's positive final-response evidence was observed (a local
   process launch or zero exit code alone is never evidence of a provider
   response). Every other post-handoff outcome reports `possibly_sent`
   (`attempts: 1`).
3. **No host-carried state.** The host keeps no cookie jar or implicit session
   carry across invocations, and response metadata never mutates endpoints,
   models, or credentials.
4. **Monotonic deadline and payload cap.** `limits.deadline_ms` is one
   monotonic budget from invocation start until the response payload is
   complete. `limits.max_response_bytes` (default `1048576`) bounds received
   response payload bytes before content parsing.

This repository defines the HTTP/1.1 transport profile in
[transports/http-1.1.md](./transports/http-1.1.md) (token `"http-1.1"`). In
`v0`, the `http` transport prefix is reserved to `"http-1.1"`; supporting
another HTTP version requires a separate transport profile specification and a
schema revision. Any additional non-HTTP transport profile requires an explicit
hand-off, response-evidence, size-accounting, and cancellation specification
plus independent qualification (the in-tree `"synthetic-local/v0"` token is an
offline design witness only and defines no production transport).

## 4. Decision table

Rules apply in order. The first matching rule decides the outcome.

`DEC-01` through `DEC-05` are local pre-handoff rules. `DEC-06` through
`DEC-12` are bound by the selected transport profile (for `"http-1.1"`, see
[transports/http-1.1.md](./transports/http-1.1.md) section 2), which defines
the exact hand-off point, final-response evidence, payload completion, and
eligibility for envelope evaluation. `DEC-13` through `DEC-18` evaluate a
response payload that has passed `DEC-11` and `DEC-12`.

| #   | Rule ID  | Condition                                                                                                                                             | `status`                        | `reason`                                           | `dispatch`                                                                  | `attempts` |
| --- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------- | -------------------------------------------------- | --------------------------------------------------------------------------- | ---------- |
| 1   | `DEC-01` | The invocation violates the strict JSON profile or `invocation.schema.json`                                                                           | `invalid_request`               | `schema`                                           | `not_sent`                                                                  | 0          |
| 2   | `DEC-02` | The input exceeds `INV-03`                                                                                                                            | `invalid_request`               | `input_too_large`                                  | `not_sent`                                                                  | 0          |
| 3   | `DEC-03` | The final message is not a user turn (`INV-01`)                                                                                                       | `invalid_request`               | `final_message_not_user`                           | `not_sent`                                                                  | 0          |
| 4   | `DEC-04` | `output.schema` is outside the subset, or the adapter cannot honor a declared requirement                                                             | `unsupported`                   | table B                                            | `not_sent`                                                                  | 0          |
| 5   | `DEC-05` | Cancelled or deadline expired before an attempt began                                                                                                 | `cancelled`                     | `caller` / `deadline`                              | `not_sent`                                                                  | 0          |
| 6   | `DEC-06` | Transport preflight or setup failed before an attempt began (bound by transport profile)                                                              | `transport_failure_before_send` | table C                                            | `not_sent`                                                                  | 0          |
| 7   | `DEC-07` | Cancelled or deadline expired after an attempt began and before the response payload was complete                                                     | `cancelled`                     | `caller` / `deadline`                              | `possibly_sent` if no final response was received, else `response_received` | 1          |
| 8   | `DEC-08` | Transport failed, closed, or terminated without a valid final response after an attempt began (bound by transport profile)                            | `completion_unknown`            | table D                                            | `possibly_sent`                                                             | 1          |
| 9   | `DEC-09` | Final response received with an unactable transport status (`http-1.1`: status `101` or outside `200` to `599`)                                       | `unexpected_response`           | `unexpected_status`                                | `response_received`                                                         | 1          |
| 10  | `DEC-10` | Final response reports a provider error (`http-1.1`: status `300` to `599`; other transports: structured provider error response)                     | `provider_failure`              | table E                                            | `response_received`                                                         | 1          |
| 11  | `DEC-11` | Final response fails payload delivery checks (bound by transport profile: encoding, size cap, payload read/framing, or media type)                    | `unexpected_response`           | table F                                            | `response_received`                                                         | 1          |
| 12  | `DEC-12` | Response payload eligible for envelope evaluation; the envelope is outside the strict JSON profile or lacks the dialect profile's required structure  | `unexpected_response`           | `malformed_envelope`                               | `response_received`                                                         | 1          |
| 13  | `DEC-13` | Valid envelope; finish class is `refusal` or `content_filter`                                                                                         | `refused`                       | `refusal` / `content_filter`                       | `response_received`                                                         | 1          |
| 14  | `DEC-14` | Valid envelope; finish class is `length_limit` or `context_limit`                                                                                     | `incomplete`                    | `max_output_tokens` / `context_window`             | `response_received`                                                         | 1          |
| 15  | `DEC-15` | Valid envelope; finish class is `tool_request`, `pause`, or `unknown`, or the content holds a tool-call item                                          | `unexpected_response`           | `tool_request` / `pause` / `unknown_finish_reason` | `response_received`                                                         | 1          |
| 16  | `DEC-16` | Valid envelope; normal finish; the content holds an item that is neither output text nor dialect-ignored, or more than one output text item           | `unexpected_response`           | `unexpected_content`                               | `response_received`                                                         | 1          |
| 17  | `DEC-17` | Valid envelope; normal finish; the output text fails the content rules                                                                                | `invalid_output`                | table H                                            | `response_received`                                                         | 1          |
| 18  | `DEC-18` | Valid envelope; normal finish; the output text is one JSON value that satisfies `output.schema`                                                       | `completed`                     | `completed`                                        | `response_received`                                                         | 1          |

Notes:

- Once the response payload is complete under the selected transport profile,
  the outcome is decided by `DEC-09` through `DEC-18`. Cancellation or
  deadline expiry during envelope parsing or local validation does not change
  it. Under non-HTTP transports, if verified final-response evidence and a
  complete response payload have been received, a subsequent non-zero local
  process exit observation does not erase the response; the transport profile
  specifies finality and keeps process exit, signal, and diagnostic streams in
  host observation records outside `outcome.provider`. Conversely, neither
  process exit nor a partial stdout stream establishes a response.
- Once a payload byte beyond `limits.max_response_bytes` (default `1048576`)
  or a valid transport length declaration above the cap has been observed, the
  outcome is decided by `DEC-10` or `DEC-11` (`response_too_large`), even if
  cancellation, deadline expiry, or a read error follows (see
  [transports/http-1.1.md](./transports/http-1.1.md) section 2 for the HTTP/1.1
  framing rule).
- In `DEC-15`, a tool-call item anywhere in the content takes precedence over
  `normal`, `pause`, and `unknown` finish classes (deciding `tool_request`),
  while `DEC-13` (`refusal`, `content_filter`) and `DEC-14` (`length_limit`,
  `context_limit`) take precedence ahead of `DEC-15`. Otherwise `pause`
  decides `pause` and `unknown` decides `unknown_finish_reason`. Tool-call
  items are never executed and never answered.
- No rule extracts JSON from surrounding prose or code fences.
- `result` is exposed only under `DEC-18`.

## 5. Dialect profiles and finish classes

Dialect profiles, their machine-validated `dialect_profile` manifests
(`dialect-profile.schema.json`), conformance vectors, and pinned wire fixtures
are published with each dialect profile outside this repository.

- **Governing authority.** A dialect profile's normative specification and
  reviewed conformance vectors govern request construction and wire behavior.
  Its `dialect_profile` manifest is a machine-validated index of its transport
  token, contract artifact digests (`semantic-validation.md`,
  `invocation.schema.json`, `outcome.schema.json`,
  `dialect-profile.schema.json`, and the pinned transport profile),
  `schema_name_transmitted` flag, optional `envelope_projection` binding,
  optional `http_overload_statuses` overrides, finish-class mappings,
  content-item classifications, and provider-fact sources so implementations
  and qualification harnesses verify the same mapping rules without silent
  divergence. A dialect package whose `dialect_profile` manifest and normative
  specification or conformance vectors disagree on any indexed binding or
  mapping is invalid and fails qualification; neither source overrides the
  other by precedence.
- **Logical envelope projection.** By default (`envelope_projection` omitted or
  `kind: "identity"`), `finish_mappings`, `content_mappings`, and
  `response_envelope` fact pointers evaluate the parsed strict-JSON response
  object directly. Dialects whose native responses use scalar answer fields
  (such as `{"finish": "ok", "answer": "{}"}`) or nested heterogeneous output
  structures declare `envelope_projection` with `kind: "dialect_defined"`, a
  versioned `projection_id`, and `spec_digest` plus `vectors_digest` pinning
  raw-to-projected conformance vectors. A projection fails as
  `malformed_envelope` (`DEC-12`) when the raw response lacks the dialect's
  required structure, and must preserve refusal signals, tool calls, output
  item cardinality (never collapsing multiple outputs), and unmapped items so
  `DEC-13` through `DEC-18` decide identical outcomes.
- **Finish-class vocabulary.** Each dialect profile maps its native completion
  signals to one portable finish class: `normal`, `refusal`, `content_filter`,
  `length_limit`, `context_limit`, `tool_request`, `pause`, or `unknown`. A
  refusal signal carried in content (for example a refusal content item or
  non-empty refusal field beside a normal finish token) yields `refusal` and
  overrides the native finish token. Any unmapped native finish token maps
  deterministically to `unknown`.
- **In-tree synthetic witnesses and promotion gate.** The synthetic profiles in
  `examples/synthetic-http.dialect.json` and
  `examples/synthetic-local.dialect.json` are vendor-free offline witnesses for
  schema and profile-binding controls. Public wire-level behavioral vectors for
  a synthetic `http-1.1` dialect in this repository are required before
  `contract: inference-invocation/v0` leaves `proposed` status.

## 6. Content rules (`DEC-17`)

Each dialect profile defines the required envelope structure (`DEC-12`), which
content items carry output text (`max_output_text_items: 1`), which are
tool-call or refusal items, and which are ignored (for example reasoning
items). After that extraction under a `normal` finish:

| Predicate on the output text, in order                                                                                               | Reason             |
| ------------------------------------------------------------------------------------------------------------------------------------ | ------------------ |
| No output text item, or the text is empty or only JSON whitespace                                                                    | `empty`            |
| The text is not exactly one strict JSON value, but is a sequence of two or more strict JSON values separated only by JSON whitespace | `multiple_values`  |
| The text is not exactly one strict JSON value                                                                                        | `not_json`         |
| The value violates `output.schema`                                                                                                   | `schema_violation` |

## 7. Reason codes

Reasons marked `(http-1.1)` are bound to `profile.transport == "http-1.1"` and
are schema-rejected on non-HTTP profiles; `no_response` is bound to non-HTTP
profiles for an unanswered hand-off (`http-1.1` reports clean EOF before a
final head as `connection_closed`).

| Table | Status                          | Portable core codes                                                                                                                    | Transport-bound codes                                                           |
| ----- | ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| —     | `completed`                     | `completed`                                                                                                                            | —                                                                               |
| A     | `invalid_request`               | `schema`, `input_too_large`, `final_message_not_user`                                                                                  | —                                                                               |
| B     | `unsupported`                   | `schema_keyword`, `schema_shape`, `guarantee`                                                                                          | —                                                                               |
| —     | `cancelled`                     | `caller`, `deadline`                                                                                                                   | —                                                                               |
| C     | `transport_failure_before_send` | `other`                                                                                                                                | `name_resolution` `(http-1.1)`, `connect` `(http-1.1)`, `tls` `(http-1.1)`      |
| D     | `completion_unknown`            | `read_error`                                                                                                                           | `connection_closed` `(http-1.1)`, `head_too_large` `(http-1.1)`, `no_response` `(non-http-1.1)` |
| E     | `provider_failure`              | `rate_limited`, `authentication`, `request_rejected`, `overloaded`, `server_error` (HTTP status bindings in `transports/http-1.1.md`)  | `redirect` `(http-1.1)`                                                         |
| —     | `refused`                       | `refusal`, `content_filter`                                                                                                            | —                                                                               |
| F     | `unexpected_response`           | `response_too_large`, `body_read_error`, `malformed_envelope`, `tool_request`, `pause`, `unknown_finish_reason`, `unexpected_content`  | `unexpected_encoding` `(http-1.1)`, `unexpected_media_type` `(http-1.1)`, `unexpected_status` `(http-1.1)` |
| G     | `incomplete`                    | `max_output_tokens`, `context_window`                                                                                                  | —                                                                               |
| H     | `invalid_output`                | `empty`, `not_json`, `multiple_values`, `schema_violation`                                                                             | —                                                                               |

`unsupported_requirement` is `<category>:<detail>`. The category is the
reason. The detail is the keyword name for `schema_keyword` (or
`unrecognized` when the name is not 1 to 64 characters of
`A-Z a-z 0-9 _ $ -`), the rule name for `schema_shape`, or the guarantee for
`guarantee`.

## 8. Provider facts

`provider` is forbidden unless `dispatch` is `response_received`, and when
present carries at least one property (`minProperties: 1`).

- Under `http-1.1`, `provider` and `provider.http_status` are required on every
  `response_received` outcome (see [transports/http-1.1.md](./transports/http-1.1.md)
  section 3).
- Under non-HTTP transport profiles, `provider.http_status` is forbidden, and
  `provider` is omitted when no declared provider facts were observed. Local
  process evidence (process identifier, exit code, signal, and stderr) belongs
  to host observation records (such as `process-run/v0`) and is never placed in
  `outcome.provider`.

Each fact other than `http_status` comes from one named source in the dialect
profile's `provider_fact_sources` and is present only when that source supplied
a value that:

- for strings, matches the field's pattern and length bound in
  `outcome.schema.json` and does not contain the non-empty credential used for
  the attempt; and
- for numbers, is an integer within the field's range, evaluated without
  fixed-width integer wraparound.

A value that fails these checks is omitted. Copied `provider.*` facts never
override the `status`, `reason`, or `dispatch` decided by `DEC-01` through
`DEC-18`. Facts are never taken from error messages, `Location`, `Set-Cookie`,
credential headers, or any URL-valued source.

Envelope-sourced facts (`response_envelope`) are read only when the response
passes `DEC-11` and `DEC-12`. Error-envelope facts (`error_envelope`) are read
only when a provider-failure payload is complete within the response cap and
parses as a JSON object under the strict JSON profile (plus identity encoding
on `http-1.1`).

## 9. Diagnostics, correlation, and sensitivity

- `violation.pointer` is an RFC 6901 pointer built only from property names
  declared in `output.schema` and array indices. Both a missing required
  member (keyword `required`) and an undeclared member (keyword
  `additionalProperties`) are reported at the containing object's pointer. The
  pointer never contains output text or control characters, and the subset's
  path budget keeps it within 4096 characters.
- Caller-side request correlation identifiers and execution telemetry remain
  host-owned alongside the `(invocation, outcome)` pair rather than inside the
  wire-facing `invocation` or `outcome` records.
- `result` is the model's output and is sensitive: it can repeat prompt
  content. Implementations and qualification harnesses do not log `result`,
  input text, schema annotations, response payloads, credentials, or endpoint
  URLs. An outcome without `result` is safe to log.
- Hosts that retain native exchanges for replay keep them in a separate,
  access-controlled record.

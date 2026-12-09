# Inference invocation semantic validation

JSON Schema fixes the record shapes and the allowed combinations of `status`,
`dispatch`, and `attempts`. A conforming implementation additionally follows
the rules below.

## Invocation rules

1. The final message has role `user`. Messages are sent in order. Consumers do
   not merge, reorder, drop, or re-role turns.
2. `input.system`, when present, is sent through the provider's native system
   channel. It is never folded into a user turn.
3. `output.schema` uses only the keywords in
   [output-schema-subset.md](./output-schema-subset.md).
4. `path.model` is sent unchanged.
5. The invocation carries no endpoint, credential, retry, or fallback setting.
   One invocation makes at most one provider-visible attempt. A host that wants
   another attempt makes another invocation.

## Decision table

Rules apply in order. The first matching rule decides the outcome. Later
evidence never overrides an earlier rule. In particular, finish status is
evaluated before content: a token-limit stop carrying valid JSON is
`incomplete`.

| # | Condition | `status` | `reason` | `dispatch` | `attempts` |
| --- | --- | --- | --- | --- | --- |
| 1 | Invocation fails the schema or an invocation rule | `invalid_request` | table A | `not_sent` | 0 |
| 2 | Adapter cannot honor a declared requirement | `unsupported` | table B | `not_sent` | 0 |
| 3 | Cancelled or deadline expired before any request byte is written | `cancelled` | `caller` / `deadline` | `not_sent` | 0 |
| 4 | Connection, name resolution, or TLS fails before any request byte is written | `transport_failure_before_send` | table C | `not_sent` | 0 |
| 5 | Cancelled or deadline expired after request bytes may have been written and before the response body is completely read | `cancelled` | `caller` / `deadline` | `possibly_sent` before a status line is read, else `response_received` | 1 |
| 6 | Connection lost or read fails after request bytes may have been written and before a response status line is read | `completion_unknown` | table D | `possibly_sent` | 1 |
| 7 | Status line read; status is not 2xx | `provider_failure` | table E | `response_received` | 1 |
| 8 | 2xx; body exceeds `max_response_bytes`, body read fails, or the native envelope is malformed or unrecognized | `unexpected_response` | table F | `response_received` | 1 |
| 9 | 2xx; native finish status is a refusal | `refused` | `refusal` | `response_received` | 1 |
| 10 | 2xx; native finish status is a length or context limit | `incomplete` | table G | `response_received` | 1 |
| 11 | 2xx; native finish status requests a tool, pauses, or is unrecognized | `unexpected_response` | table F | `response_received` | 1 |
| 12 | 2xx; normal finish; output text is not exactly one JSON value, or the value violates `output.schema` | `invalid_output` | table H | `response_received` | 1 |
| 13 | 2xx; normal finish; output is one JSON value that satisfies `output.schema` | `completed` | `completed` | `response_received` | 1 |

Notes:

- Rule 5 versus rule 6: a caller-visible cancellation or deadline is reported as
  `cancelled` even after possible dispatch. Remote completion and spend are
  then unknown. A transport loss with no cancellation is `completion_unknown`.
- A body read that fails after a non-2xx status line is still
  `provider_failure` (rule 7). Native error fields that could not be read stay
  absent.
- A redirect status (3xx) is never followed. Rule 7 applies, with reason
  `redirect`.
- A received 429 is `provider_failure`/`rate_limited` with `retry_after_ms`
  when the response supplies it. The library does not retry or switch
  providers.
- No rule extracts JSON from surrounding prose or code fences. Whitespace
  around the JSON value is permitted. Any other surrounding text is
  `invalid_output`/`not_json`.
- `result` is exposed only under rule 13.

## Reason codes

| Table | Status | Codes |
| --- | --- | --- |
| A | `invalid_request` | `schema`, `final_message_not_user`, `limit_out_of_range` |
| B | `unsupported` | `schema_keyword`, `schema_shape`, `guarantee`, `operation` |
| C | `transport_failure_before_send` | `name_resolution`, `connect`, `tls`, `other` |
| D | `completion_unknown` | `connection_closed`, `read_error` |
| E | `provider_failure` | `rate_limited` (429), `authentication` (401, 403), `request_rejected` (other 4xx), `overloaded` (provider overload status, e.g. 503, 529), `server_error` (other 5xx), `redirect` (3xx), `other` |
| F | `unexpected_response` | `response_too_large`, `body_read_error`, `malformed_envelope`, `tool_request`, `pause`, `unknown_finish_reason`, `unexpected_content` |
| G | `incomplete` | `max_output_tokens`, `context_window`, `other_limit` |
| H | `invalid_output` | `empty`, `not_json`, `multiple_values`, `schema_violation` |

`unsupported_requirement` names the declined item as `<category>:<detail>`, for
example `schema_keyword:pattern` or `guarantee:provider_constrained`.

## Provider facts

- `provider` is present exactly when a status line was read.
- Each field other than `http_status` is present only when the response
  supplied it. Producers do not serialize absent facts as `null`, `0`, or a
  placeholder. A usage total of zero is a reported zero.
- `reported_model` is the provider's string. It is not evidence of where
  inference ran or of model equivalence. Execution-host evidence belongs to an
  observation record, never to this outcome.
- `native_finish_reason` and `native_error_type` preserve the provider's own
  values. Reason codes are the portable classification.

## What an outcome never contains

Credentials, endpoint URLs, account or tenant identifiers, request bodies,
prompt text, and raw response bodies. Hosts decide what to retain for replay.

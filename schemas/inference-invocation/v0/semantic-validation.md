# Inference invocation semantic validation

JSON Schema fixes the record shapes, the reason codes allowed for each
status, and the allowed combinations of `status`, `dispatch`, `attempts`, and
HTTP status. A conforming implementation additionally follows the rules below.

## 1. Strict JSON profile

Every JSON document an implementation parses (an invocation document, the
result schema, a provider response envelope, and the output text) is parsed
under this profile:

- RFC 8259 syntax, exactly one value, surrounded only by JSON whitespace;
- valid UTF-8, and no unpaired surrogate escapes;
- no duplicate member names in any object;
- nesting depth of arrays and objects at most 128;
- each number token at most 1024 characters, with at most 4 significant
  exponent digits (leading zeros in the exponent do not count).

A document outside the profile is rejected as a whole. Implementations do not
repair, truncate, or partially accept it.

## 2. Invocation rules

1. The final message has role `user`. Messages are sent in order. Consumers do
   not merge, reorder, drop, or re-role turns.
2. `input.system`, when present, is sent through the provider's native system
   channel. It is never folded into a user turn.
3. Input size: each of `input.system` and every message `text` is at most
   262144 UTF-8 bytes, and their total is at most 1048576 UTF-8 bytes.
4. `output.schema` follows [output-schema-subset.md](./output-schema-subset.md).
5. `path.model` is sent only as a JSON string in the request body. It is never
   placed in a URL or a header.
6. The invocation carries no endpoint, credential, retry, or fallback setting.

Rules 1 to 4 and the subset check are evaluated in process. They perform no
name resolution, connection, or credential use.

## 3. Transport rules

These rules bind the whole HTTP stack an implementation uses, including any
client library defaults. v0 transports use HTTP/1.1 only. Supporting another
HTTP version needs a later revision that defines its head metric and how
connection recovery is controlled.

1. **One attempt.** An attempt begins when the request is handed to a
   connection, newly established or reused. From that moment request bytes
   may have been written, so any later failure is reported with dispatch
   `possibly_sent` or `response_received`. Only the outgoing-value check
   (transport rule 9), name resolution, connection
   establishment, and TLS establishment fail before an attempt.
   Establishment may try the addresses of one name resolution. An
   invocation makes at most one attempt: the request is never handed to a
   second connection, including by a client's recovery of an unstarted
   request on a stale pooled connection.
2. **Nothing replays.** Redirect following, authentication-challenge
   resubmission, client retries, and TLS early data are disabled. `Location`
   is never parsed or resolved.
3. **No carried state.** No cookie jar is kept. Response headers never change
   the endpoint, model, credentials, or headers of any request.
4. **Identity encoding.** The request does not ask for a compressed response.
   `Content-Encoding` is a comma-separated list; spaces and tabs around
   elements are removed and empty elements are ignored. A response body is
   accepted as identity-encoded only when the field is absent or every
   remaining element is `identity` (case-insensitive). Otherwise it is not
   decoded.
5. **Valid, bounded head.** A head is received only when it is
   syntactically valid. Every line, including the status line and the empty
   line that ends the head, ends in CR LF; a bare CR or bare LF anywhere in
   the head is invalid. The status line is `HTTP/1.0` or `HTTP/1.1`, one
   space, three digits from `100` to `999`, and then either the end of the
   line or one space and a reason phrase of HTAB, 0x20 to 0x7E, or 0x80 to
   0xFF bytes. It is at most 1024 bytes, excluding CR LF. Each field line is
   a name that is a token, a colon, and a value; folded lines are invalid.
   The value, after removing surrounding spaces and tabs, holds only HTAB,
   0x20 to 0x7E, or 0x80 to 0xFF bytes. The head is measured as a
   header-list size: for every field line received, including repeated,
   framing, and connection fields, the bytes of its name plus every byte
   after the colon (surrounding spaces and tabs included) plus 32. It is
   counted on the received line, before any library merges, removes, trims,
   or rewrites fields, and is at most 65536. An invalid head is decision rule
   8 with reason `read_error`; an oversize head is rule 8 with
   `head_too_large`.

   Lines are examined one at a time, in order, and the first line that fails
   decides. A line is the bytes up to the first LF. Its counted length is
   the number of bytes received for it, not counting a final LF and not
   counting one CR that is the last byte received or that comes immediately
   before the LF. Each line has a limit: for a field line or the empty line,
   65536 minus the header-list size of the earlier field lines, minus 31,
   or 0 when that is negative;
   for the status line, 1024. For each line, in this order: (a) once its
   counted length exceeds its limit, as bytes arrive and before end of
   input or a read error is considered, a field line or empty line makes the
   head oversize and a status line makes it invalid; (b) a line not ending
   in CR LF, or holding any other CR, is invalid; (c) the line's grammar is
   checked. Chunk-size and trailer lines follow the same order with a limit
   of 4096, and any failure is a body read failure.
6. **Bounded body.** Body bytes are the content bytes of the response, after
   removing chunked framing, counted as they are received and before any
   content parsing. The body is accepted only when end-of-body arrives within
   `max_response_bytes`. Observing one byte more than the cap, or a declared
   `Content-Length` or chunk size larger than the bytes the cap still allows,
   ends the read as over the cap. Bytes already read are discarded.

   Body framing is accepted only as:

   - `Transfer-Encoding` exactly `chunked` (one field, case-insensitive, no
     `Content-Length`);
   - one or more `Content-Length` values, each a string of decimal digits of
     any length, all with the same numeric value; or
   - read-until-close, when neither field is present.

   A chunked body is a sequence of chunks, each a chunk-size line (one or more
   hexadecimal digits, of any length, optionally followed by `;` and
   extension bytes of HTAB, 0x20 to 0x7E, or 0x80 to 0xFF), the chunk data,
   and CR LF; then a zero-size chunk line, a trailer section of field lines
   valid as in rule 5 whose header-list size is at most 65536, and an empty
   line. Every chunk-size and trailer line ends in CR LF and is at most 4096
   bytes, excluding CR LF. Trailer fields are discarded. The body is complete
   only when that final empty line has been read.

   Any other framing, any violation of the chunked grammar, and a body that
   ends before its framing says it should, is a body read failure. A 204 or
   304 response has an empty body whatever its framing fields say, and
   nothing after its head is read.
7. **Informational responses.** 1xx responses other than 101 are skipped,
   at most 8 of them; a ninth is decision rule 8 with reason `read_error`.
   Each is bounded like a final head. A 101 response is never acted on and
   its body is never read.
8. **Repeated fields.** A header field that appears more than once is
   evaluated as its values joined, in order, by `, ` (comma, space).
9. **Valid request.** Every outgoing header value, including the
   credential, holds only HTAB, 0x20 to 0x7E, or 0x80 to 0xFF bytes. An
   invalid value is found before any connection is made and is decision
   rule 6 with reason `other`. Cancellation or deadline expiry observed after
   establishment and before hand-off is decision rule 5.
10. **Media type.** `Content-Type` must appear exactly once; a field that
    is absent or appears more than once is a media type other than
    `application/json`, whatever the joined value would be. The value, with
    surrounding spaces and tabs removed, is `application/json` only when it
    is the type and subtype `application/json` (case-insensitive), followed
    by zero or more parameter sections, each of optional spaces and tabs,
    `;`, optional spaces and tabs, and then optionally one parameter. A
    parameter is a token name, `=`, and a value that is a token or a quoted
    string, with no spaces or tabs around `=`. A quoted string is `"`, then
    bytes that are HTAB, space, 0x21, 0x23 to 0x5B, 0x5D to 0x7E, or 0x80 to
    0xFF, or a backslash followed by HTAB, space, 0x21 to 0x7E, or 0x80 to
    0xFF, then `"`. Parameter names, compared case-insensitively, do not
    repeat. Any other value is a media type other than `application/json`.

## 4. Decision table

Rules apply in order. The first matching rule decides the outcome.

"Final head received" means a final response head was read completely, was
valid, and was within the head bound (transport rule 5). "Body complete" means end-of-body arrived within the cap.

| #   | Condition                                                                                                                                                   | `status`                        | `reason`                                           | `dispatch`                                                              | `attempts` |
| --- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------- | -------------------------------------------------- | ----------------------------------------------------------------------- | ---------- |
| 1   | The invocation violates the record schema                                                                                                                   | `invalid_request`               | `schema`                                           | `not_sent`                                                              | 0          |
| 2   | The input exceeds invocation rule 3                                                                                                                         | `invalid_request`               | `input_too_large`                                  | `not_sent`                                                              | 0          |
| 3   | The final message is not a user turn                                                                                                                        | `invalid_request`               | `final_message_not_user`                           | `not_sent`                                                              | 0          |
| 4   | `output.schema` is outside the subset, or the adapter cannot honor a declared requirement                                                                   | `unsupported`                   | table B                                            | `not_sent`                                                              | 0          |
| 5   | Cancelled or deadline expired before an attempt began                                                                                                       | `cancelled`                     | `caller` / `deadline`                              | `not_sent`                                                              | 0          |
| 6   | An outgoing header value is invalid, or name resolution, connection, or TLS failed, before an attempt began                                                                                          | `transport_failure_before_send` | table C                                            | `not_sent`                                                              | 0          |
| 7   | Cancelled or deadline expired after an attempt began and before the body was complete                                                                       | `cancelled`                     | `caller` / `deadline`                              | `possibly_sent` if no final head was received, else `response_received` | 1          |
| 8   | The connection failed, or a head was invalid, oversize, or one informational response too many, after an attempt began and before a final head was received | `completion_unknown`            | table D                                            | `possibly_sent`                                                         | 1          |
| 9   | Final head received; status 101 or outside 200 to 599                                                                                                       | `unexpected_response`           | `unexpected_status`                                | `response_received`                                                     | 1          |
| 10  | Final head received; status 300 to 599                                                                                                                      | `provider_failure`              | table E                                            | `response_received`                                                     | 1          |
| 11  | 2xx; body over the cap, body read failed, non-identity `Content-Encoding`, or media type other than `application/json`                                      | `unexpected_response`           | table F                                            | `response_received`                                                     | 1          |
| 12  | 2xx; the envelope is outside the strict profile or lacks the dialect's required structure                                                                   | `unexpected_response`           | `malformed_envelope`                               | `response_received`                                                     | 1          |
| 13  | 2xx; finish class is `refusal` or `content_filter`                                                                                                          | `refused`                       | `refusal` / `content_filter`                       | `response_received`                                                     | 1          |
| 14  | 2xx; finish class is `length_limit` or `context_limit`                                                                                                      | `incomplete`                    | `max_output_tokens` / `context_window`             | `response_received`                                                     | 1          |
| 15  | 2xx; finish class is `tool_request`, `pause`, or `unknown`, or the content holds a tool-call item                                                           | `unexpected_response`           | `tool_request` / `pause` / `unknown_finish_reason` | `response_received`                                                     | 1          |
| 16  | 2xx; normal finish; the content holds an item that is neither output text nor dialect-ignored, or more than one output text item                            | `unexpected_response`           | `unexpected_content`                               | `response_received`                                                     | 1          |
| 17  | 2xx; normal finish; the output text fails the content rules                                                                                                 | `invalid_output`                | table H                                            | `response_received`                                                     | 1          |
| 18  | 2xx; normal finish; the output text is one JSON value that satisfies `output.schema`                                                                        | `completed`                     | `completed`                                        | `response_received`                                                     | 1          |

Notes:

- Once the body is complete, the outcome is decided by rules 9 to 18.
  Cancellation or deadline expiry during envelope parsing or local validation
  does not change it.
- Once a body byte beyond the cap has been observed, or a complete, valid
  declaration has stated more body bytes than the cap allows, the outcome is
  decided by rule 10 or 11, even if cancellation, the deadline, or a read
  error follows or is observed at the same time. A declaration is a
  `Content-Length` in a final head whose framing is valid, or a complete,
  valid chunk-size line. Invalid framing is not a declaration: when cancellation or the
  deadline is observed with it, rule 7 decides.
- In rule 15, a tool-call item anywhere in the content decides
  `tool_request`, even with a normal finish. Tool-call items are never
  executed and never answered.
- No rule extracts JSON from surrounding prose or code fences.
- `result` is exposed only under rule 18.

## 5. Finish classes

Each dialect profile (see [dialects/](./dialects/)) maps its native
completion signals to one portable finish class: `normal`, `refusal`, `content_filter`, `length_limit`,
`context_limit`, `tool_request`, `pause`, or `unknown`. A refusal signal
carried in content (for example a refusal field beside a normal finish
reason) yields `refusal` and takes precedence over the native finish reason.
An unrecognized native value is `unknown`. Dialect mappings are part of each
dialect profile and are pinned with its conformance vectors.

## 6. Content rules (rule 17)

Each dialect profile defines the required envelope structure (rule 12),
which content items carry output text, which are tool-call items, and which
are ignored (for example reasoning items). After that extraction:

| Predicate on the output text, in order                                                                                               | Reason             |
| ------------------------------------------------------------------------------------------------------------------------------------ | ------------------ |
| No output text item, or the text is empty or only JSON whitespace                                                                    | `empty`            |
| The text is not exactly one strict JSON value, but is a sequence of two or more strict JSON values separated only by JSON whitespace | `multiple_values`  |
| The text is not exactly one strict JSON value                                                                                        | `not_json`         |
| The value violates `output.schema`                                                                                                   | `schema_violation` |

## 7. Reason codes

| Table | Status                          | Codes                                                                                                                                                                                                      |
| ----- | ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A     | `invalid_request`               | `schema`, `input_too_large`, `final_message_not_user`                                                                                                                                                      |
| B     | `unsupported`                   | `schema_keyword`, `schema_shape`, `guarantee`                                                                                                                                                              |
| C     | `transport_failure_before_send` | `name_resolution`, `connect`, `tls`, `other`                                                                                                                                                               |
| D     | `completion_unknown`            | `connection_closed`, `read_error`, `head_too_large`                                                                                                                                                        |
| E     | `provider_failure`              | `redirect` (300 to 399), `rate_limited` (429), `authentication` (401, 403), `request_rejected` (other 400 to 499), `overloaded` (503, 529), `server_error` (other 500 to 599)                              |
| F     | `unexpected_response`           | `response_too_large`, `body_read_error`, `unexpected_encoding`, `unexpected_media_type`, `malformed_envelope`, `tool_request`, `pause`, `unknown_finish_reason`, `unexpected_content`, `unexpected_status` |
| G     | `incomplete`                    | `max_output_tokens`, `context_window`                                                                                                                                                                      |
| H     | `invalid_output`                | `empty`, `not_json`, `multiple_values`, `schema_violation`                                                                                                                                                 |

Rule 11 checks, in order: non-identity encoding (`unexpected_encoding`), body
over the cap (`response_too_large`), body read failure (`body_read_error`),
then media type (`unexpected_media_type`).

`unsupported_requirement` is `<category>:<detail>`. The category is the
reason. The detail is the keyword name for `schema_keyword` (or
`unrecognized` when the name is not 1 to 64 characters of
`A-Z a-z 0-9 _ $ -`), the rule name for `schema_shape`, or the guarantee for
`guarantee`.

## 8. Provider facts

`provider` is present exactly when `dispatch` is `response_received`.
`http_status` is the final status. Each other fact comes from one named
source in the dialect profile and is present only when that source supplied a
value that:

- matches the field's pattern and length bound in `outcome.schema.json`;
- does not contain the credential used for the attempt; and
- for numbers, is an integer within the field's range.

A value that fails these checks is omitted. A provider fact never changes the
status or reason. Facts are never taken from error messages, `Location`,
`Set-Cookie`, or any URL-valued source.

For a non-2xx response, facts from the body are read only when the body is
complete, uses identity encoding, and parses under the strict profile.

## 9. Diagnostics and sensitivity

- `violation.pointer` is an RFC 6901 pointer built only from property names
  declared in `output.schema` and array indices. An undeclared member is
  reported at its parent object with keyword `additionalProperties`. The
  pointer never contains output text or control characters, and the subset's
  path budget keeps it within 4096 characters.
- `result` is the model's output and is sensitive: it can repeat prompt
  content. Implementations and qualification harnesses do not log `result`,
  input text, schema annotations, response bodies, credentials, or endpoint
  URLs. An outcome without `result` is safe to log.
- Hosts that retain native exchanges for replay keep them in a separate,
  access-controlled record.

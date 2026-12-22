# Transport profile: `http-1.1`

This profile binds `contract: inference-invocation/v0` onto HTTP/1.1 (RFC 9110
and RFC 9112). Every outcome decided under this binding records
`outcome.profile.transport` as `"http-1.1"` whenever `attempts` is `1` or
`status` is `transport_failure_before_send`.

Supporting another HTTP version requires a separate transport profile
specification and a revision to `outcome.schema.json` and
`dialect-profile.schema.json` (`v0` reserves the `http` transport prefix to
`"http-1.1"` and forbids `provider.http_status` and HTTP-only reasons under
every other transport token).

## 1. Wire and connection rules

These rules bind the whole HTTP stack an implementation uses, including any
client library defaults. Unless a deployment explicitly configures a loopback
or private test fixture endpoint, hosts select TLS (`https`) endpoints with
verified certificate chains and hostname matching so credentials and prompts
never traverse cleartext or unauthenticated networks; certificate or hostname
verification failure is a TLS failure before an attempt (`DEC-06`, reason
`tls`).

1. **`TR-HTTP-01` — One attempt.** An attempt begins when the request is handed
   to a connection, newly established or reused. From that moment request
   bytes may have been written, so any later failure is reported with
   `dispatch` `possibly_sent` or `response_received`. Only the outgoing-value
   check (`TR-HTTP-09`), name resolution, connection establishment, and TLS
   establishment fail before an attempt. Establishment may try the addresses
   of one name resolution. An invocation makes at most one attempt: the
   request is never handed to a second connection, including by a client's
   recovery of an unstarted request on a stale pooled connection. A connection
   is closed and never reused for another invocation unless the response was
   `HTTP/1.1` (not `101`), carried no `close` token in `Connection` (evaluated
   after `TR-HTTP-08` joining as a comma-separated list with surrounding
   spaces and tabs removed, empty elements ignored, and tokens compared
   case-insensitively), and either was `204` or `304` with neither
   `Transfer-Encoding` nor a non-zero `Content-Length`, or had a `chunked` or
   `Content-Length` body that was read completely to end-of-framing within the
   cap.
2. **`TR-HTTP-02` — Nothing replays.** Redirect following,
   authentication-challenge resubmission, client retries, and TLS early data
   are disabled. `Location` is never parsed or resolved.
3. **`TR-HTTP-03` — No carried state.** No cookie jar is kept. Response
   headers never change the endpoint, model, credentials, or headers of any
   request.
4. **`TR-HTTP-04` — Identity encoding.** The request does not ask for a
   compressed response. `Content-Encoding` is a comma-separated list; spaces
   and tabs around elements are removed and empty elements are ignored. A
   response body is accepted as identity-encoded only when the field is absent
   or every remaining element is `identity` (case-insensitive). Otherwise it
   is not decoded.
5. **`TR-HTTP-05` — Valid, bounded head.** A head is received only when it is
   syntactically valid. Every line, including the status line and the empty
   line that ends the head, ends in CR LF; a bare CR or bare LF anywhere in
   the head is invalid. The status line is `HTTP/1.0` or `HTTP/1.1`, one
   space, three digits from `100` to `999`, and then either the end of the
   line or one space and a reason phrase of HTAB, `0x20` to `0x7E`, or `0x80`
   to `0xFF` bytes. It is at most 1024 bytes, excluding CR LF. Each field line
   is a name that is a token (one or more ASCII letters, digits, or
   `! # $ % & ' * + - . ^ _ ` | ~` bytes, RFC 9110 `tchar`), a colon, and a
   value; folded lines are invalid. Header field names are matched
   case-insensitively. The value, after removing surrounding spaces and tabs,
   holds only HTAB, `0x20` to `0x7E`, or `0x80` to `0xFF` bytes. The head is
   measured as a header-list size: for every field line received, including
   repeated, framing, and connection fields, the bytes of its name plus every
   byte after the colon (surrounding spaces and tabs included) plus 32. It is
   counted on the received line, before any library merges, removes, trims, or
   rewrites fields, and is at most 65536. An invalid head is `DEC-08` with
   reason `read_error`; an oversize head is `DEC-08` with `head_too_large`.

   Lines are examined one at a time, in order, and the first line that fails
   decides. A line is the bytes up to the first LF. Its counted length is the
   number of bytes received for it, not counting a final LF and not counting
   one CR that is the last byte received or that comes immediately before the
   LF. Each line has a limit: for a field line or the empty line, 65536 minus
   the header-list size of the earlier field lines, minus 31, or 0 when that
   is negative; for the status line, 1024. For each line, in this order: (a)
   once its counted length exceeds its limit, as bytes arrive and before end
   of input or a read error is considered, a field line or empty line makes
   the head oversize and a status line makes it invalid; (b) a line not ending
   in CR LF, or holding any other CR, is invalid; (c) the line's grammar is
   checked. Chunk-size and trailer lines follow the same order with a limit of
   4096, and any failure is a body read failure.
6. **`TR-HTTP-06` — Bounded body.** The response cap is
   `limits.max_response_bytes`, or `1048576` bytes when that field is absent.
   A final response with status `101` or outside `200` to `599` is never acted
   on: its framing fields are ignored and nothing after its head is read
   (`DEC-09`). A `204` or `304` response has an empty body whatever its
   framing fields say: `Transfer-Encoding` and `Content-Length` (including
   values above the cap) are ignored and nothing after its head is read.

   For any other `200` to `599` response, body bytes are the content bytes of
   the response, after removing chunked framing, counted as they are received
   and before any content parsing. The body is accepted only when end-of-body
   arrives within the response cap. Observing one byte more than the cap, or a
   declared `Content-Length` or chunk size larger than the bytes the cap still
   allows (compared by exact numeric value without fixed-width integer
   wraparound), ends the read as over the cap. Bytes already read are
   discarded.

   Body framing is accepted only as:

   - `Transfer-Encoding` on `HTTP/1.1` only, as a single field line (before
     `TR-HTTP-08` joining) whose trimmed value is `chunked`
     (case-insensitive), with no `Content-Length` field present;
   - one or more `Content-Length` field lines, evaluated across
     comma-separated elements after `TR-HTTP-08` joining (surrounding spaces
     and tabs removed from each element, empty elements rejected), where every
     element is one or more ASCII decimal digits of any length and all
     elements have the same numeric value; or
   - read-until-close, when neither field is present.

   A chunked body is a sequence of chunks, each a chunk-size line (one or more
   hexadecimal digits, of any length, optionally followed by `;` and extension
   bytes of HTAB, `0x20` to `0x7E`, or `0x80` to `0xFF`), the chunk data, and
   CR LF; then a zero-size chunk line, a trailer section of field lines valid
   as in `TR-HTTP-05` whose header-list size is at most 65536, and an empty
   line. Every chunk-size and trailer line ends in CR LF and is at most 4096
   bytes, excluding CR LF. Trailer fields are discarded. The body is complete
   only when that final empty line has been read.

   Any other framing (including `Transfer-Encoding` on `HTTP/1.0`), any
   violation of the chunked grammar, and a body that ends before its framing
   says it should, is a body read failure.
7. **`TR-HTTP-07` — Informational responses.** On `HTTP/1.1`, `1xx` responses
   other than `101` are skipped, at most 8 of them; a ninth, or any `1xx`
   response on `HTTP/1.0` (including `101`), is `DEC-08` with reason
   `read_error`. Each skipped `1xx` response is bounded like a final head,
   ignores length and encoding fields, and has no body; nothing is read as
   body before the next status line. On `HTTP/1.1`, a `101` response is a
   final head that is never acted on, and nothing after its head is read.
8. **`TR-HTTP-08` — Repeated fields.** Except where a rule inspects individual
   field lines (`Transfer-Encoding` in `TR-HTTP-06` and `Content-Type` in
   `TR-HTTP-10`), a header field that appears more than once is evaluated as
   its values joined, in order, by `, ` (comma, space).
9. **`TR-HTTP-09` — Valid request.** An outgoing request is sent as `HTTP/1.1`
   with a single decimal `Content-Length` equal to the encoded request body
   byte length, and never sends `Transfer-Encoding` or duplicate framing
   fields. Every outgoing header value, including the credential, is
   non-empty, has no leading or trailing space (`0x20`) or HTAB (`0x09`), and
   holds only HTAB, `0x20` to `0x7E`, or `0x80` to `0xFF` bytes. An invalid
   value is found before any connection is made and is `DEC-06` with reason
   `other`. Cancellation or deadline expiry observed after establishment and
   before hand-off is `DEC-05`.
10. **`TR-HTTP-10` — Media type.** `Content-Type` must appear exactly once; a
    field that is absent or appears more than once is a media type other than
    `application/json`, whatever the joined value would be. The value, with
    surrounding spaces and tabs removed, is `application/json` only when it is
    the type and subtype `application/json` (case-insensitive), followed by
    zero or more parameter sections, each of optional spaces and tabs, `;`,
    optional spaces and tabs, and then optionally one parameter. A parameter
    is a token name, `=`, and a value that is a token or a quoted string, with
    no spaces or tabs around `=`. A quoted string is `"`, then bytes that are
    HTAB, space, `0x21`, `0x23` to `0x5B`, `0x5D` to `0x7E`, or `0x80` to
    `0xFF`, or a backslash followed by HTAB, space, `0x21` to `0x7E`, or
    `0x80` to `0xFF`, then `"`. Parameter names, compared case-insensitively,
    do not repeat. Any other value is a media type other than
    `application/json`.

## 2. Decision-table bindings (`DEC-06` to `DEC-12`)

Under `http-1.1`, "final response received" means a final response head was
read completely, was valid, and was within the head bound (`TR-HTTP-05`).
"Response payload complete" means end-of-body arrived within the cap; for
responses that read no body (status `101`, `204`, `304`, or outside `200` to
`599`), it holds immediately when the final head is received.

| Rule     | `http-1.1` condition                                                                                                                   | `status`                        | `reason`                                                                              |
| -------- | -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------- | ------------------------------------------------------------------------------------- |
| `DEC-06` | Outgoing header value invalid (`other`), or name resolution (`name_resolution`), connection (`connect`), or TLS (`tls`) failed pre-send | `transport_failure_before_send` | `name_resolution`, `connect`, `tls`, `other`                                          |
| `DEC-07` | Cancelled or deadline expired after hand-off and before body complete (`possibly_sent` pre-head; `response_received` mid-body)         | `cancelled`                     | `caller`, `deadline`                                                                  |
| `DEC-08` | Connection closed cleanly before final head (`connection_closed`), read/head-grammar/1xx error (`read_error`), or head > 65536 (`head_too_large`) | `completion_unknown`            | `connection_closed`, `read_error`, `head_too_large` (`no_response` is forbidden)      |
| `DEC-09` | Final head received with status `101` or outside `200` to `599`                                                                        | `unexpected_response`           | `unexpected_status`                                                                   |
| `DEC-10` | Final head received with status `300` to `599`                                                                                         | `provider_failure`              | `300..399`: `redirect`; `401, 403`: `authentication`; `429`: `rate_limited`; other `400..499`: `request_rejected`; `503` or dialect `http_overload_statuses`: `overloaded`; other `500..599`: `server_error` |
| `DEC-11` | `200..299` final head fails body delivery, checked in order: non-identity `Content-Encoding`, body over cap, body read failure, media type not `application/json` | `unexpected_response`           | `unexpected_encoding`, `response_too_large`, `body_read_error`, `unexpected_media_type` |
| `DEC-12` | `200..299` response passes `DEC-11`, so it is eligible for envelope evaluation; body is outside the strict JSON profile or lacks required dialect structure | `unexpected_response`           | `malformed_envelope`                                                                  |

Precedence and body-free status notes:

- Because responses with status `101`, `204`, `304`, or outside `200` to `599`
  read no body, `DEC-07` with `dispatch: "response_received"` occurs only on
  `200` to `599` responses other than `204` and `304`.
- A `204` response has an empty body and therefore reaches only `DEC-11`
  (`unexpected_encoding` or `unexpected_media_type`) or `DEC-12`
  (`malformed_envelope`).
- For a `200` to `599` response other than `204` and `304`, once a body byte
  beyond the cap has been observed, or a complete, valid declaration has
  stated more body bytes than the cap allows, the outcome is decided by
  `DEC-10` or `DEC-11`, even if cancellation, the deadline, or a read error
  follows or is observed at the same time. A declaration is a `Content-Length`
  in a final head whose framing is valid, or a complete, valid chunk-size
  line. Invalid framing is not a declaration: when cancellation or the
  deadline is observed with it, `DEC-07` decides.
- Only `200..299` responses that pass `DEC-11` and `DEC-12` proceed to
  `DEC-13` through `DEC-18` in
  [semantic-validation.md](../semantic-validation.md).

## 3. `http-1.1` provider facts

Under `http-1.1`, `outcome.provider` is required on every `response_received`
outcome, and `outcome.provider.http_status` is set to the final HTTP status
code (`101` or `200..999`).

- Header-sourced facts (`request_id`, `retry_after_ms`, when declared by the
  dialect profile as `response_header` sources) may be extracted from any
  final head (`response_received`) after `TR-HTTP-08` joining, subject to the
  filtering rules in [semantic-validation.md](../semantic-validation.md)
  section 8. When `retry_after_ms` uses `delta_seconds_ms`, only the
  delta-seconds form (one or more ASCII digits, leading zeros allowed, value
  at most `3600` before multiplying by `1000`) is accepted; HTTP-date values
  are omitted.
- For a `200..299` response, envelope-sourced facts (`response_envelope`
  pointers) are read only when the response passes `DEC-11` and `DEC-12`.
- For a `300..599` response, error-body facts (`error_envelope` pointers) are
  read only when the body is complete within the response cap, uses identity
  encoding (`TR-HTTP-04`), and parses as a JSON object under the strict JSON
  profile.

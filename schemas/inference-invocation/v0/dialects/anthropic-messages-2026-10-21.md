# Dialect profile: `anthropic.messages/2026-10-21`

This profile maps `contract: inference-invocation/v0` onto the Anthropic
Messages API. It fixes every dialect-specific choice that
[semantic-validation.md](../semantic-validation.md) leaves to a profile, so
independent implementations produce the same request and the same outcome.
Implementations pin it together with their conformance vectors.

## Request

`POST {base}/v1/messages` with these header fields and no others set by the
codec:

| Header              | Value                     |
| ------------------- | ------------------------- |
| `anthropic-version` | `2026-10-21`              |
| `content-type`      | `application/json`        |
| `x-api-key`         | the configured credential |

The transport sends no `accept-encoding` other than `identity` (transport
rule 4). No `authorization`, `anthropic-beta`, or idempotency header is
sent.

Body:

| Field                  | Source                                                  |
| ---------------------- | ------------------------------------------------------- |
| `model`                | `path.model`                                            |
| `max_tokens`           | `limits.max_output_tokens`                              |
| `system`               | `input.system`, omitted when absent                     |
| `messages`             | `input.messages` in order, each `{role, content: text}` |
| `output_config.format` | `{type: "json_schema", schema: output.schema}`          |

Sampling parameters (`temperature`, `top_p`, `top_k`) are never sent; this API
version rejects them. Structured output is generally available in this
version and needs no beta header.

## Response structure (rule 12)

A 2xx envelope must be one JSON object under the strict profile with at
least:

- `stop_reason`: a string;
- `content`: an array of objects, each with a string `type`; a block of type
  `text` also has a string `text`.

Anything else is `malformed_envelope`. Other members, including `type`,
`role`, and `id`, are neither required nor checked.

## Finish classes

| `stop_reason`                   | Finish class    | Outcome                                     |
| ------------------------------- | --------------- | ------------------------------------------- |
| `end_turn`                      | `normal`        | content rules                               |
| `refusal`                       | `refusal`       | `refused/refusal`                           |
| `max_tokens`                    | `length_limit`  | `incomplete/max_output_tokens`              |
| `model_context_window_exceeded` | `context_limit` | `incomplete/context_window`                 |
| `tool_use`                      | `tool_request`  | `unexpected_response/tool_request`          |
| `pause_turn`                    | `pause`         | `unexpected_response/pause`                 |
| `stop_sequence`                 | `unknown`       | `unexpected_response/unknown_finish_reason` |
| any other value                 | `unknown`       | `unexpected_response/unknown_finish_reason` |

`stop_sequence` is unknown because v0 never sends stop sequences. This
dialect has no content-filter class.

## Content

| Block type                                    | Treatment                                                                                             |
| --------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `text`                                        | output text; more than one is `unexpected_content`                                                    |
| `thinking`, `redacted_thinking`               | ignored                                                                                               |
| `tool_use`, `server_tool_use`, `mcp_tool_use` | tool-call item: decides `tool_request` (rule 15) unless the finish class is `refusal`, `length_limit`, or `context_limit` |
| any other type                                | `unexpected_content` under a normal finish                                                            |

No text block yields empty output text, which the content rules report as
`invalid_output/empty`.

## Provider facts

| Fact                                        | Source                                                                                                |
| ------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `http_status`                               | final status code                                                                                     |
| `request_id`                                | `request-id` header                                                                                   |
| `retry_after_ms`                            | `retry-after` header, delta-seconds form only (one or more ASCII digits, leading zeros allowed, value at most 3600 before multiplying by 1000) |
| `native_finish_reason`                      | envelope `stop_reason`                                                                                |
| `reported_model`                            | envelope `model`                                                                                      |
| `usage.input_tokens`, `usage.output_tokens` | envelope `usage` members                                                                              |
| `native_error_type`                         | non-2xx body `error.type`                                                                             |

Each fact is kept only when it satisfies section 8 of
[semantic-validation.md](../semantic-validation.md). An HTTP-date
`retry-after` is omitted.

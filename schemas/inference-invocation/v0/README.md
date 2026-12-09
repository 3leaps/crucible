# Inference Invocation v0 (PROPOSED)

This family defines one bounded, tool-free request to an inference provider
and the caller-visible outcome of that request. The contract identity is the
host-less capability token `contract: inference-invocation/v0`. Every
invocation and outcome record carries it in a `capabilities` array, beside its
`kind`.

Status: **proposed**. Consumers should vendor an exact reviewed revision and
record the source revision and artifact digests.

## Boundary

An invocation asks one selected inference path for one structured JSON result
under caller-set limits. It carries the requested model, ordered text turns, a
result schema from a portable subset, an output-token limit, a deadline, and an
optional response-size cap. It carries no endpoint, credential, account
identity, retry policy, fallback, tool, or streaming setting. Endpoint and
credential selection belong to the host.

An outcome reports three independent facts:

- **terminal status**: what the caller may do with the result (`completed`,
  `invalid_request`, `unsupported`, `cancelled`,
  `transport_failure_before_send`, `completion_unknown`, `provider_failure`,
  `refused`, `incomplete`, `invalid_output`, `unexpected_response`);
- **dispatch certainty**: whether request bytes were provably not sent,
  possibly sent, or answered;
- **attempts**: attempts, at most one. An attempt begins when the request is
  handed to a connection.

Only `completed` exposes a result, and only after the library has validated
the whole result against the caller's schema. Provider facts such as finish
reason, request ID, reported model, and usage are preserved when observed and
absent otherwise.

The outcome describes an invocation. Observed execution hosts, latency,
qualification verdicts, and quality scores belong to separate observation or
qualification records. A declared `path_ref` points to an
[inference-path-taxonomy/v0](../../inference-path-taxonomy/v0/README.md)
`path_identity` and is never evidence of where inference ran.

## Files

| File                                                 | Purpose                                                                                                       |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `inference-invocation.schema.json`                   | Entry schema: closed union of the two record kinds                                                            |
| `invocation.schema.json`                             | Invocation record                                                                                             |
| `outcome.schema.json`                                | Outcome record, including the allowed status/dispatch/attempt combinations                                    |
| [semantic-validation.md](./semantic-validation.md)   | Ordered decision table, reason codes, and provider-fact rules                                                 |
| [output-schema-subset.md](./output-schema-subset.md) | Portable result-schema subset and local validation rules                                                      |
| [dialects/](./dialects/)                             | Dialect profiles: native request mapping, envelope structure, finish classes, content items, and fact sources |
| `examples/`, `rejects/`                              | Controls: examples validate, rejects fail                                                                     |

## Industry alignment

Provider-native finish reasons and error types are preserved verbatim beside
the portable reason codes. Native provider request and response shapes are
qualified outside this contract, against pinned wire fixtures.

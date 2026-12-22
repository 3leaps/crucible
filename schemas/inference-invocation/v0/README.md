# Inference Invocation v0 (PROPOSED)

This family defines one bounded, tool-free request to an inference provider,
the caller-visible outcome of that request, and the machine-validated manifest
shape for dialect profiles. The contract identity is the host-less capability
token `contract: inference-invocation/v0`. Every invocation, outcome, and
dialect-profile record carries it in a `capabilities` array, beside its `kind`.

Status: **proposed**. Consumers should vendor an exact reviewed revision and
record the source revision and artifact digests.

## Boundary

An invocation asks one selected inference path for one structured JSON result
under caller-set limits. It carries the requested model, ordered text turns, a
result schema from a portable subset, a caller-supplied schema name, an
output-token limit, a deadline, and an optional response-size cap. It carries
no endpoint, credential, account identity, retry policy, fallback, tool, or
streaming setting. Endpoint, credential, and profile selection belong to the
host.

An outcome reports three independent facts alongside the selected profile
binding (`outcome.profile`, required whenever an attempt or transport setup
failure is reported):

- **terminal status**: what the caller may do with the result (`completed`,
  `invalid_request`, `unsupported`, `cancelled`,
  `transport_failure_before_send`, `completion_unknown`, `provider_failure`,
  `refused`, `incomplete`, `invalid_output`, `unexpected_response`);
- **dispatch certainty**: whether request bytes were provably not sent,
  possibly sent, or answered under the selected transport profile;
- **attempts**: host hand-off attempts, at most one.

Only `completed` exposes a result, and only after the library has validated
the whole result against the caller's schema. Provider facts such as finish
reason, request ID, reported model, and usage are preserved when observed and
absent otherwise; under `http-1.1`, `provider.http_status` is required on every
`response_received` outcome and forbidden under non-HTTP transport profiles.

The outcome describes an invocation. Observed execution hosts, local process
telemetry, latency, caller correlation identifiers, qualification verdicts, and
quality scores belong to separate observation or qualification records. A
declared `path_ref` points to an
[inference-path-taxonomy/v0](../../inference-path-taxonomy/v0/README.md)
`path_identity` and is never evidence of where inference ran.

## Files

| File                                                 | Purpose                                                                                                             |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `inference-invocation.schema.json`                   | Entry schema: closed union of the three record kinds (`invocation`, `outcome`, `dialect_profile`)                   |
| `invocation.schema.json`                             | Invocation record                                                                                                   |
| `outcome.schema.json`                                | Outcome record, including `outcome.profile` and allowed status/dispatch/attempt/transport combinations              |
| `dialect-profile.schema.json`                        | Dialect profile manifest indexing transport binding, contract pins, finish/content mappings, and fact sources       |
| [semantic-validation.md](./semantic-validation.md)   | Strict JSON profile, host obligations, ordered decision table (`DEC-01`..`DEC-18`), reason codes, and fact rules    |
| [transports/http-1.1.md](./transports/http-1.1.md)   | HTTP/1.1 transport profile (`TR-HTTP-01`..`TR-HTTP-10`, HTTP decision bindings, and HTTP provider-fact rules)       |
| [output-schema-subset.md](./output-schema-subset.md) | Portable result-schema subset and local validation rules                                                            |
| `examples/`, `rejects/`                              | Offline schema and synthetic profile controls: examples validate, rejects fail                                      |

## Dialect profiles and qualification

Provider-native finish reasons and error types are preserved verbatim beside
the portable reason codes and interpreted through `outcome.profile`. Dialect
profiles (their normative request/response specifications, `dialect_profile`
manifests, conformance vectors, and pinned wire fixtures) are published with
each dialect profile outside this repository. The in-tree synthetic profiles in
`examples/` serve as vendor-free offline witnesses; public wire-level
behavioral vectors for a synthetic `http-1.1` dialect in this repository are
required before this contract leaves `proposed` status.

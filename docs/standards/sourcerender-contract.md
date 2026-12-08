---
title: "SourceRender Contract"
description: "Source artifacts, evidence lineage, domain-scoped observations and review of reader outputs"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-12-08"
maintainer: "core-standards"
reviewers: ["architecture", "data-engineering"]
approvers: ["lead-maintainer"]
tags: ["evidence", "provenance", "contract"]
content_license: "CC0"
relatedDocs:
  - "docs/standards/data-acquisition-contract.md"
  - "docs/standards/data-artifact-contract.md"
  - "docs/standards/process-run-contract.md"
audience: "implementers"
---

# SourceRender Contract

**Proposed v0.** SourceRender produces a source-grounded edition for a particular reader or decision. Each substantive claim in the edition identifies what it concerns and traces its evidence through the transformations back to the captured source. A domain author supplies the kinds of claims the reader needs, their target schemas, and the source roles eligible to support them.

## Wire documents

Resolve `contract: sourcerender/v0` through a trusted local [contract manifest](../../schemas/sourcerender/v0/contract.json). The exchange works with files, pipes, or a content-addressed store. The five documents can be retained and exchanged separately. An operator can keep a profile and every artifact private.

| Document     | Contents                                                                                            | Exact binding                                                                                   |
| ------------ | --------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| Profile      | Domain identity and revision, vocabulary of source roles, typed claim kinds, required review checks | Pins the caller parameter schema and each claim kind’s target and optional value schemas        |
| Caller brief | Audience, intended use, named questions and selection parameters                                    | Pins the profile revision                                                                       |
| Evidence run | Source receipts, ordered transform steps, immutable artifact identities, scoped evidence locations  | Pins the profile and fingerprints each native and derived artifact                              |
| Observations | Candidate statements, each with a kind, structured target, human-readable summary and evidence IDs  | Pins both the evidence run and the caller brief and identifies the questions each claim answers |
| Review       | Reviewer, check outcomes, optional reference and reader edition                                     | Pins the observations and any reference and rendered bytes used                                 |

A digest uses SHA-256 over the **exact bytes** and the prefix `sha256:`. A changed byte, including a change in JSON serialization, produces a new revision of the evidence chain. Resolve resources by digest in an operator-selected store and check the bytes before use. The capability and domain names are opaque identifiers. Parse JSON with duplicate-member detection before schema validation. A file path, URL, tool name or origin in a received document grants no authority to fetch, execute, transmit to a model, or publish.

### 1. Source artifacts and acquisition

A source ID names one acquisition observation in the run. Separate imports may have identical payload digests. Record the native media type, byte length, digest, method, local import time, and scope. Keep the upstream acquisition time, origin and optional original receipt digest when known. Whenever `origin` or `acquired_at` is recorded, record its matching basis (`origin_basis` or `acquired_at_basis`): `adapter-observed` when recorded directly by the acquisition adapter at capture time, `operator-asserted` when supplied by the operator during import, or `file-claimed` when read from untrusted metadata inside the captured bytes (such as an MHTML `Snapshot-Content-Location` header). An imported file of unknown origin omits both `origin` and `origin_basis` and remains a valid starting point. A signed receipt or trusted timestamp can be verified separately against an operator's trust policy. Apply access, retention, model-use and export permissions to each operation. Repacking or deriving an artifact supplies no new grant. If a reviewer can see a digest but cannot access the bytes, record the affected check as inconclusive. A digest mismatch is an integrity failure.

Scope records the selection and its coverage. A count has a unit. `complete` is a claim about the named selection only. Use `unknown` where the upstream population is unobserved and `partial` for a known gap. For example, a saved page may contain nine comments with unknown site-wide coverage. A later projection can examine the first five in captured order at reply depth zero. The two counts, selections and coverage statements belong to their respective operations. An absent field in those five cannot establish site-wide absence.

An adapter accepts an operator-authorized source and emits native bytes plus import metadata. A file or stdin importer, a normal browser save, and a feed client can share this interface. A browser extension may carry the metadata in a sidecar or a framed stream. When upstream planning, source terms or capacity allocation apply, retain the associated receipt or plan reference through the acquisition receipt. The [acquisition contract](data-acquisition-contract.md) covers those planning decisions. The [artifact descriptor](data-artifact-contract.md) covers packaging and export controls. A [coverage attestation](../../schemas/coverage-attestation/v0/README.md) can independently assess a producer's scope statement.

### 2. Projections and transformation chains

Each successful step names its producer and version, input artifact IDs and newly created output IDs. Pin the configuration when a recipe, mapping, model configuration or other external parameter affects interpretation. The operator resolves a producer through trusted local configuration. A producer declaration is descriptive data. Run telemetry can use [process-run](process-run-contract.md).

Process steps in array order. Each input MUST already exist. All step IDs MUST be unique and each artifact ID MUST have exactly one producer, including native sources. A step can consume several artifacts and emit several. A failed or interrupted step cannot declare an output as available evidence until its complete bytes verify. A bounded successful selection may be recorded as partial. An empty result with known scope differs from missing output after a failure.

Each anchor identifies an artifact and a locator. The portable locator `byte-span` is a nonempty half-open interval in the exact named bytes, with its own slice digest. Verify bounds and digest. A source anchor has no parents. Every derived anchor MUST cite one or more anchors in immediate input artifacts that actually contributed to the selected material. Check each edge and follow all paths back to native sources. A join cites every contributing side, while a field copied from one input needs only that input. When decoding or transcoding changes bytes, distinct parent and child spans can support the same value.

A `profile:NAME/vN` locator resolves under an operator-pinned locator implementation and configuration. Examples include a MIME member and DOM path, XML record and field, PDF page and box, or audio track and time interval. An unavailable resolver yields an inconclusive evidence check. An ambiguous, out-of-bounds or mismatched locator fails verification. A resolvable neighboring row can still be the wrong row. The adapter or an independent domain check must substantiate the parent relationship and role assignment. Swapping the roles on two valid citations preserves the set of roles but can reverse the meaning of a comparison.

**Bulk and aggregate anchors (v0 limit).** The inline `anchors` map in `evidence-run` is intended for bounded claim-level citations, not one inline anchor per row of a large (e.g., million-row) dataset. An aggregate claim over many records MUST cite either (a) a `profile:NAME/vN` range, partition, or member-set locator whose `parents` reference the contributing source range or partition anchors, or (b) an ordinary anchor on a digest-pinned member-set or index artifact emitted by a transform step (whose `scope` records the selection, coverage, unit, and count), with that anchor's `parents` referencing the contributing range or partition anchors in the inputs. Out-of-line anchor-table artifacts (`anchors_digest`) are not part of `sourcerender/v0`.

For example, an importer can retain a release archive, a decompressor can emit XML, an extractor such as Sumpter can emit selected records, and a formatter can produce a reader view. Preserve the archive bytes, the decompressed artifact identity and the extractor recipe digest. Pin the extractor's manifest in the step's optional `receipt_digest`. Where an extractor exposes only file-level provenance, the adapter must add a resolvable record mapping before claiming field-level evidence. A Markdown structure inspection is useful for authoring that mapping. It cannot establish that a particular claim is supported.

#### Adapter composition (informative)

A command-line adapter can read native bytes on stdin, emit native or transformed bytes on stdout, write diagnostics to stderr and send its receipt to a separate file or descriptor. A browser adapter can hand a saved artifact to the same importer. A local orchestrator can match declared input and output media types, assign artifact IDs, compute hashes while streaming and finalize the evidence run after all required streams close successfully. A filter that needs random access may spool locally. The contract imposes no shared custody service or network fetch.

Consider a pipe that decompresses an archive, extracts records with a versioned recipe and joins two editions. A downstream process might exit successfully after an upstream process failed partway. Check each exit and byte count before admitting the result. Preserve the last verified input on failure. A retry can reuse a verified intermediate when its input, tool and configuration pins agree. Record a new attempt independently, even when it yields identical bytes. Sampling, normalization, deduplication and truncation belong to named steps with their own selection scope. Keep adapter installation, execution policy and orchestration in the adopting tool.

### 3. Caller brief and domain observations

A brief fixes the audience, intended use, questions and parameter values for one request. Validate its parameters against the profile’s pinned schema. The brief and evidence run MUST pin the same profile. Another brief may reuse that run when its capture and projection scope suffice. A changed question or parameter requires observations bound to the new brief.

Each claim MUST name one or more question IDs from the bound brief. Evaluate the substance against those questions and report any unanswered question in the review. An empty answer requires a coverage assessment before it can support an absence claim. If the claim kind declares a value schema, the claim MUST carry a value valid under its exact pinned schema. Otherwise omit the value. For a partial collection, a domain can represent an observed count and an unknown population total separately.

A claim kind selects a digest-pinned JSON Schema (Draft 2020-12) for the target object. Resolve schema references only from pinned local resources. V0 authors can use a self-contained schema with internal references. External dependencies require a trusted mapping from each reference to immutable bytes. Unknown kinds, invalid targets, undeclared roles, overlapping required and optional roles, and unresolved evidence IDs are errors.

A claim cites existing evidence anchors. Read each role from the pinned anchor. The cited roles MUST include every required role and fall within the union of required and optional roles for that claim kind. A comparison can require both earlier and later records. A reader-reported tip can require an attributed comment. Assigning the correct role and identifying the correct subject still need evidence. Two correctly shaped catalog targets can refer to different products.

A verifier should independently check component, entity, reporting level, unit, date, qualifiers and negation wherever the domain uses them. It should also check the capture for required claims omitted entirely by the selector. An assertion of absence requires evidence covering the relevant collection. Preserve disagreements as observations with both sources and their scopes. Review can mark an anomaly unresolved.

### 4. Verification and reader output

Check IDs and their acceptance criteria belong to the domain profile and its trusted implementation. For each required check, report exactly one of `pass`, `finding`, or `inconclusive`, with a reason and any affected claim IDs. A check may cover the whole run, for example an omission. Unknown claim IDs or duplicate results for a check kind invalidate the review. An unexpected check kind also invalidates the review. For a valid check set, report each missing required check. The aggregate is `finding` if any required check reports a finding, `inconclusive` if any required check is missing or inconclusive, and `pass` otherwise. A correctly qualified unknown answer can pass. Findings and inconclusive checks remain visible to the consumer.

Pin the reference material used, such as an independently prepared checklist. To assess a reader edition, record its producer and fingerprint and inspect the actual output. Check that required claims, qualifications, order or grouping, and source attribution survived rendering. A stored candidate does not demonstrate what a hidden HTML element, clipped table, or mislabeled section showed the reader. If the final presentation cannot be inspected, record that check as inconclusive. A reviewer may use a classifier or a human where wording is ambiguous. Record the reviewer version and applicable configuration. A semantic assessment cannot erase a failed integrity check. A rerun creates a separate review of the same frozen observations. A corrected observation set gets its own digest and review.

## Composition with other contracts

Use [record-collection](../../schemas/record-collection/v0/README.md) for a bundle of selected record revisions and [coverage-attestation](../../schemas/coverage-attestation/v0/README.md) for a scoped assertion about coverage. Preserve the issuer and scope of each assertion. A relied-upon collaborative decision can cite the frozen review and edition under [Fierce Collaboration Review](fierce-collaboration-review.md).

An engine can expose operations through [application-control](../../schemas/application-control/v0/README.md). For persisted execution, [durable-runner](../../schemas/durable-runner/v0/README.md) owns task identity, idempotency windows and attempt transitions. Its canonical task identity and a SourceRender exact-byte artifact digest serve different purposes. Provider selection, retry policy and reviewer tier belong to the implementation and its operator.

## Security considerations

- **Hostile source bytes (unpacked MHTML and HTML editions):** Captured web archives and HTML documents are untrusted input. Extractors MUST NOT execute scripts, evaluate active content, or fetch remote subresources when parsing or projecting a capture. Renderers that emit HTML editions MUST escape extracted text or apply an explicit strict sanitization policy, MUST NOT copy raw untrusted markup into the edition, and SHOULD emit restrictive isolation headers (such as `Content-Security-Policy: default-src 'none'; base-uri 'none'` with no script execution).
- **Model-bound data:** A source or derived artifact MUST NOT be transmitted to a model unless the operator's policy explicitly grants model processing for that source. Projecting, repacking, or summarizing an artifact supplies no new model-use or publication permission.

## Runner failure map

| Boundary          | Seed a failure                                                                                                                        | Expected response                                                                                                   |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Source            | Flip one byte after import, or supply a truncated stream with the original receipt                                                    | Refuse the artifact binding before extraction                                                                       |
| Source            | Import time is known, publication time is unknown, or the upstream comment count is unavailable                                       | Preserve the unknown and limit the scope of downstream claims                                                       |
| Projection        | Substitute another recipe revision, cite a skipped step or missing join parent, or resolve a named row twice                          | Reject stale or ambiguous evidence. If the necessary mapping is unavailable, mark the check inconclusive            |
| Projection        | Drop an aside, table cell, or field qualifier during parsing                                                                          | Compare with a native reference and record projection loss even if downstream stages faithfully copied the omission |
| Observation       | Treat a reader variation as a publisher instruction, a condition as an aggregate, or two records at different levels as a time series | Report a role or target mismatch, retaining the original evidence                                                   |
| Observation       | Change a unit, negate a condition, generalize a bounded sample, or omit an independently required claim                               | Record the specific unsupported wording, scope or omission                                                          |
| Review and render | Reuse a review after editing a claim or the rendered bytes                                                                            | Refuse the stale digest                                                                                             |
| Review and render | Hide a required qualifier in the final edition, skip a required check, or receive an uncertain model verdict                          | Record a presentation finding or an incomplete or inconclusive review as appropriate                                |

The [synthetic examples and controls](../../schemas/sourcerender/v0/README.md) distinguish byte and shape checks from the domain assertions that need an independent reference. The matrix is an adoption and qualification target. Passing the fixture checker establishes only the behaviors those fixtures exercise.

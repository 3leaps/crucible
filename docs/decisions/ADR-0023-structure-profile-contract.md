---
id: "ADR-0023"
title: "Content-free structure profiles as a portable contract"
status: "proposed"
date: "2026-12-11"
last_updated: "2026-12-11"
deciders:
  - "@3leapsdave"
  - "entarch"
scope: "Crucible foundation / portable data contracts"
tags: ["privacy", "diagnostics", "interchange-contract"]
---

# ADR-0023: Content-Free Structure Profiles as a Portable Contract

## Status

**Proposed.** The candidate `contract: structure-profile/v0` has a prose
standard, a structural schema, examples and negative controls for the
`web_capture` format at the `shape` level. Publication does not qualify any
producer.

## Context

The documents that break renderers and extractors are often the large,
complex, report-style ones: financial dashboards, test results, assessment
reports, security reviews. Many of them are confidential, so the person who
has the failing document cannot share it, and the failure cannot be studied.

What a maintainer needs to reproduce such a failure is usually the
document's shape: which layout features it uses, how deep it nests, whether
it uses frames, how its references resolve. That shape can be described
without the content. For the description to be shared, the person sharing
it must be able to confirm via schema validation that it carries nothing
outside a fixed vocabulary, booleans and bounded integers, while
understanding what validation alone does not prove (honest counts).

## Decision

1. Define `contract: structure-profile/v0`: one JSON document per profiled
   document, with a closed `{kind, code}` refusal when profiling fails.
2. Make the content-free property a property of the schema, so a validator
   can confirm it. Every object is closed, every string is a schema
   constant or enum member, every number is an integer from 0 to 2^53 - 1,
   and no keyword that admits open text is used. The controls prove these
   properties by walking the schema and check that each kind of loophole is
   detected.
3. Bucket counts by default into log2 classes; exact counts are opt-in and
   recorded in `disclosures`. Byte sizes are always classes.
4. Keep producer identity, versions and timestamps out of the profile; they
   belong in an outer receipt.
5. Start with one format (`web_capture`) and one level (`shape`). Reserve
   the `skeleton` and `source` levels and the `pdf`, `ooxml` and `image`
   formats; each is added in a later revision with its own rules, examples
   and rejects.
6. Hold producers to the schema and to a synthetic canary set: no seeded
   marker may appear in a profile, and refusals never echo parser text.

## Alternatives

- **A free-form diagnostic report** reviewed by the sharer. Rejected: a
  reviewer cannot reliably spot content in a long report, and the tool
  becomes the trust boundary.
- **Redaction of the original document.** Rejected for v0: redaction errors
  leak content, and the result is hard to check. A renderable `skeleton`
  level with closed rules is reserved for a later revision.
- **Maps keyed by observed names** (for example MIME types or tag names as
  keys). Rejected: keys taken from the document can carry content even when
  every value is an enum.

## Deciders

- @3leapsdave
- entarch

## Consequences

- A profile can travel where the document cannot: schema validation alone
  proves that no readable text, URLs, names or digests appear outside the
  closed vocabulary, booleans and bounded integers. Validation does not prove
  that the counts honestly reflect the document (121 count fields carry
  roughly 550 bits in bucketed mode and roughly 6,400 bits in exact mode,
  about twelve times higher); comparing against a second producer run on the
  same document under matching limits checks honesty.
- A profile still reveals quantities and template signatures. The standard
  says so, and bucketed counts reduce what is revealed.
- New features to count need a rules revision and a schema change, since
  the vocabulary is closed.

## References

- [Structure Profile Contract](../standards/structure-profile-contract.md)
- [structure-profile/v0 schemas](../../schemas/structure-profile/v0/README.md)
- [SecDR-0002](SecDR-0002-secret-surface-non-disclosure-and-input-isolation.md)
  for synthetic-canary non-disclosure controls

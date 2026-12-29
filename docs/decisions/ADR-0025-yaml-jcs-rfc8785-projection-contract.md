---
id: "ADR-0025"
title: "YAML projection to RFC 8785 canonical bytes as a foundation contract"
status: "proposed"
date: "2026-12-23"
last_updated: "2026-12-29"
deciders:
  - "@3leapsdave"
  - "entarch"
scope: "Crucible foundation / portable canonicalization contracts"
tags: ["yaml", "jcs", "rfc8785", "i-json", "canonicalization", "digests"]
relates-to:
  - "crucible ADR-0001 (schema and config versioning)"
  - "crucible PDR-0006 (shipping charter)"
  - "crucible PDR-0013 (byte-exact repository data)"
  - "crucible EPR-0005 (test evidence independence)"
---

# ADR-0025: YAML Projection to RFC 8785 Canonical Bytes as a Foundation Contract

## Status

**Proposed.** Companion artifacts:
[`docs/standards/yaml-jcs-rfc8785-projection.md`](../standards/yaml-jcs-rfc8785-projection.md)
and [`schemas/yaml-jcs-rfc8785/v0/`](../../schemas/yaml-jcs-rfc8785/v0/README.md).
Publication does not assert that any implementation conforms.

## Context

Signing, content-addressing, and comparing YAML configuration files require a
deterministic rule that turns raw YAML bytes into canonical bytes and refuses
ambiguous or non-interoperable constructs fail-closed. RFC 8785 (JSON
Canonicalization Scheme, JCS) and RFC 7493 (I-JSON) standardize the JSON target
domain and byte serialization, and YAML 1.2.2 Core Schema standardizes YAML tag
resolution, yet none of those specifications defines how a YAML 1.2.2 stream is
projected onto the I-JSON domain.

When projection rules live inside an individual YAML parser's specification, a
command-line tool's documentation, or a test-corpus decision record:

- library error types and unrelated specification revisions move the cited
  authority even when projection semantics do not change;
- a test corpus ends up defining the rule it is meant to grade rather than
  deriving expectations from an independent specification; and
- a second implementation cannot claim conformance without citing another
  implementation's API surface.

Because a canonical byte sequence and its SHA-256 digest are the product of the
projection, silent behavioral drift under a fixed profile identifier breaks
stored pins and signatures.

## Decision

### 1. Publish a neutral composition standard and small derived case bundle

Crucible defines [`contract: yaml-jcs-rfc8785/v0`](../../schemas/yaml-jcs-rfc8785/v0/README.md)
and the normative specification
[`docs/standards/yaml-jcs-rfc8785-projection.md`](../standards/yaml-jcs-rfc8785-projection.md),
preserving the profile scheme identifier `jcs-rfc8785-v0` over pinned base
specifications: YAML 1.2.2 (2021-10-01) Core Schema, RFC 7493, RFC 8785, and
SHA-256.

Normative text is implementation-neutral and names no library API, option
struct, or language-specific error type. Crucible carries a small, byte-exact
derived case set (`cases.json` and `inputs/` under
[PDR-0013](PDR-0013-byte-exact-repository-data.md)) covering every projection
rule, closed refusal kind, numeric and depth boundary, mixed-phase precedence
pair, and interop edge case. Crucible ships no YAML parser
([PDR-0006](PDR-0006-shipping-charter.md)): repository controls verify schema
validity, input byte digests, traceability to normative sections, and the RFC
8785 JCS stage of every accepted projection via Crucible's reviewed stdlib
oracle (`scripts/rfc8785-canonicalize.py`), leaving broad parser corpora to
external qualification suites.

### 2. Versioning invariant

A digest's meaning MUST NOT move under a fixed scheme identifier:

- Any change that alters the canonical output bytes or changes the
  accept-versus-refuse decision for any input requires a new scheme and contract
  major identifier (such as `jcs-rfc8785-v1` / `yaml-jcs-rfc8785/v1`), never an
  in-place revision of `jcs-rfc8785-v0`.
- Compatible revisions under `v0` once stabilized (and editorial refinements)
  may clarify prose or add derived cases consistent with existing rules, and
  must not alter any established verdict or byte output. While this contract and
  standard remain `proposed` / `draft`, adopters pin an exact Crucible release
  tag commit.

### 3. Six profile architecture rulings (`D1`–`D6`)

1. **`D1` — Two-stage evaluation across five ordered phases and twelve closed refusal kinds:**
   Refusals use five ordered phases (`input -> syntax -> limit -> structure -> resolution`)
   evaluated in two stages so that implementations never have to construct value
   trees or expand alias graphs in trailing documents of an already-refused
   stream. Compared with a single global five-phase scan across the entire
   stream, **accept/refuse verdicts and accepted canonical UTF-8 bytes and
   SHA-256 digests are unchanged**; only the reported diagnostic refusal kind on
   mixed-violation inputs moves:
   - **Stage 1 (`stream` — whole-stream scan and document-cardinality gate)**
     runs across the whole stream in strict phase order:
     - `input`: `invalid_utf8`
     - `syntax`: `invalid_yaml` (YAML 1.2.2 grammar, strict indentation, `%YAML`
       major version, surrogate escapes, undefined anchor)
     - `limit`: `too_deep` (direct source container nesting `>= 65`)
     - `structure`: `empty_stream`, `multi_document_stream`

     Stage 2 runs **only** on the single document admitted by Stage 1; an
     implementation is not required to construct or alias-expand any document of
     a stream refused by Stage 1.

   - **Stage 2 (`document` — single admitted document construction and domain projection)**
     evaluates:
     - `syntax`: `invalid_yaml` (cyclic alias, explicit Core / `!!merge` tag
       kind or lexical mismatch)
     - `limit`: `too_deep` (alias-expanded container nesting `>= 65`)
     - `structure`: `unsupported_tag`, `merge_key_rejected`, `duplicate_key`
     - `resolution`: `non_string_key`, `integer_outside_ijson`,
       `non_finite_number`, `noncharacter`

     Notice that `invalid_yaml` (`syntax`) and `too_deep` (`limit`) arise in
     both stages. For a single document admitted by Stage 1, an implementation
     MUST reject any Stage 2 violation; it MAY report any applicable violation
     across distinct nodes, and for multiple violations at the same node it MUST
     select the earliest applicable phase at that node (`syntax -> limit ->
structure -> resolution`, keeping `!custom 1: "a"` as `unsupported_tag`),
     with any applicable kind within that phase permitted. Operational
     execution-budget exhaustion before a profile verdict is established is not
     evaluated against profile refusal expectations.

2. **`D2` — Merge-key application variant reserved outside conformance:**
   The base `jcs-rfc8785-v0` profile rejects unquoted `<<` (and explicit
   `!!merge <<`) merge directives with `merge_key_rejected`, while treating
   quoted `"<<"` / `'<<'` as an ordinary string key. The variant identifier
   `jcs-rfc8785-v0-merge-apply` is reserved outside conformance claims until
   override precedence, nested merges, duplicate handling, and merge-source
   refusal cases are specified in full.
3. **`D3` — Execution budgets and `too_large`:**
   Projection parameters that alter which inputs belong to the value domain
   (`max_depth = 64`, single-document cardinality, merge-key rejection) are
   fixed by `jcs-rfc8785-v0`. Byte, node, key-length, member-count, output-byte,
   and time budgets are implementation execution budgets outside the closed
   twelve-kind refusal vocabulary; `too_large` is reserved for such operational
   budget stops ("not evaluated").
4. **`D4` — Single-document base profile; multi-document variants reserved:**
   `jcs-rfc8785-v0` projects a stream containing exactly one YAML document
   (`empty_stream` for zero documents; `multi_document_stream` for two or more).
   The variant identifiers `jcs-rfc8785-v0-ndjson` and `jcs-rfc8785-v0-array`
   are reserved for separate specification.
5. **`D5` — Fixed `max_depth = 64` on the expanded container path:**
   `jcs-rfc8785-v0` fixes `max_depth = 64`, counting simultaneously nested
   mappings and sequences along the expanded path: a root scalar has depth `0`,
   a root mapping or sequence has depth `1`, and flow and block collection
   styles count equally. An alias token adds no nesting level itself; the
   container height of its referenced target counts at the alias use site.
   Conformance cases include direct `64` accept / `65` `too_deep` boundaries and
   alias expansions crossing the `64` / `65` boundary.
6. **`D6` — Digest pairing convention without preimage alteration:**
   Consumers recording a digest produced under this profile SHOULD record the
   pair `scheme` (`"jcs-rfc8785-v0"`) and `digest`
   (`"sha256:<64 lowercase hex>"`) together, where the SHA-256 preimage is the
   exact RFC 8785 canonical UTF-8 byte sequence alone, with no scheme or prefix
   bytes prepended to the hashed bytes.

## Consequences

### Positive

- Implementations and external test corpora share one neutral, version-pinned
  reference for YAML-to-JCS projection rules, refusal codes, and phase
  precedence.
- Separation between fixed domain parameters (`max_depth = 64`, single document,
  merge rejection) and operational execution budgets (`too_large`) keeps digest
  semantics deterministic across runtimes with different memory ceilings.
- Explicit digest-meaning documentation clarifies that the digest identifies the
  projected I-JSON value rather than YAML surface formatting while guaranteeing
  collision-free safe integers.

### Trade-offs

- Crucible verifies the RFC 8785 JCS stage and case metadata mechanically, while
  the YAML 1.2.2 Core -> I-JSON resolution stage of the derived cases relies on
  specification review and cross-implementation conformance grading outside
  Crucible.
- Multi-document streams and merge-key expansion remain reserved outside base
  `jcs-rfc8785-v0` conformance until dedicated variant specifications land.

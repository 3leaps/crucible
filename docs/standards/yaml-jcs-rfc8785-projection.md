---
title: "YAML Projection to RFC 8785 Canonical Bytes"
description: "Composition profile projecting single-document YAML 1.2.2 Core Schema inputs onto RFC 7493 I-JSON and RFC 8785 JCS canonical UTF-8 bytes"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-12-29"
maintainer: "core-standards"
reviewers: ["architecture", "security", "development"]
approvers: ["lead-maintainer"]
tags: ["yaml", "jcs", "rfc8785", "i-json", "canonicalization", "digests"]
content_license: "CC0"
---

# YAML Projection to RFC 8785 Canonical Bytes

## 1. Status, scope, and pinned base specifications

`yaml-jcs-rfc8785/v0` defines the profile scheme **`jcs-rfc8785-v0`**: a
deterministic, fail-closed projection from raw UTF-8 YAML bytes to canonical
UTF-8 JSON bytes and optional SHA-256 digests. The
[schema bundle and derived cases](../../schemas/yaml-jcs-rfc8785/v0/README.md)
and [ADR-0025](../decisions/ADR-0025-yaml-jcs-rfc8785-projection-contract.md)
accompany this standard. MUST, MUST NOT, SHOULD, and MAY follow RFC 2119. This
standard is `draft` (`v0` can change before stabilization; adopters pin an exact
Crucible release tag commit), and publication makes no claim that any
implementation conforms.

`jcs-rfc8785-v0` is a composition profile over four pinned base specifications:

1. **[YAML 1.2.2](https://yaml.org/spec/1.2.2/)** (2021-10-01), **Core Schema**
   (§10.3) with strict indentation (§7.4);
2. **[RFC 7493](https://www.rfc-editor.org/rfc/rfc7493)** (The I-JSON Message
   Format);
3. **[RFC 8785](https://www.rfc-editor.org/rfc/rfc8785)** (JSON Canonicalization
   Scheme, JCS); and
4. **FIPS 180-4 / [RFC 6234](https://www.rfc-editor.org/rfc/rfc6234) SHA-256**
   where a digest is taken over canonical bytes.

Where a base specification defines lexical grammar, scalar resolution, UTF-16
key ordering, string escaping, or IEEE 754 `binary64` formatting, that base
specification governs and is not restated here beyond the boundary conditions
required for unambiguous composition.

> **Non-normative estate implementation note:** Within the 3leaps open-source
> catalog, [`3leaps/yamlprims`](https://github.com/3leaps/yamlprims) (YAML 1.2.2
> Core loading and I-JSON projection),
> [`3leaps/canonprims`](https://github.com/3leaps/canonprims) (RFC 8785 JCS
> canonicalization and digests), and
> [`3leaps/canondocs`](https://github.com/3leaps/canondocs) (command-line tool)
> target this problem space. Normative conformance depends solely on passing the
> rules below and independent qualification suites.

### Versioning rule

Any change that alters the canonical output bytes or changes the
accept-versus-refuse verdict for any byte input MUST allocate a new scheme
identifier (such as `jcs-rfc8785-v1`) and a new schema family major directory,
never an in-place change to a stabilized `jcs-rfc8785-v0`. Compatible updates
may clarify prose or add derived cases only.

### Reserved variant identifiers

`jcs-rfc8785-v0` covers single-document streams with merge keys rejected. Three
variant identifiers are reserved and lie **outside** `v0` conformance claims:

- `jcs-rfc8785-v0-merge-apply` — reserved until merge override precedence,
  sequence-of-mappings sources, nested merges, duplicate handling, and
  merge-source refusals are normatively specified with refusal vectors.
- `jcs-rfc8785-v0-ndjson` and `jcs-rfc8785-v0-array` — reserved for
  multi-document stream encodings.

---

## 2. What the digest identifies

A `jcs-rfc8785-v0` byte output or SHA-256 digest identifies the **projected
JSON value** in the RFC 7493 / RFC 8785 domain, **not** the source YAML text or
its presentation syntax:

- Projection from YAML 1.2.2 Core values to JSON values is intentionally
  many-to-one: integer `1` and float `1.0` produce the same canonical byte
  `1`; `-0`, `0`, `0.0`, and `-0.0` all produce `0`; and comments, non-content
  whitespace, mapping entry order, anchor and alias factorization, scalar style
  (plain, single-quoted, double-quoted, literal `|`, folded `>`), `%YAML 1.x` or
  ignored unknown directives, and explicit document markers (`---` and `...`) do
  not affect the canonical bytes.
- The safe-integer range rule (`[-(2^53 - 1), +(2^53 - 1)]`) exists so that two
  distinct YAML integers never map to the same IEEE 754 `binary64` number and
  yield the same canonical bytes.

### Digest recording convention (`D6`)

When a consumer records a digest produced under this profile, the SHA-256
preimage MUST be the exact RFC 8785 canonical UTF-8 byte sequence (with no
trailing line feed and no prefix or label bytes added to the hashed preimage).
Consumers SHOULD record the scheme identifier and digest together as a pair
(and, while `jcs-rfc8785-v0` remains `draft` / `proposed`, also record the
pinned Crucible commit; storing or signing a bare `sha256:<hex>` without
`scheme` creates cross-scheme domain-confusion risk against raw-file or
other canonicalization digests):

- Structured fields: `"scheme": "jcs-rfc8785-v0"` and
  `"digest": "sha256:<64 lowercase hex>"`
- Key-value text: `scheme=jcs-rfc8785-v0` alongside
  `digest=sha256:<64 lowercase hex>`

---

## 3. Projection rules and interop boundary points

An implementation accepts a raw byte sequence and emits its RFC 8785 UTF-8
canonical bytes if and only if every rule below succeeds; otherwise it fails
closed with no partial output.

### 3.1 Input encoding, BOM, and escapes (`YP-01`)

1. **UTF-8 only and initial BOM:** Input MUST be well-formed UTF-8. An initial
   UTF-8 byte order mark (`EF BB BF` at byte offset `0`) MUST be accepted and
   stripped before YAML parsing. Any ill-formed UTF-8 byte sequence—including
   UTF-16 (`FE FF`, `FF FE`) or UTF-32 byte order marks and non-UTF-8
   encodings—MUST be refused with `invalid_utf8`.
2. **Lone UTF-16 surrogates:** A YAML escape sequence denoting an unpaired
   UTF-16 surrogate code point (`U+D800` through `U+DFFF`, via `\uXXXX` or
   `\UXXXXXXXX`) is not a Unicode scalar value and MUST be refused with
   `invalid_yaml`.
3. **Unicode noncharacters:** Every resolved mapping key and string value MUST
   exclude all 66 Unicode noncharacters prohibited by RFC 7493 §2.1
   (`U+FDD0`..`U+FDEF`, and `U+nFFFE` / `U+nFFFF` across planes `0`..`16`,
   whether present as raw UTF-8 bytes or produced by YAML escape sequences); any
   occurrence MUST be refused with `noncharacter`. Adjacent Unicode scalar
   values (`U+FDCF`, `U+FDF0`, `U+FFFD`, `U+10FFFD`) are valid and serialize as
   unescaped UTF-8 per RFC 8785 §3.2.2.2.

### 3.2 Directives and single-document stream cardinality (`YP-02`)

1. **Directives:** A `%YAML 1.x` directive (including `%YAML 1.1`) MUST be
   accepted without enabling YAML 1.1 tag resolution; scalar resolution remains
   strictly YAML 1.2.2 Core Schema. An unknown/reserved directive (YAML 1.2.2
   §6.8.1, such as `%FOO bar`) MUST be ignored. A `%YAML` directive with major
   version other than `1` (such as `%YAML 2.0`), a malformed `%YAML` / `%TAG`
   directive, or a directive outside a document prologue without a preceding
   `...` marker MUST be refused with `invalid_yaml`.
2. **Exactly one document:** The stream MUST contain exactly one YAML document.
   A stream containing zero documents—empty input, UTF-8 BOM alone, comments and
   whitespace only, or bare document-end markers (`...`) with no preceding
   document—MUST be refused with `empty_stream`. A stream containing two or more
   documents MUST be refused with `multi_document_stream`.

### 3.3 Nulls, booleans, and Core scalar resolution (`YP-03`)

1. **Nulls and explicit empty documents:** Plain untagged `null`, `Null`,
   `NULL`, `~`, an omitted empty scalar value (such as `a:` with no value), and
   an explicit empty document (`---` or `---\n...` with no node content) resolve
   to JSON `null`.
2. **Core booleans only:** Plain untagged `true`, `True`, `TRUE` resolve to JSON
   `true`, and `false`, `False`, `FALSE` resolve to JSON `false`. All other
   unquoted words—including YAML 1.1 boolean words (`yes`, `no`, `on`, `off`,
   `y`, `n` in any letter case) and mixed-case `tRUE`—resolve to YAML strings.

### 3.4 Line breaks and block scalars at end of input (`YP-04`)

1. **Line breaks in scalars:** Per YAML 1.2.2 §5.4, only LF (`U+000A`), CR
   (`U+000D`), and CRLF (`U+000D U+000A`) are YAML line breaks; raw CR and CRLF
   line breaks in scalar content normalize to LF (`U+000A`), whereas `\r` and
   `\n` escapes in double-quoted scalars denote literal `U+000D` and `U+000A`.
   NEL (`U+0085`), LS (`U+2028`), and PS (`U+2029`) are ordinary non-break
   content characters in YAML 1.2.2 and MUST NOT be split or normalized as line
   breaks; under RFC 8785 §3.2.2.2 they serialize as unescaped UTF-8 bytes
   (only `"` `\"`, `\` `\\`, `\b`, `\f`, `\n`, `\r`, `\t`, and remaining control
   characters `U+0000`..`U+001F` use JSON escapes).
2. **Block scalars ending at end of input:** Under YAML 1.2.2 §8.1.1.2, reaching
   end of input (EOF) does **not** synthesize a trailing line break. A literal
   (`|`, `|+`, `|-`) or folded (`>`, `>+`, `>-`) block scalar whose final
   content line ends directly at EOF with no physical line-break byte carries no
   trailing `\n` from EOF (for example, `s: |\n  hello` with no final LF
   projects to `{"s":"hello"}`, and a keep-chomped block header followed only by
   spaces at EOF `s: |+\n   ` projects to `{"s":""}`).

### 3.5 Numbers and integer-versus-float asymmetry (`YP-05`)

1. **Core integer forms and I-JSON safe range:** Plain untagged Core integers
   match decimal `[-+]?[0-9]+` (including leading `+` and `-0`), octal
   `0o[0-7]+`, and hexadecimal `0x[0-9a-fA-F]+`. Every resolved YAML integer
   (whether untagged or `!!int`) MUST lie within the inclusive RFC 7493 §2.2
   interoperable integer range `[-(2^53 - 1), +(2^53 - 1)]`
   (`[-9007199254740991, +9007199254740991]`). Any YAML integer outside that
   range (including `±9007199254740992`, 64-bit integer extremes, `2^64`, and
   arbitrary-magnitude decimal/hex/octal integers) MUST be refused with
   `integer_outside_ijson` and MUST NOT round to a float. `-0` serializes as
   `0`.
2. **Core float forms and RFC 8785 formatting:** Plain untagged Core floats
   match `[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?` (including
   leading `+`, leading-dot `.5`, trailing-dot `1.`, scientific `1e3`, `-0.0`,
   `1.0`, `1e20`, `1e21`), `[-+]?(\.inf|\.Inf|\.INF)`, and `\.nan|\.NaN|\.NAN`.
   Non-finite float values (`±.inf`, `.nan`) and finite-syntax float literals
   whose IEEE 754 `binary64` rounding overflows to `±∞` (such as `1e9999`) MUST
   be refused with `non_finite_number`. Finite `binary64` floats serialize per
   RFC 8785 §3.2.2.3 (ECMA-262 `Number::toString`, so `-0.0` -> `0`,
   `1.0` -> `1`, `.5` -> `0.5`, `1e20` -> `100000000000000000000`,
   `1e21` -> `1e+21`).
3. **Intentional integer/float asymmetry above `2^53 - 1`:** An integral float
   literal whose `binary64` value exceeds `2^53 - 1` (such as `1e20`) is a YAML
   `!!float` and is **accepted** (`100000000000000000000`), whereas the same
   mathematical value written as a YAML `!!int` literal
   (`100000000000000000000`) is **refused** with `integer_outside_ijson`.

### 3.6 Tags and merge keys (`YP-06`)

1. **Core Schema tags and bare `!`:** Explicit YAML 1.2.2 Core Schema tags
   (`!!null`, `!!bool`, `!!int`, `!!float`, `!!str`, `!!seq`, `!!map`), whether
   written in `!!` shorthand, `%TAG`-expanded shorthand, or verbatim form
   (`!<tag:yaml.org,2002:str>`), resolve according to YAML 1.2.2 §10.3. Applying
   an explicit Core tag to a node of incompatible kind (such as `!!int []`) or
   to scalar text that does not match that Core tag's lexical production (such
   as `!!int "abc"` or `!!bool "yes"`) MUST be refused with `invalid_yaml`. The
   bare non-specific `!` tag resolves any scalar to a string (`! 42` -> `"42"`)
   and any sequence or mapping to an untagged collection.
2. **Unsupported tags:** Every local tag (`!custom`) and every global tag
   outside the seven YAML 1.2.2 Core Schema tags above (except `!!merge`, which
   is governed by rule 3)—including YAML 1.1 tags such as `!!binary`, `!!set`,
   `!!timestamp`, `!!omap` and custom URI tags such as
   `!<tag:example.org,2026:item>`—in **either mapping-key or value position**
   MUST be refused with `unsupported_tag`.
3. **Merge directives versus quoted `"<<"`:** Plain untagged `<<` as a mapping
   key, or `!!merge <<` in any scalar style, is a merge directive and MUST be
   refused under `jcs-rfc8785-v0` with `merge_key_rejected` (`!!merge` on any
   other scalar text or on a collection is `invalid_yaml`). Quoted `"<<"` or
   `'<<'` without `!!merge`, `!!str <<`, and `! <<` are ordinary string keys
   with value `"<<"` and MUST be accepted.

### 3.7 Mapping keys, code-point duplicate check, and JCS ordering (`YP-07`)

1. **String keys only:** Every resolved mapping key MUST be a string. A key that
   resolves to `null`, boolean, integer, float (including `.nan` or `±.inf`),
   sequence, or mapping MUST be refused with `non_string_key` and MUST NOT be
   implicitly converted to a string.
2. **Code-point duplicate equality without Unicode normalization:** Two string
   keys in the same mapping are duplicates if and only if their resolved Unicode
   scalar (code-point) sequences are identical, with **no** Unicode
   normalization and regardless of YAML scalar style (so plain `a` and quoted
   `"a"` are duplicates and MUST be refused with `duplicate_key`, whereas
   precomposed `"\u00e9"` `U+00E9` and decomposed `"e\u0301"` `U+0065 U+0301`
   are distinct keys).
3. **RFC 8785 member ordering:** Accepted object members MUST be sorted by
   lexicographic UTF-16 code-unit order per RFC 8785 §3.2.3 (under which
   supplementary-plane characters encoded as surrogate pairs `0xD800`..`0xDFFF`,
   such as `U+1F600`, sort before BMP characters `U+E000`..`U+FFFF`, opposite to
   UTF-8 byte order).

### 3.8 Anchors, aliases, and `max_depth = 64` (`YP-08`, `D5`)

1. **Value expansion and invalid aliases:** Anchors (`&name`) are document-local
   (a later anchor of the same name shadows an earlier completed anchor for
   subsequent aliases in the same document), and aliases (`*name`) expand by
   value to plain data before JCS serialization. An alias referencing an
   undefined anchor (`*missing`) or referencing an enclosing, not-yet-completed
   anchor (`&a [*a]`) MUST be refused with `invalid_yaml`.
2. **Fixed `max_depth = 64` on the expanded path:** `jcs-rfc8785-v0` fixes
   `max_depth = 64`. Depth counts simultaneously nested mappings and sequences
   along the expanded path:
   - A root scalar has depth `0`.
   - A root mapping or sequence (including an empty `[]` or `{}`) has depth `1`.
   - Descending from a sequence to an item, or from a mapping to either a **key**
     or a **value**, increments container depth by `1` for any child container.
   - Flow and block collection styles count equally, and Core or bare `!` tags
     add `0` depth.
   - An alias token adds `0` depth itself; the container height `H` of its
     referenced subtree counts at the alias use site (`depth_at_use_site + H <=
64`, where `H = 0` for a scalar and `H = 1 + max(H(children))` for a
     collection, with `H = 1` for an empty collection).
   - Any container nesting depth `>= 65` (whether written directly in source at
     any point in the stream or produced by alias expansion) MUST be refused
     with `too_deep`.

---

## 4. Closed refusal vocabulary, two-stage evaluation, and execution budgets (`D1`, `D3`)

### 4.1 Two evaluation stages, ordered phases, and closed refusal kinds

`jcs-rfc8785-v0` defines twelve profile refusal kinds across five ordered phases
(`input -> syntax -> limit -> structure -> resolution`) evaluated in **two
stages**: **Stage 1 (`stream`)** over the whole byte stream, followed—if and
only if Stage 1 admits a single document—by **Stage 2 (`document`)** over that
single admitted document. Compared with a single global five-phase scan across
an entire stream, **accept/refuse verdicts and accepted canonical UTF-8 bytes
and SHA-256 digests are unchanged**; only the reported diagnostic refusal kind
on mixed-violation inputs moves.

`invalid_yaml` (`syntax`) and `too_deep` (`limit`) arise in **both** stages,
and `structure` partitions stream document cardinality (Stage 1) from
single-document tag, merge, and key structure (Stage 2):

| Stage                | Phase order | Phase        | Closed refusal kinds                                                           | Scope in that stage                                                                                                           |
| -------------------- | ----------- | ------------ | ------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------- |
| Stage 1 (`stream`)   | 1           | `input`      | `invalid_utf8`                                                                 | Raw input bytes are not well-formed UTF-8 (including UTF-16 / UTF-32 BOMs)                                                    |
| Stage 1 (`stream`)   | 2           | `syntax`     | `invalid_yaml`                                                                 | Whole-stream YAML 1.2.2 grammar, strict indentation, `%YAML 1.x` major-version check, surrogate escapes, or undefined anchors |
| Stage 1 (`stream`)   | 3           | `limit`      | `too_deep`                                                                     | Direct source container nesting depth exceeds `max_depth = 64` anywhere in the stream                                         |
| Stage 1 (`stream`)   | 4           | `structure`  | `empty_stream`, `multi_document_stream`                                        | Whole-stream document cardinality (`0` documents or `>= 2` documents)                                                         |
| Stage 2 (`document`) | 2           | `syntax`     | `invalid_yaml`                                                                 | Single-document cyclic aliases (`&a [*a]`) or explicit Core / `!!merge` tag kind or lexical mismatch                          |
| Stage 2 (`document`) | 3           | `limit`      | `too_deep`                                                                     | Single-document alias-expanded container nesting depth exceeds `max_depth = 64`                                               |
| Stage 2 (`document`) | 4           | `structure`  | `unsupported_tag`, `merge_key_rejected`, `duplicate_key`                       | Single-document disallowed non-Core tag, merge directive, or duplicate mapping key                                            |
| Stage 2 (`document`) | 5           | `resolution` | `non_string_key`, `integer_outside_ijson`, `non_finite_number`, `noncharacter` | Constructed YAML value in the single admitted document lies outside the RFC 7493 / RFC 8785 JSON domain                       |

### 4.2 Precedence rule

1. **Stage 1 (`stream` — whole-stream scan and document-cardinality gate):**
   Stage 1 covers the whole stream and keeps strict phase order:
   `input` (`invalid_utf8`) -> stream `syntax` (`invalid_yaml`: grammar, strict
   indentation, `%YAML` major version, surrogate-escape validity, undefined
   anchor) -> direct `limit` (`too_deep`: direct nesting `>= 65`) -> stream
   document cardinality `structure` (`empty_stream`, `multi_document_stream`).
   When a stream violates two or more Stage 1 rules, the implementation MUST
   report the refusal kind from the earliest failing Stage 1 phase. Stage 2 runs
   **only** on the single document admitted by Stage 1; **an implementation is
   not required (and SHOULD NOT attempt) to construct value trees or expand
   aliases for any document of a refused stream**. In particular:
   - ill-formed UTF-8 (`input`) wins over malformed YAML (`syntax`);
   - Stage 1 stream `syntax` wins over direct `limit`, document count, and any
     Stage 2 violation (for example, 65 unclosed `[` brackets before EOF,
     `a: 1\na: 2\nb: [\n`, `null\n---\n[\n`, and `---\n*missing\n---\n1\n` all
     report `invalid_yaml`);
   - direct depth `>= 65` in a syntactically valid stream (`limit`) wins over
     document count (`structure`, so `---\nnull\n---\n` followed by 65 directly
     nested balanced sequences reports `too_deep` rather than
     `multi_document_stream`);
   - `empty_stream` and `multi_document_stream` (`structure`) win over any
     Stage 2 violation in any document of the stream (for example,
     `---\n9007199254740992\n---\n1\n`, `---\n1\n---\n!!int "abc"\n`, and
     `---\n1\n---\n` followed by a document whose direct nesting is `<= 64` but
     whose alias expansion would reach depth `65` all report
     `multi_document_stream`).
2. **Stage 2 (`document` — single admitted document ordering):**
   For a single document admitted by Stage 1, an implementation MUST reject any
   Stage 2 violation. It MAY report any applicable violation across distinct
   nodes. For multiple violations at the same node it MUST select the earliest
   applicable phase at that node, with any applicable kind within that phase
   permitted:
   - **Same node (`syntax -> limit -> structure -> resolution`):** `!custom 1:
"a"` violates both `unsupported_tag` (`structure`) and `non_string_key`
     (`resolution`) at the same key node and MUST report `unsupported_tag`;
     `!!int []` and `!!merge "foo": 1` fail `syntax` (`invalid_yaml`) at that
     node.
   - **Distinct nodes (no traversal mandate):** on `dup: 1\ndup: 2\nlater: &a
[*a]\n`, either `duplicate_key` (`structure`) or `invalid_yaml` (`syntax`)
     conforms; on `.nan: 1\ndup: 1\ndup: 2\n`, either `non_string_key`
     (`resolution`) or `duplicate_key` (`structure`) conforms.
3. **Operational budget stops before verdict determination:** If an
   implementation's operational execution budget (such as a scanner recursion,
   alias-expansion node cap, or input-byte cap) is exhausted before the profile
   outcome is determined, the outcome is an operational budget stop
   (`"not evaluated"`, §4.3) rather than a lower-precedence profile refusal.

### 4.3 Execution budgets versus profile refusals (`D3`)

Implementations accepting untrusted YAML SHOULD enforce defensive resource
budgets (maximum raw input bytes, materialized and expanded node counts, scalar
and key byte limits, mapping entry limits, projected output byte limits, and
timeouts), because `max_depth = 64` bounds container nesting depth rather than
total alias-expanded node count. Those operational caps are **not** part of the
`jcs-rfc8785-v0` identifier:

- `too_large` is **not** a `jcs-rfc8785-v0` refusal kind; the token `too_large`
  is reserved for an implementation's operational budget stop.
- An operational budget stop MUST fail closed and MUST NOT emit partial
  canonical bytes or a digest. If an operational budget is exhausted before a
  profile accept/refuse result is determined, the outcome is **"not evaluated"**
  against `jcs-rfc8785-v0`, never a valid digest and never a conformance match
  for a profile refusal expectation.

---

## 5. Verification boundary in Crucible

Crucible's [`schemas/yaml-jcs-rfc8785/v0/cases.json`](../../schemas/yaml-jcs-rfc8785/v0/cases.json)
stores byte-exact inputs and derived expectations with explicit section
references (`§3.1`–`§4.2`). Repository controls (`scripts/test-yaml-jcs-rfc8785-controls.py`)
verify:

- schema conformance of `contract.json` and `cases.json`;
- byte-exact length and SHA-256 of every file under `inputs/`;
- exact two-stage (`stream` / `document`) and phase membership for every refusal
  expectation, including Stage 1 and Stage 2 occurrences of `invalid_yaml` and
  `too_deep`, and complete coverage of all twelve refusal kinds and normative
  points `YP-01`..`YP-08`; and
- the RFC 8785 JCS canonicalization and SHA-256 digest of every `accept` case's
  projected JSON value using Crucible's reviewed stdlib JCS oracle
  (`scripts/rfc8785-canonicalize.py`), cross-checked against an independent
  ECMAScript witness when available.

Crucible intentionally **does not** execute a YAML parser to check the YAML
1.2.2 Core -> I-JSON stage by machine; implementations prove end-to-end
YAML-to-JCS conformance against `cases.json` and external corpora.

---

## Annex A. Known implementation error mapping (non-normative)

| `jcs-rfc8785-v0` outcome                   | Stage                | Phase        | `canondocs` (`yamljcs.Code`) | `yamlprims` (`ErrorKind` / `Type.found`)                                                                                          |
| ------------------------------------------ | -------------------- | ------------ | ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `invalid_utf8`                             | `stream`             | `input`      | `invalid_utf8`               | `InvalidUtf8`                                                                                                                     |
| `invalid_yaml`                             | `stream`, `document` | `syntax`     | `invalid_yaml`               | Stage 1: `Syntax(_)`, `UnsupportedYamlVersion`, `UnknownAnchor`; Stage 2: `RecursiveAlias`, `TagKindMismatch`, `TagValueMismatch` |
| `too_deep`                                 | `stream`, `document` | `limit`      | `too_deep`                   | `LimitExceeded(MaxDepth)` at `max_depth = 64` (Stage 1 direct; Stage 2 alias-expanded)                                            |
| `empty_stream`                             | `stream`             | `structure`  | `empty_stream`               | `Type { found: "empty_stream", .. }` (0 documents)                                                                                |
| `multi_document_stream`                    | `stream`             | `structure`  | `multi_document_stream`      | `MultipleDocuments` (or `LimitExceeded(MaxDocuments)` in single-document loader)                                                  |
| `unsupported_tag`                          | `document`           | `structure`  | `unsupported_tag`            | `UnknownTag`                                                                                                                      |
| `merge_key_rejected`                       | `document`           | `structure`  | `merge_key_rejected`         | `MergeRejected`                                                                                                                   |
| `duplicate_key`                            | `document`           | `structure`  | `duplicate_key`              | `DuplicateKey`                                                                                                                    |
| `non_string_key`                           | `document`           | `resolution` | `non_string_key`             | `Type { found: "non_string_key", .. }`, `InvalidKey`                                                                              |
| `integer_outside_ijson`                    | `document`           | `resolution` | `integer_outside_ijson`      | `IntegerOutOfRange` (outside `±(2^53 - 1)`)                                                                                       |
| `non_finite_number`                        | `document`           | `resolution` | `non_finite_number`          | `FloatOutOfRange`                                                                                                                 |
| `noncharacter`                             | `document`           | `resolution` | `noncharacter`               | `Type { found: "noncharacter", .. }`                                                                                              |
| _(operational budget stop: not evaluated)_ | _(budget)_           | _(budget)_   | `too_large`                  | `LimitExceeded(_)` (other than `MaxDepth = 64`), `OutputLimitExceeded`                                                            |

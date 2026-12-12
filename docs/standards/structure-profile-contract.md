---
title: "Structure Profile Contract"
description: "Content-free structure reports of documents, with a schema-checkable guarantee that no document content is present"
category: "standards"
status: "draft"
version: "0.0.0"
lastUpdated: "2026-12-11"
maintainer: "core-standards"
reviewers: ["architecture", "security"]
approvers: ["lead-maintainer"]
tags: ["privacy", "diagnostics", "contract"]
content_license: "CC0"
relatedDocs:
  - "docs/standards/data-sensitivity-classification.md"
  - "docs/decisions/ADR-0004-coverage-attestation-contract.md"
  - "docs/standards/sourcerender-contract.md"
audience: "implementers"
---

# Structure Profile Contract

**Proposed v0.** A structure profile describes the shape of one document
(element counts, layout and print features, resource kinds, how references
resolve) without any of its content. A person who cannot share a document
can share its profile, and anyone can check, without trusting the tool that
produced it, that the profile holds no text, URLs, names or digests from the
document.

## Wire document

Resolve `contract: structure-profile/v0` through a trusted local
[contract manifest](../../schemas/structure-profile/v0/contract.json). The
entry schema is
[structure-profile.schema.json](../../schemas/structure-profile/v0/structure-profile.schema.json).

| Member                            | Meaning                                                                                                                                                   |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `capabilities`                    | Exactly `["contract: structure-profile/v0"]`.                                                                                                             |
| `rules_profile`, `rules_revision` | The counting rules (`structure-profile-rules/v0`) and their integer revision. Producer names and versions belong in an outer receipt, not in the profile. |
| `level`                           | Disclosure level. v0 defines only `shape`.                                                                                                                |
| `count_mode`                      | `bucketed` (default): every count is a log2 class. `exact`: every count is an integer.                                                                    |
| `disclosures`                     | Empty when bucketed; exactly `["exact_counts"]` when exact.                                                                                               |
| `format`                          | The profiled format. v0 defines `web_capture` (MHTML and WebKit web archives), and `unknown` for a refusal raised before the format is identified.        |
| `outcome`                         | `profiled` with a format section, or `refused` with a `refusal`.                                                                                          |
| `refusal`                         | A closed `{kind, code}` pair. No message and no observed values.                                                                                          |

## The content-free guarantee

The guarantee is a property of the schema, so a reader can verify it:

1. Every object is closed (`additionalProperties: false`), and every key is a
   fixed property name. No map takes its keys from the document.
2. Every string value is a schema constant or enum member.
3. Every number is an integer from 0 to 2^53 - 1. Floats are not allowed.
4. No keyword that admits open text appears: no `pattern`, `format`,
   `patternProperties`, `propertyNames` or external `$ref`.

A document that validates against a schema with these properties can carry
only the schema's own vocabulary, booleans and bounded integers. The
repository controls prove the four properties by walking the schema, and
check that a mutated schema breaking any one of them is detected.

A producer conforms only if its output validates. Producers should also run
a synthetic canary set: documents seeded with marker text, URLs, hosts and
paths. No marker may appear in any profile, and a refusal must not echo
parser text, which can quote the input.

## What a profile still reveals

A profile is not nothing, and a producer must say so to the person sharing
it:

- Counts reveal quantities: rows in a table, list items, words. A count of
  table rows in a results page can reveal how many results there are.
- The combination of tags and CSS features can identify the template or
  vendor that produced a page.
- Exact counts reveal more than classes. Bucketed is the default, and exact
  counts are recorded in `disclosures`.
- Byte sizes are always size classes, in both modes, because exact sizes
  fingerprint a document.

## Counting rules: `structure-profile-rules/v0`, revision 0

### Count classes

In bucketed mode every count is one of: `0`, `1`, then `2^k_(2^(k+1)-1)` for
k = 1 to 19 (`2_3`, `4_7`, ... `524288_1048575`), then `ge_1048576`.
Size classes are `0`, `lt_1kib`, `lt_64kib`, `lt_1mib`, `lt_16mib`,
`ge_16mib`.

### `web_capture` section

- `container`: `mhtml` or `webarchive`.
- `tags`: start tags in the main document, for the fixed element list in the
  schema. Other elements count in `document.other_tags`; names containing a
  hyphen count in `document.custom_elements`.
- `css`: occurrences of each listed CSS feature in inline `style`
  attributes, `style` elements and CSS resources. These features commonly
  print differently from how they display: fixed and sticky positioning,
  clip and scroll containers, viewport heights, print media rules, `@page`,
  page breaks, flex and grid.
- `resources`: archive resources by MIME family (`html`, `css`, `script`,
  `image_raster`, `image_svg`, `font`, `json`, `xml`, `text`, `media`,
  `other`). A media type outside the list counts as `other`, so it never
  appears in the profile.
- `references`: fetch references found statically in HTML, CSS and SVG, by
  resolution: `archive`, `data`, `external`, `file`, `inert` (schemes that
  never fetch), `missing_cid`, `unresolved`. Script-built URLs are not
  visible statically.
- `attributes`: a fixed list of loading, visibility and interactivity
  attributes (`data_src`, `loading`, `srcset`, `hidden`, `aria_hidden`,
  `on_handlers` for any `on*` attribute, and others in the schema).
- `document`: `scripts`, `inline_scripts`, `html_subdocuments`,
  `subframe_documents`, `resources`, `visible_words`, `max_tag_depth`,
  `other_tags`, `custom_elements`.
- `sizes`: size classes, all measured after transfer decoding (for
  example base64 or quoted-printable parts in MHTML), never the container
  file length:
  - `main_document`: the decoded bytes of the main document.
  - `stylesheets`: the UTF-8 length of all stylesheet text (`style`
    attributes and `style` elements of the main document, and CSS
    resources), joined with one line feed between parts.
  - `total`: the decoded bytes of the main document plus every archive
    resource, including resources of nested frame archives.
- `offline_complete`: true when no fetch reference is `external`, `file`,
  `missing_cid` or `unresolved`.

### Consistency rules

The controls check rules that a schema cannot state. In bucketed mode,
comparisons use class order.

- `inline_scripts` and `tags.script` are each at most `scripts`.
- `subframe_documents` is at most `html_subdocuments`, and
  `html_subdocuments` equals `resources.html`.
- In exact mode `document.resources` is the sum of `resources`; in bucketed
  mode its class is at least the largest family class.
- `offline_complete` is true exactly when the four unresolved reference
  counts are all zero.

### Refusals

| kind             | codes                                                                                          |
| ---------------- | ---------------------------------------------------------------------------------------------- |
| `malformed`      | `empty_input`, `unreadable_container`, `missing_root_document`                                 |
| `limit_exceeded` | `max_input_bytes`, `max_resources`, `max_resource_bytes`, `max_total_bytes`, `max_frame_depth` |
| `unsupported`    | `non_html_root`, `unsupported_container`                                                       |
| `encrypted`      | `encrypted_container`                                                                          |

A producer that accepts several formats can refuse before it knows which
format it has. It then sets `format` to `unknown`, which is valid only with
`outcome: refused` and one of the codes that can arise before
identification: `empty_input`, `encrypted_container`, `max_input_bytes`,
`unreadable_container` or `unsupported_container`. A producer must not
guess a format it has not identified.

### Determinism

The same input, rules revision and count mode give the same profile. The
profile holds no clock reading and no random value; a caller that needs a
timestamp records it outside the profile.

## Reserved for later revisions

- Levels `skeleton` (a renderable replica with text replaced per character
  class, images replaced by same-size fills, and names and URLs renamed to
  ordinals) and `source`.
- Formats `pdf`, `ooxml` and `image`.

Each needs its own rules revision, examples and rejects before it is added.

## Composition with other contracts

- A profile can be the subject of a
  [coverage attestation](../../schemas/coverage-attestation/v0/README.md) or travel as
  evidence beside a [SourceRender](sourcerender-contract.md) review.
- Under [data sensitivity classification](data-sensitivity-classification.md),
  a `shape` profile carries no document content; whether its counts are
  acceptable to share remains the sharer's decision.

## Security considerations

Producers read untrusted documents. They must bound input size, resource
count and nesting, and refuse with a closed code rather than echo parser
messages. The profile format cannot carry content, but a producer can still
leak through side channels outside the profile (logs, file names, timing);
those are the producer's responsibility.

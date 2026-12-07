---
title: "Historical Manifest List Format (HISTORICAL-MANIFESTS.v1.ndjson)"
description: "Normative byte format, pin-mapping evidence, closed exclusion reasons, substitution defenses, worked example, and golden fixture for PDR-0008 §2.13"
date: "2026-12-07"
last_updated: "2026-12-07"
status: "accepted"
---

# Historical Manifest List Format (`HISTORICAL-MANIFESTS.v1.ndjson`)

Normative appendix to [PDR-0008 §2.13](../decisions/PDR-0008-release-public-identity-in-tree.md).

## 1. Purpose and Asset Naming

Releases published before a repository adopts its SLH-DSA-SHA2-128s (`minisign2`)
pin carry only an Ed25519 signature (`.minisig`), and immutable releases cannot
be modified retroactively. When a repository that publishes minisign-signed
manifests adopts dual signing, it publishes one signed historical manifest list
as an asset of the adopting release:

- **Asset filename:** `HISTORICAL-MANIFESTS.v1.ndjson` (fixed estate-wide)
- **Signatures:** `HISTORICAL-MANIFESTS.v1.ndjson.minisig` (Ed25519) and
  `HISTORICAL-MANIFESTS.v1.ndjson.minisig2` (SLH-DSA-SHA2-128s), both signed by
  the adopting release's current keys

The `v1` segment in the filename is the **format version**, not a sequence
number. A `v1` record names only Ed25519 historical pins (`Ed`/`ED` blobs via
`ed25519_pin_fingerprint`). If a repository later performs another key
transition covering releases signed under another key type, it publishes a new
list using the format version current at that time on that later adopting
release. Multiple lists for the same repository are distinguished by the
header's `adoption_tag` and `adoption_commit`; an older list remains immutable
on its original adopting release and is never replaced.

## 2. Byte-Level Deterministic Format

The unsigned bytes of `HISTORICAL-MANIFESTS.v1.ndjson` MUST be reproducible
byte-for-byte from public inputs alone:

1. **Encoding:** UTF-8 without a byte order mark (BOM).
2. **Line endings:** Unix LF (`0x0A`) after every line, including a single
   trailing LF at end of file. CR (`0x0D`) is forbidden. No blank lines.
3. **Framing:** Newline-delimited JSON (NDJSON) — exactly one JSON object per
   line.
4. **Compact JSON:** No optional whitespace (no spaces after `:` or `,`).
5. **Deterministic string escaping:** Escape only characters required by RFC
   8259 (`\"`, `\\`, and control characters `U+0000`–`U+001F` using standard
   short escapes `\b`, `\f`, `\n`, `\r`, `\t` or lowercase `\uXXXX`). Do not
   escape `/`. Emit printable non-ASCII UTF-8 bytes directly.
6. **No duplicate keys or extra fields:** Every object contains only the exact
   fields specified in §3, in the exact order listed.
7. **No wall-clock fields:** Timestamps of generation or signing are forbidden.
8. **Record order:**
   - Line 1 MUST be the single `header` record.
   - Lines `2..(record_count + 1)` MUST be `manifest` records sorted in
     **case-sensitive UTF-8 bytewise lexicographical order** by `(tag, manifest)`
     (raw byte comparison of `tag`, then raw byte comparison of `manifest`, so
     `"SHA256SUMS"` precedes `"SHA512SUMS"` for each tag).
   - No duplicate `(tag, manifest)` pairs.
   - Every covered historical tag MUST appear with **both** expected manifest
     names (`"SHA256SUMS"` and `"SHA512SUMS"`), even when one or both are
     excluded.

## 3. Record Shapes (Fixed Field Order)

### 3.1 Header Record (Line 1)

Exact field order:

| Position | Field                  | Type    | Constraints                                                                                                                     |
| -------- | ---------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------- |
| 1        | `record_type`          | string  | Literal `"header"`                                                                                                              |
| 2        | `format_version`       | integer | Literal `1`                                                                                                                     |
| 3        | `repository`           | string  | Canonical `<owner>/<repo>` identifier (non-empty)                                                                               |
| 4        | `adoption_tag`         | string  | Exact Git tag name of the adopting release (non-empty)                                                                          |
| 5        | `adoption_commit`      | string  | 40 lowercase hex Git commit SHA-1 tagged by `adoption_tag`                                                                      |
| 6        | `prereleases_included` | boolean | Frozen inventory rule: `true` if prereleases before `adoption_tag` are covered, else `false`                                    |
| 7        | `inputs_evidence_ref`  | string  | Public permanent `https://` URI identifying the frozen release inventory and withdrawal/supersession status as of adoption (§5) |
| 8        | `pin_mapping`          | array   | Ordered list of historical Ed25519 pin entries (§3.2)                                                                           |
| 9        | `record_count`         | integer | Exact count of `manifest` records following the header (even, `>= 2` when any tag is covered)                                   |

### 3.2 `pin_mapping` Entry Object

Each element of `header.pin_mapping` identifies one Ed25519 minisign public pin
committed in `adoption_commit` (current or retired per PDR-0008 §2.8) and the
exact list of covered historical tags assigned to that pin.

- `tags` MUST be a non-empty array of distinct historical tag strings sorted in
  **case-sensitive UTF-8 bytewise order**.
- Across all `pin_mapping` entries, `tags` sets MUST be **pairwise disjoint**
  (no tag may be assigned to more than one pin).
- Every tag named in `pin_mapping` MUST appear in the file's `manifest` records
  (no dangling tags).
- Every tag with an applicable historical Ed25519 pin under the repository's
  documented pin ranges (including tags whose manifests are both excluded, such
  as withdrawn or superseded releases) MUST appear in that pin's
  `pin_mapping[].tags` entry; a covered tag is omitted from `pin_mapping` only
  when it predated minisign signing altogether and had no applicable Ed25519 pin
  (as recorded in the frozen inputs).
- Every tag with at least one `included` manifest MUST appear in exactly one
  `pin_mapping` entry, and its `ed25519_pin_fingerprint` MUST equal that entry's
  `pin_fingerprint`.
- `pin_mapping` entries MUST be sorted in case-sensitive UTF-8 bytewise order by
  `(tags[0], pin_path, pin_fingerprint)` with no duplicate `pin_path` entries.

Exact field order:

| Position | Field             | Type     | Constraints                                                                                 |
| -------- | ----------------- | -------- | ------------------------------------------------------------------------------------------- |
| 1        | `pin_fingerprint` | string   | 64 lowercase hex (`minisign-public-blob-sha256-v1` over the decoded 42-byte `Ed`/`ED` blob) |
| 2        | `pin_path`        | string   | Repository-relative POSIX path in `adoption_commit` (no leading `/`, no `..`)               |
| 3        | `tags`            | string[] | Non-empty, strictly bytewise-sorted list of covered historical tags assigned to this pin    |

### 3.3 Included Manifest Record (`disposition: "included"`)

Emitted only when the raw published manifest bytes exist, match any archived
operator-side staged copy, and pass Ed25519 signature verification against the
single applicable pin for `tag`.

Exact field order:

| Position | Field                     | Type   | Constraints                                                                                               |
| -------- | ------------------------- | ------ | --------------------------------------------------------------------------------------------------------- |
| 1        | `record_type`             | string | Literal `"manifest"`                                                                                      |
| 2        | `tag`                     | string | Exact historical Git tag name                                                                             |
| 3        | `manifest`                | string | `"SHA256SUMS"` or `"SHA512SUMS"`                                                                          |
| 4        | `disposition`             | string | Literal `"included"`                                                                                      |
| 5        | `sha256`                  | string | 64 lowercase hex SHA-256 of the raw published manifest bytes                                              |
| 6        | `ed25519_pin_fingerprint` | string | 64 lowercase hex equal to the `pin_fingerprint` of the unique `header.pin_mapping` entry containing `tag` |

Included records MUST NOT carry `reason` or `evidence_ref`.

### 3.4 Excluded Manifest Record (`disposition: "excluded"`)

Emitted when a release is withdrawn or superseded, or when a manifest or its
signature is absent, invalid, or mismatched. Excluded records MUST NOT carry
`sha256` or `ed25519_pin_fingerprint` so that a digest search against the file
never matches an excluded or withdrawn manifest.

Exact field order:

| Position | Field          | Type           | Constraints                                                                                                            |
| -------- | -------------- | -------------- | ---------------------------------------------------------------------------------------------------------------------- |
| 1        | `record_type`  | string         | Literal `"manifest"`                                                                                                   |
| 2        | `tag`          | string         | Exact historical Git tag name                                                                                          |
| 3        | `manifest`     | string         | `"SHA256SUMS"` or `"SHA512SUMS"`                                                                                       |
| 4        | `disposition`  | string         | Literal `"excluded"`                                                                                                   |
| 5        | `reason`       | string         | Closed enum value from §4                                                                                              |
| 6        | `evidence_ref` | string or null | Public permanent `https://` URI; MUST be non-null for `release_withdrawn`, `release_superseded`, and `staged_mismatch` |

## 4. Closed Exclusion Reason Vocabulary

`reason` MUST be one of the following six literals (free text is forbidden):

| Reason               | Scope         | Meaning                                                                                                                                                                   | `evidence_ref` requirement                                                              |
| -------------------- | ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| `release_withdrawn`  | Release-level | Release was withdrawn or revoked; neither manifest is attested                                                                                                            | Required public permanent `https://` URI (advisory, release notice, or committed doc)   |
| `release_superseded` | Release-level | Release was explicitly declared superseded and should not be relied on (a newer version existing is not supersession; requires an explicit public supersession statement) | Required public permanent `https://` URI pointing to that public supersession statement |
| `manifest_absent`    | Manifest      | Expected manifest asset (`SHA256SUMS` or `SHA512SUMS`) was not published on that release                                                                                  | Public release tag URI or `null`                                                        |
| `signature_absent`   | Manifest      | Published manifest existed, but its `.minisig` signature asset was not published                                                                                          | Public release tag URI or `null`                                                        |
| `signature_invalid`  | Manifest      | Published `.minisig` failed Ed25519 verification against the single applicable pin for that tag                                                                           | Public release tag URI or `null`                                                        |
| `staged_mismatch`    | Manifest      | Published manifest bytes did not match the operator's archived staged copy                                                                                                | Required public permanent `https://` URI (notice asset published with adoption)         |

**Release-level sibling rule:** Whenever either `SHA256SUMS` or `SHA512SUMS` for
a tag carries a release-level exclusion (`release_withdrawn` or
`release_superseded`), the sibling manifest for that tag MUST also be
`disposition: "excluded"` with the **exact same** `reason`. A withdrawn or
superseded release never leaves an `included` sibling.

**Deterministic exclusion precedence and nullable `evidence_ref` rule:** Given
one frozen inventory, rebuilders MUST resolve multiple conditions and nullable
evidence references deterministically so the unsigned bytes are unique:

1. **Precedence (first match wins):**
   - Release-level: `release_withdrawn` takes precedence over
     `release_superseded` (both siblings receive the winning release-level
     reason and its selected public `evidence_ref` from the frozen inputs).
   - Manifest-level (applied only when the release is neither withdrawn nor
     superseded): `manifest_absent` > `staged_mismatch` > `signature_absent` >
     `signature_invalid`.
2. **Nullable `evidence_ref` (`manifest_absent`, `signature_absent`,
   `signature_invalid`):** Emit the public release tag URI
   (`https://<host>/<owner>/<repo>/releases/tag/<tag>`) whenever the release
   page exists on the forge; emit `null` only when no public release page or
   separate public evidence URI exists (any explicit selection or non-default
   URI is recorded in the frozen inputs at `inputs_evidence_ref`).

**Failure-kind rule:** A network, rate-limit, timeout, or transient fetch error
MUST block or retry generation. It is NEVER recorded as `manifest_absent`,
`signature_absent`, or `signature_invalid`.

## 5. Frozen Inputs, Pin Selection, and Evidence

1. **Frozen inventory and public permanence:** The eligible release inventory
   (all releases before `adoption_tag`, filtered by `prereleases_included`) and
   each release's withdrawal/supersession status are frozen as of adoption.
   `header.inputs_evidence_ref` points to the public, immutable artifact
   recording those frozen inputs — specifically a commit-pinned URL (referencing
   `adoption_commit` or an earlier commit), an immutable release tag/asset URL
   on the adopting release, or a published security advisory URI. If a
   withdrawal or supersession decision existed only in private discussion, or if
   a withdrawn release was deleted from the forge, publish a public permanent
   notice with the adopting release and reference it from `inputs_evidence_ref`
   and the affected records' `evidence_ref`. Rebuilders verify inventory
   completeness against the public release list and `inputs_evidence_ref` so
   omitting an entire historical tag cannot go undetected.
2. **Pin selection and mapping evidence:** Each historical tag maps to **at most
   one** Ed25519 pin — never a list of candidate keys tried in sequence
   (PDR-0008 §2.8).
   - Every `pin_path` in `header.pin_mapping` MUST exist in `adoption_commit`,
     and its `pin_fingerprint` MUST equal the `minisign-public-blob-sha256-v1`
     digest computed by the designated checker from that exact committed blob.
   - For tags that already adopted PDR-0008, the assigned pin MUST match the
     Ed25519 pin committed in that historical tag's own commit object.
   - For tags that predate PDR-0008, the assigned pin comes from the retired or
     current key range recorded in `docs/security/README.md` at
     `adoption_commit`.
   - Both `SHA256SUMS` and `SHA512SUMS` for the same tag, when included, MUST
     record the same `ed25519_pin_fingerprint`, equal to the unique
     `header.pin_mapping` entry containing that tag.
3. **URI syntax and public-surface hygiene:** Every `inputs_evidence_ref` and
   non-null `evidence_ref` MUST be a valid `https://` URI with a non-empty host
   (no userinfo, no whitespace or control characters) and a non-empty resource
   path pointing to a public, permanent location. Never reference private
   repositories, internal task IDs, private chat channels, or local filesystem
   paths.

## 6. Generation, Rebuild, and Verification Boundaries

1. **Release tooling (at adoption):** Builds the unsigned bytes of
   `HISTORICAL-MANIFESTS.v1.ndjson`, rebuilds them independently from the
   frozen public inputs and asserts byte equality, signs the file with both
   current keys (`.minisig` and `.minisig2`), verifies both signatures against
   the adoption commit's pins, and stages/publishes all three assets with the
   adopting release.
2. **Runtime verifiers:** Existing release verification rules are unchanged.
   Runtime enforcement of `HISTORICAL-MANIFESTS.v1.ndjson` belongs only on an
   explicit historical-verification path, if one is ever offered.
3. **Manual verification without custom tools:**
   1. Obtain the adopting release's `minisign2` public pin and verify its
      fingerprint against an independently trusted channel.
   2. Verify the list signature with minisign `2.0.0` or newer:
      ```bash
      minisign -Vm HISTORICAL-MANIFESTS.v1.ndjson -p <repo>-minisign2.pub -x HISTORICAL-MANIFESTS.v1.ndjson.minisig2
      ```
   3. Confirm line 1's `repository`, `adoption_tag`, and `adoption_commit`
      match the expected repository, adopting release tag, and resolved commit
      of that tag.
   4. Compute the SHA-256 of the historical `SHA256SUMS` or `SHA512SUMS` file
      and locate it in the `"sha256"` field with a plain text search (for
      example `grep`, matching `"sha256":"<64-hex-digest>"` so a bare 64-hex
      search cannot match `ed25519_pin_fingerprint` on the same line):
      ```bash
      sha256sum SHA256SUMS
      grep -F '"sha256":"<64-hex-digest>"' HISTORICAL-MANIFESTS.v1.ndjson
      ```
   5. Confirm the matched line has `"disposition":"included"`, carries the
      computed digest in `"sha256"` specifically, and matches the expected
      `tag` and `manifest` name, and check current withdrawal notices
      separately.
4. **No overclaim:** A match proves that the historical manifest bytes are the
   exact bytes published by the repository as attested under the `minisign2`
   key at adoption. It does **not** re-verify the underlying release assets,
   does **not** extend to Git tags or source archives, does **not** endorse a
   withdrawn or superseded release, and does **not** substitute for checking
   current withdrawal notices.

## 7. Substitution and Integrity Defenses

Verifiers checking `HISTORICAL-MANIFESTS.v1.ndjson` MUST reject the file unless
all of the following hold:

| Threat                         | Defense                                                                                                                                                                                                                                                                                                        |
| ------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| List from another repository   | Verify `.minisig2` against this repository's committed `minisign2` pin AND require `header.repository` to match exactly.                                                                                                                                                                                       |
| List from another adoption tag | Require `header.adoption_tag` and `header.adoption_commit` to match the adopting release under verification.                                                                                                                                                                                                   |
| Record moved between tags      | Every `manifest` line binds `(tag, manifest, disposition, sha256, ed25519_pin_fingerprint)`; match `(tag, manifest, sha256)` together.                                                                                                                                                                         |
| Truncated or reordered list    | `.minisig2` covers the whole file; verify `header.record_count` equals the exact count of `manifest` lines, every covered tag has both `SHA256SUMS` and `SHA512SUMS`, lines are strictly sorted bytewise by `(tag, manifest)`, and rebuilders check tag-set completeness against `header.inputs_evidence_ref`. |
| Excluded digest leak           | Reject any `excluded` record carrying `sha256` or `ed25519_pin_fingerprint`, any `reason` outside §4, or any `release_withdrawn`/`release_superseded` tag with an `included` sibling.                                                                                                                          |
| Undeclared or mismatched pin   | Reject any `included` record whose `tag` is absent from `header.pin_mapping`, whose `ed25519_pin_fingerprint` does not match its assigned `pin_mapping` entry, or any overlapping/dangling `pin_mapping` tags.                                                                                                 |

## 8. Worked Example and Golden Fixture

The byte-exact golden fixture lives at
[`config/release/examples/historical-manifests-v1.golden.ndjson`](../../config/release/examples/historical-manifests-v1.golden.ndjson)
(protected under [PDR-0013](../decisions/PDR-0013-byte-exact-repository-data.md)
and verified by `scripts/test-historical-manifest-list.py`).

Scenario (`example-org/example-tool`, adopting dual signing at `v0.3.0`,
`adoption_commit`: `1111111111111111111111111111111111111111`,
`prereleases_included: false`,
`inputs_evidence_ref`: `https://github.com/example-org/example-tool/blob/1111111111111111111111111111111111111111/docs/security/README.md`):

- **Pin rotation:** `docs/security/example-tool-minisign-retired-1.pub`
  (public-blob SHA-256 `5261868e829ad8abfc9aef73f84ad209a1c14c7f3c8a0285ddfe17a59cce743d`)
  covers `["v0.1.0", "v0.1.1"]`; `docs/security/example-tool-minisign.pub`
  (public-blob SHA-256 `62a1e40a9f5df193b8069d13e41e50b6ed78a7793650d5ce8ebd0773aec71ccb`)
  covers `["v0.2.0"]`.
- **`v0.1.0` (included with missing sibling):** `SHA256SUMS` verified under the
  retired pin (SHA-256 `4d68d6c80c1471a1cd807c206e0c97f79c4d3c47e1989bf14a9ad1ee6534478e`);
  `SHA512SUMS` was not published (`manifest_absent`).
- **`v0.1.1` (excluded — withdrawn):** Both `SHA256SUMS` and `SHA512SUMS` are
  excluded with `reason: "release_withdrawn"` and the public advisory URL; no
  digest appears on either record.
- **`v0.2.0` (included — both manifests):** Both `SHA256SUMS` (SHA-256
  `3ca82795006aecdab06a8bd0d30650f29e1f45a23ed26f21a02d8ef81b9cf8c4`) and
  `SHA512SUMS` (SHA-256
  `db38f0be64452ef573f6098203d94d1f658996f3ee4014d615033c0c97cc4483`) verified
  under the current Ed25519 pin.

Exact bytes (7 lines, UTF-8, LF-terminated, no optional whitespace):

```ndjson
{"record_type":"header","format_version":1,"repository":"example-org/example-tool","adoption_tag":"v0.3.0","adoption_commit":"1111111111111111111111111111111111111111","prereleases_included":false,"inputs_evidence_ref":"https://github.com/example-org/example-tool/blob/1111111111111111111111111111111111111111/docs/security/README.md","pin_mapping":[{"pin_fingerprint":"5261868e829ad8abfc9aef73f84ad209a1c14c7f3c8a0285ddfe17a59cce743d","pin_path":"docs/security/example-tool-minisign-retired-1.pub","tags":["v0.1.0","v0.1.1"]},{"pin_fingerprint":"62a1e40a9f5df193b8069d13e41e50b6ed78a7793650d5ce8ebd0773aec71ccb","pin_path":"docs/security/example-tool-minisign.pub","tags":["v0.2.0"]}],"record_count":6}
{"record_type":"manifest","tag":"v0.1.0","manifest":"SHA256SUMS","disposition":"included","sha256":"4d68d6c80c1471a1cd807c206e0c97f79c4d3c47e1989bf14a9ad1ee6534478e","ed25519_pin_fingerprint":"5261868e829ad8abfc9aef73f84ad209a1c14c7f3c8a0285ddfe17a59cce743d"}
{"record_type":"manifest","tag":"v0.1.0","manifest":"SHA512SUMS","disposition":"excluded","reason":"manifest_absent","evidence_ref":"https://github.com/example-org/example-tool/releases/tag/v0.1.0"}
{"record_type":"manifest","tag":"v0.1.1","manifest":"SHA256SUMS","disposition":"excluded","reason":"release_withdrawn","evidence_ref":"https://github.com/example-org/example-tool/security/advisories/GHSA-0000-0000-0001"}
{"record_type":"manifest","tag":"v0.1.1","manifest":"SHA512SUMS","disposition":"excluded","reason":"release_withdrawn","evidence_ref":"https://github.com/example-org/example-tool/security/advisories/GHSA-0000-0000-0001"}
{"record_type":"manifest","tag":"v0.2.0","manifest":"SHA256SUMS","disposition":"included","sha256":"3ca82795006aecdab06a8bd0d30650f29e1f45a23ed26f21a02d8ef81b9cf8c4","ed25519_pin_fingerprint":"62a1e40a9f5df193b8069d13e41e50b6ed78a7793650d5ce8ebd0773aec71ccb"}
{"record_type":"manifest","tag":"v0.2.0","manifest":"SHA512SUMS","disposition":"included","sha256":"db38f0be64452ef573f6098203d94d1f658996f3ee4014d615033c0c97cc4483","ed25519_pin_fingerprint":"62a1e40a9f5df193b8069d13e41e50b6ed78a7793650d5ce8ebd0773aec71ccb"}
```

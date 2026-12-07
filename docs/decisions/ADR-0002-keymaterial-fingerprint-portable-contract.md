---
id: "ADR-0002"
title: "Key-Material Fingerprint Contract as a Portable Schema"
status: "proposed"
date: "2026-06-09"
last_updated: "2026-12-07"
scope: "Crucible foundation / key-material interchange contracts"
tags:
  - "schemas"
  - "key-material"
  - "fingerprint"
  - "interchange-contract"
relates-to:
  - "crucible ADR-0001 (schema/config versioning — the promotion gate)"
  - "crucible PDR-0008 (committed release public identity, anchor contract, and minisign key-algorithm discriminator)"
---

# ADR-0002: Key-Material Fingerprint Contract as a Portable Schema

## Status

**Proposed.** Draft architectural position recorded in crucible's decision lane;
not yet accepted. Operative release-anchor controls are enforced through
accepted [PDR-0008](PDR-0008-release-public-identity-in-tree.md); no
`schemas/keymaterial/` files are published in this repository yet, and the
producing checker's versioned `fingerprint-record.v0.schema.json` and decision
records remain the executable record contract pending graduation.

## Context

A key-material scanning tool emits a schema-backed **fingerprint record** — one
record per detected, in-scope key artifact — carrying public fingerprints and
metadata only (never secret or identifying material). The record is a _product
surface_: it is committed to repositories, diffed in CI, and consumed downstream.
Its field-level contract currently lives inside the producing tool's own
repository, versioned at `v0`, with pinned copies vendored by adopting
consumers.

The record has separate consumers that project and verify committed trust
anchors over these records. Maintaining independent, uncoordinated copies of a
closed, security-relevant `fingerprint_scheme` vocabulary (such as
`minisign-public-blob-sha256-v1` and `ssh-rfc4253-public-blob-sha256-v1`, plus
the intentionally excluded weak `minisign-key-id-v1` form) or key-algorithm
discriminators is a drift hazard. With minisign `2.0.0` introducing
SLH-DSA-SHA2-128s (FIPS 205) public keys (`SL` 2-byte algorithm prefix) using
the same 42-byte decoded public-blob layout as Ed25519 (`Ed`/`ED` prefix), the
record contract must also distinguish the two key algorithms without breaking
verification of pre-existing Ed25519-only anchor files.

crucible serves as the shared foundation for schemas, standards, and
configuration that flow downstream to adopting repositories (ADR-0001), with
established schema domains (`foundation`, `agentic`, `classifiers`, `ailink`), a
published `$id` convention
(`https://schemas.3leaps.dev/{domain}/v{ver}/{name}.schema.json`), and a defined
`v0` → `v1.0.0` promotion process (ADR-0001). The questions are how the
fingerprint contract and its minisign key-algorithm discriminator are defined,
and when the schema artifacts graduate into crucible.

## Decision

### 1. Promote the _contract_, not the _tooling_

Establish crucible as the prospective canonical home for the **key-material
fingerprint contract** under schema domain **`keymaterial`**, separating the
cross-cutting _interchange contract_ (graduates up to crucible) from _tool
invocation / engine behavior_ (stays with the producing tool).

| Artifact                                                                                | Target Home                         | Rationale                                                                                      |
| --------------------------------------------------------------------------------------- | ----------------------------------- | ---------------------------------------------------------------------------------------------- |
| `fingerprint-record` schema                                                             | **crucible** `schemas/keymaterial/` | Interchange contract; outlives any single tool that emits it; has multiple consumers.          |
| `fingerprint_scheme` **registry** and key-algorithm discriminator semantics             | **crucible**                        | Single specification shared by producer and consumers; eliminates duplicated-vocabulary drift. |
| Normative contract core (fields, closed enums, safe-output invariants, versioning gate) | **crucible**, graduated             | The portable spec travels with the schema.                                                     |
| Producer implementation notes (detector behavior, which commands emit the record)       | **producing tool**                  | Tool-specific realization, not contract.                                                       |
| Tool-invocation config schemas (include/exclude, path mode)                             | **producing tool**                  | Configure one tool's invocation; no external consumer.                                         |
| Engine behavior policy (filesystem walk / symlink policy)                               | **producing tool**                  | Inherits the shared baseline; the reusable floor is upstream, the tool's extension is local.   |

**Principle: contracts and registries go up; tool config and engine behavior stay
down.** The producing tool remains the reference _producer_; crucible owns the
cross-repository agreement.

### 2. Minisign public-blob scheme and `key_algorithm` discriminator

Both Ed25519 and SLH-DSA-SHA2-128s (FIPS 205) minisign public keys decode to a
42-byte public blob (`alg[2] || key_id[8] || pubkey[32]`). Rather than
registering a second `fingerprint_scheme` or a separate `kind: "minisign2"`,
both use the single trust-anchor record tuple below (normatively required for
release anchors by [PDR-0008 §2.2](PDR-0008-release-public-identity-in-tree.md)):

```json
{
  "kind": "minisign",
  "algorithm": "sha256",
  "fingerprint_scheme": "minisign-public-blob-sha256-v1",
  "key_algorithm": "ed25519"
}
```

(`key_algorithm` is closed to `"ed25519"` and `"slh-dsa-sha2-128s"`.)

1. **Scheme bytes.** `minisign-public-blob-sha256-v1` is the lowercase 64-hex
   SHA-256 over the exact 42 decoded public-blob bytes (`alg[2] || key_id[8] ||
pubkey[32]`). Comment lines, base64 encoding, and other file bytes are
   excluded, and `Ed` is never normalized to `ED` before hashing. `algorithm:
"sha256"` describes fingerprint derivation; `key_algorithm` describes the
   minisign key algorithm. `minisign-key-id-v1` remains ineligible for trust
   anchors.
2. **Writer requirement.** New checker output MUST emit `key_algorithm` on
   every `kind: "minisign"` record (`"ed25519"` for `Ed`/`ED` blobs;
   `"slh-dsa-sha2-128s"` for `SL` blobs).
3. **Legacy-reader compatibility and semantic blob check.** Existing and
   historical `expected-fingerprints.ndjson` files omit `key_algorithm`. Because
   JSON Schema validation alone cannot inspect external `.pub` blob bytes, the
   contract separates current-output schema validation from legacy-input
   verification in the designated checker:
   - `Ed` or `ED` blob with `key_algorithm: "ed25519"` → accept.
   - `Ed` or `ED` blob with `key_algorithm` absent → accept under legacy-input
     compatibility (upgrading the checker does not force Ed25519-only
     repositories to regenerate existing anchors, and historical tags continue
     to verify).
   - `SL` blob with `key_algorithm: "slh-dsa-sha2-128s"` → accept.
   - `SL` blob with `key_algorithm` absent or `"ed25519"`, `Ed`/`ED` blob with
     `key_algorithm: "slh-dsa-sha2-128s"`, or any unsupported blob prefix or
     discriminator → reject.
     Neither an absent field, a filename (`minisign2.pub`), an anchor label
     (`minisign2`), nor a digest alone establishes Ed25519 without validating the
     supplied public blob bytes.
4. **Reverse compatibility on refresh.** Pre-change copies of
   `fingerprint-record.v0.schema.json` enforce `additionalProperties: false`,
   so checkers older than the `key_algorithm`-capable release reject records
   that include `key_algorithm`. Any repository that refreshes its anchors into
   the `key_algorithm` form MUST update its pinned checker minimum, its CI
   checker digest pin, and its vendored `fingerprint-record.v0.schema.json`
   copy in the same change.

### 3. Deferred schema-publication sequencing

No `schemas/keymaterial/` schema files are published in crucible today. While
`schemas.3leaps.dev` cross-repository `$ref` hosting remains undeployed and the
dual-minisign `v0` record extension is being exercised in the producing checker
and adopting release tooling:

- **Current state (`v0` in producing tool, vendored by consumers):** The
  producing checker's `fingerprint-record.v0.schema.json` and decision records
  remain the executable `v0` schema surface, implementing §2 above. Adopting
  repositories vendor a pinned copy of that schema refreshed alongside their
  pinned checker minimum.
- **Deferred Phase 1 (`schemas/keymaterial/v0/`):** Publish the standalone
  scheme/discriminator registry schema in crucible once cross-repository
  resolution or vendoring conventions are settled:
  `schemas/keymaterial/v0/fingerprint-scheme.schema.json` (prospective `$id`:
  `https://schemas.3leaps.dev/keymaterial/v0/fingerprint-scheme.schema.json`).
- **Deferred Phase 2 (`schemas/keymaterial/v1.0.0/` at the ADR-0001 gate):**
  Once proven end-to-end across dual-minisign consumers, graduate the full
  record schema and normative core to
  `schemas/keymaterial/v1.0.0/fingerprint-record.schema.json` (prospective
  `$id`:
  `https://schemas.3leaps.dev/keymaterial/v1.0.0/fingerprint-record.schema.json`),
  following ADR-0001's promotion process.

## Rationale

- **One blob hash scheme, explicit key-algorithm discriminator.** SHA-256 over
  the 42-byte decoded minisign public blob is already well-defined for both
  `Ed`/`ED` and `SL` blobs. Keeping `minisign-public-blob-sha256-v1` and
  `kind: "minisign"` while adding `key_algorithm` prevents cross-algorithm
  substitution in path-free NDJSON anchor files without breaking historical
  Ed25519 anchor verification.
- **Accurate publication status avoids phantom `$ref` targets.** Recording
  `schemas/keymaterial/` as a deferred graduation target while keeping
  operative release controls in accepted PDR-0008 ensures implementers have one
  unambiguous specification today without referencing unpublished schema paths.
- **Promote-the-contract-not-the-tooling keeps churn down.** The producing tool
  iterates its detector and CLI at `v0` while consumers share exact wire and
  compatibility rules.

## Consequences

**Positive**

- Producer and consumers share an explicit specification for
  `minisign-public-blob-sha256-v1` and `key_algorithm` (`"ed25519"` |
  `"slh-dsa-sha2-128s"`), including legacy-input and reverse-compatibility
  rules.
- Existing Ed25519-only anchors remain valid across checker upgrades.
- Future graduation into `schemas/keymaterial/` preserves crucible's
  version-in-path `$id` convention without premature `v1.0.0` promotion.

**Negative / costs**

- Until `schemas/keymaterial/` graduates, adopting repositories that carry a
  vendored copy of `fingerprint-record.v0.schema.json` must refresh that copy
  in lockstep when upgrading to a checker that emits `key_algorithm`.
- A one-time `$id` migration remains at the future `v1.0.0` graduation gate.

## Open questions

1. **Registry schema packaging at Phase 1** — confirm whether
   `fingerprint-scheme.schema.json` publishes standalone `$defs` for both
   `fingerprint_scheme` and `key_algorithm` when `schemas/keymaterial/v0/` opens.
2. **Cross-repo `$ref` resolution** — confirm published-URL vs committed-vendor
   resolution once `schemas.3leaps.dev` is live before consumers switch from
   vendored `decernor` `v0` schemas to cross-repo `$ref`s.
3. **Additional schemes** — fold any additional key-material schemes surfaced
   during dual-signing rollout into the registry prior to `v1.0.0` graduation.

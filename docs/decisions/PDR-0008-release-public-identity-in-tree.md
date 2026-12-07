---
id: "PDR-0008"
title: "Release public identity is committed, checked by one tool, and bound by explicit inputs"
status: "accepted"
date: "2026-10-22"
last_updated: "2026-12-07"
deciders:
  - "@3leapsdave"
  - "cxotech"
scope: "Crucible foundation / release process"
tags:
  - "process"
  - "release"
  - "signing"
  - "supply-chain"
  - "governance"
relates-to:
  - "crucible PDR-0004 (the signed tag authorizes publication; CI verifies against a committed key pin)"
  - "crucible PDR-0010 (staged verification before immutable release publication)"
  - "crucible EPR-0002 (a gate asserts on resolved state and is proven able to fail)"
  - "crucible ADR-0002 (key-material fingerprint contract; scheme and key-algorithm discriminator semantics)"
  - "crucible ADR-0003 (the *DR taxonomy; PDR = a revisable ways-of-working choice)"
---

# PDR-0008: Release Public Identity Is Committed, Checked by One Tool, and Bound by Explicit Inputs

## Status

**Accepted.** Generalizes the key-pin posture that PDR-0004 established for this
repository into a rule that any adopting repository can follow. Accepted on the
evidence of this repository's first release under the adopted ceremony (§4), and
amended in place to support SLH-DSA-SHA2-128s (FIPS 205) minisign release pins
beside (and upon future classical retirement, in place of) Ed25519 under a
one-current-key-per-algorithm rule. The layout in §3 is a recommended default;
the controls in §2 are the mandate.

## Context

A release carries three kinds of public identity material: the OpenPGP key
that signs the tag, the minisign key or keys that sign the checksum manifests,
and the fingerprint anchors a verifier compares those keys against. A
repository that verifies other tools during its build or bootstrap also holds
those tools' public keys.

PDR-0004 fixed one piece of this for crucible: CI verifies the tag signature
in an isolated keyring built solely from a committed key export, so a stray
key on the tagger's account cannot publish. It did not say where the
minisign pin lives, who derives the fingerprint anchors, how the release
tooling finds its checker, or how it learns the tag name. Each adopting
repository answered those questions for itself. The answers diverged in ways
that matter:

- Some repositories supply the minisign public key only through an
  environment variable that names a file on the maintainer's machine. The
  release then trusts whatever that file holds at staging time. Nothing in
  the tagged commit records who was trusted, and nothing in review saw it.
- Some repositories carry a local script that decodes the minisign public
  blob and hashes it, beside the designated checker that does the same
  thing. Two parsers for one security-relevant value is the duplicated-enum
  hazard ADR-0002 was written to close.
- Some release targets resolve the checker from `PATH` or from a working-tree
  build when the pinned binary is absent. The ceremony then runs whichever
  checker happened to be first, which may be the very code under release.
- Some release targets derive the tag from `git describe` or from the
  version file when no tag was given. A ceremony step that fabricates its
  own tag name can sign the wrong commit without any input being wrong.
- Keys that verify third-party tools sit as Makefile literals, under
  CI-only directories, or inline in installer scripts, where a rotation is
  an edit nobody is asked to review as trust material.

Each of these is a control with a silent failure mode: the release looks
correct, the tag verifies, and the thing that was wrong leaves no trace.
That is the failure class PDR-0004 and EPR-0002 exist to remove.

With minisign `2.0.0`, release manifests can also carry an independent
SLH-DSA-SHA2-128s (FIPS 205) signature (`.minisig2`) beside the Ed25519
signature (`.minisig`). Supporting dual manifest signatures requires a second
committed minisign pin slot, a third anchor slot, an explicit key-algorithm
discriminator on new checker records that preserves verification of existing
Ed25519-only anchors, and a fail-closed dual-signature verifier rule.

## Decision

### 1. Scope

This record governs **public** identity material only: public key exports,
public key pins, fingerprint anchors, and the tagger string. Private keys,
passphrases, keyring homes, ceremony transcripts, and filesystem paths to
any of them are out of scope because they never enter a working tree in any
form. An ignore rule is not the boundary.

### 2. Controls (mandatory for an adopting repository)

1. **Public pins are committed blobs, read from the tagged commit, with at most
   one current minisign key per algorithm.** Every public key the release signs
   with, and every anchor a verifier checks against, is a committed file. A
   repository that commits an own-release minisign pin holds at most one
   current minisign key per supported minisign algorithm: Ed25519 (decoded
   42-byte public blob prefix `Ed` or `ED`) and SLH-DSA-SHA2-128s (FIPS 205,
   decoded 42-byte public blob prefix `SL`). Source-only repositories that
   publish no manifests or assets and commit no minisign pin today are not
   required by this amendment to introduce one. On any tagged commit carrying
   an own-release minisign pin, the repository's minisign posture is one of
   three closed states:

   - **Ed25519-only:** one current Ed25519 pin (`minisign` slot).
   - **Dual:** one current Ed25519 pin (`minisign` slot) and one current
     SLH-DSA-SHA2-128s pin (`minisign2` slot).
   - **SLH-DSA-only** (after retiring the Ed25519 key under §2.8): one current
     SLH-DSA-SHA2-128s pin (`minisign2` slot), while the retired Ed25519 pin
     remains committed under its retired filename for historical tags.

   Where a repository signs release manifests, every current minisign key
   committed at the tag signs every signed manifest (`<manifest>.minisig` when
   the `minisign` slot is active; `<manifest>.minisig2` when the `minisign2`
   slot is active — so dual releases carry both, and SLH-DSA-only releases
   carry `.minisig2` without requiring `.minisig` on new releases).

   Release staging reads pins and anchors from the tag's commit object, not
   from the working tree and not from an environment variable naming a file. An
   environment variable MAY feed the one-time step that first writes a
   committed file; after that the committed blob is the only input. A later
   edit on the default branch cannot change who was trusted for an
   already-tagged release. The same rule holds at verification time: a release
   verifier or installer does not accept an environment override of a committed
   pin. A test fixture that needs a different key goes through an explicit
   test-only flag or path, never the production variable, and a release
   verifier, an installer, and a ceremony build refuse that flag or path
   outright.

2. **One designated checker derives and verifies closed fingerprint anchors and
   enforces key-algorithm binding.** The repository names the checker and its
   minimum version. Anchor values are produced by that checker from the
   committed exports, written without overwrite, derived twice and compared.
   Hex is never typed by hand. The repository carries no second parser for the
   same value, in any language, including inline in a shell or Python verify
   step.

   The text anchor file (`expected-fingerprints.txt`) and NDJSON anchor file
   (`expected-fingerprints.ndjson`) for a repository that commits an
   own-release minisign pin are closed to the repository's own current
   release-signing keys — public, path-free, non-null records only, excluding
   retired and third-party keys. Anchor lines are identified **by label** (not
   by line count or position alone) in the fixed relative order `gpg`,
   `minisign`, `minisign2`, with no duplicate labels and no extra lines, and
   both anchor files MUST match the repository's adoption state in cardinality,
   order, algorithm binding, and fingerprint values:

   - **Ed25519-only state:** `gpg <40 uppercase hex>`, then
     `minisign <64 lowercase hex>`.
   - **Dual state:** `gpg <40 uppercase hex>`, `minisign <64 lowercase hex>`,
     then `minisign2 <64 lowercase hex>`.
   - **SLH-DSA-only state:** `gpg <40 uppercase hex>`, then
     `minisign2 <64 lowercase hex>`.

   The `minisign` slot accepts only an `Ed` or `ED` public blob; the
   `minisign2` slot accepts only an `SL` public blob. Both slots use
   `kind: "minisign"`, `algorithm: "sha256"`, and
   `fingerprint_scheme: "minisign-public-blob-sha256-v1"`: the lowercase 64-hex
   SHA-256 over the exact decoded 42-byte public blob
   (`alg[2] || key_id[8] || pubkey[32]`), excluding comment lines, base64
   encoding, and surrounding file bytes, without normalizing `Ed` to `ED`
   before hashing. `minisign2` is a filename and anchor-slot label, not a
   distinct record `kind`, and `minisign-key-id-v1` remains ineligible as a
   trust anchor (see ADR-0002).

   Checker output written under the dual-capable record contract MUST include
   `key_algorithm` on every `kind: "minisign"` record, closed to `"ed25519"`
   and `"slh-dsa-sha2-128s"`, and the checker MUST validate the record against
   the supplied public blob's 2-byte algorithm prefix:

   | Decoded blob prefix       | `key_algorithm` in NDJSON record | Verification outcome (subject to all other anchor checks)            |
   | ------------------------- | -------------------------------- | -------------------------------------------------------------------- |
   | `Ed` or `ED`              | `"ed25519"`                      | Accept                                                               |
   | `Ed` or `ED`              | absent                           | Accept (legacy-input compatibility for pre-existing Ed25519 anchors) |
   | `SL`                      | `"slh-dsa-sha2-128s"`            | Accept                                                               |
   | `SL`                      | absent or `"ed25519"`            | Reject                                                               |
   | `Ed` or `ED`              | `"slh-dsa-sha2-128s"`            | Reject                                                               |
   | Any other prefix or value | any                              | Reject                                                               |

   Because legacy-input compatibility validates the supplied public blob bytes
   directly (neither an omitted field, filename, anchor label, nor digest alone
   establishes Ed25519), an upgraded checker continues to verify unchanged
   Ed25519-only anchors on historical tags and in Ed25519-only repositories;
   upgrading the checker alone does not force anchor regeneration. Conversely,
   because earlier copies of `fingerprint-record.v0.schema.json` set
   `additionalProperties: false`, checkers older than the `key_algorithm`
   release reject records carrying `key_algorithm`: a repository that refreshes
   its anchors into the `key_algorithm` form MUST raise its pinned checker
   minimum, its CI checker digest pin, and any vendored record schema copy in
   the same change.

3. **The ceremony binds its checker by explicit absolute path, with no
   fallback.** Ceremony steps (insert anchors, export pins, verify keys
   before tagging, tag preflight) take the checker from one
   repository-prefixed variable. The value is an absolute path to a regular,
   executable, non-symlink file whose reported identity is the expected tool
   and whose version meets the pinned minimum. A missing or malformed value
   fails before any side effect. There is no
   fallback to an unprefixed variable, to a working-tree build, or to
   `PATH`. The repository that ships the checker is not exempt: its own
   ceremony uses a previously published, digest-pinned release, because a
   checker verifying its own uncommitted build proves nothing. Checks that
   are not part of the ceremony MAY fall back, provided they do not derive
   an anchor, verify a pin, or select a signing key; the tag workflow, an
   installer, and a binary self-check are never in that class.

4. **The release tag is an explicit input, never derived.** Tag-consuming
   targets take the tag from one repository-prefixed variable. A bare,
   unprefixed tag variable from any origin fails before side effects. There
   is no default from `git describe`, from the version file, or from the
   current branch. The refusal lives at the outermost layer the maintainer
   invokes: a Makefile `?=` that lets an inherited bare variable win is a
   derived input even when the script underneath would refuse it.

5. **CI verification is present whenever anchors are.** Once a repository
   commits fingerprint anchors, its tag workflow runs the checker against
   the committed exports on every tag. The check runs inside the existing
   read-only tag workflow and needs no write authority; it is not a reason
   to keep or add a write-scoped job. The checker binary CI downloads is
   pinned by digest in a committed file. A green run is a consistency
   signal, not release authorization (PDR-0004 §1 and PDR-0010 govern what
   authorizes publication).

6. **Third-party verification keys are files, named by origin.** A key that
   verifies another tool during build, bootstrap, or install lives as a
   committed file beside the repository's own pins, named for the producing
   organization and tool, so `fulmenhq-goneat-minisign.pub` (and, when that
   tool adopts dual signing, `fulmenhq-goneat-minisign2.pub`) rather than
   `goneat-minisign.pub`, and the same shape for a tool from the
   repository's own organization. Scripts and workflows read the file. No
   Makefile literal, no CI-only directory, no inline copy. When both
   `<org>-<tool>-minisign.pub` and `<org>-<tool>-minisign2.pub` are committed
   for a third-party tool, build, bootstrap, and install verification require
   both signatures under §2.11.

   A standalone installer that must run without the repository (fetched by
   URL and executed with nothing beside it) MAY carry a literal for any key
   it verifies, including the repository's own current and retired pins for
   each algorithm, only if a committed test asserts each literal equals the
   corresponding committed file, so a rotation that updates one and not the
   other fails.

7. **Binaries embed the committed file.** A binary that embeds its own
   public key (or both current public keys under dual signing) for
   self-verification reads the committed pin files at build time (`go:embed`,
   `include_bytes!`, or the equivalent). There is no second copy kept in sync
   by a drift test; the installer allowance in §2.6 does not extend to
   binaries.

8. **Retired keys stay committed and labelled per algorithm.** When a signing
   key rotates, the previous public pin remains in the tree under a name that
   marks it as retired, numbered per algorithm (`<repo>-minisign-retired-<n>.pub`
   for Ed25519; `<repo>-minisign2-retired-<n>.pub` for SLH-DSA-SHA2-128s), with
   the tag range and last signed tag recorded per algorithm beside it. Retired
   pins are not current and do not enter the anchor files. An installer that
   selects a key by tag takes its cutoff per algorithm from that record and its
   retired literals fall under the §2.6 equality test against the retired
   files. Historical tags are never re-signed (PDR-0004). A verifier never
   tries multiple candidate keys (such as current and retired alternatives)
   within one algorithm for one tag; dual verification requires the single
   selected key for each active algorithm on that tag. For a retired OpenPGP
   key the recorded fingerprint is sufficient; the fingerprint is the pin, and
   the public export is available from the releases that key signed. No
   committed retired `.asc` is required.

9. **A verifier-facing README states what is checked.** The directory that
   holds the pins carries a short document naming the repository's adoption
   state (Ed25519-only, dual, or SLH-DSA-only), the signature set and what each
   signature covers, the anchors, the checker and minimum version, the minisign
   version floor when `.minisig2` is present (including, for dual releases, that
   a person manually checking on an older minisign has checked only the Ed25519
   signature and has not completed dual verification), and the statement that a
   passing tag workflow is not release authorization. Reference wordings for
   Ed25519-only and dual manifest-signing repositories are in the appendix.

10. **The signing command pins its signer; machine configuration is reported,
    not refused.** The signing command sets the signature format and signing
    program on its own command line (for git, `-c gpg.format=openpgp
-c gpg.program=gpg -c gpg.openpgp.program=gpg`). The command-line values
    override Git signing configuration from files and Git configuration
    environment variables. The ceremony uses `gpg` from its trusted `PATH` and
    exports `GNUPGHOME` from the validated dedicated-keyring input. Before
    signing, the ceremony checks that the values the signing command will use
    are the pinned ones and stops if they are not. A configured value the pin
    overrides, such as a global `gpg.program` naming a wrapper, is reported and
    does not stop the ceremony: adopters do not change their machine
    configuration, or add environment workarounds, to release.

11. **Manifest verification requires every active pin's signature across
    ceremonies, updaters, shipped binaries, and standalone installers, with a
    pinned minisign `2.0.0`+ floor.** Verification obligations split across
    three surfaces:

    - **Release staging, release verification, updaters we run, and binaries
      shipped from a `minisign2`-pinned release onward:** MUST verify a valid
      manifest signature for every current minisign pin committed on the tagged
      commit (`<manifest>.minisig` whenever `minisign` is pinned;
      `<manifest>.minisig2` whenever `minisign2` is pinned — so dual-pin
      releases require both, and SLH-DSA-only releases require `.minisig2`
      without requiring `.minisig` on new releases). A missing required
      signature, a swapped signature file, a signature under the wrong key or
      algorithm, an invalid signature, or inability to verify SLH-DSA-SHA2-128s
      when `minisign2` is pinned fails closed; there is no Ed25519-only
      fallback and no environment switch. Producing or verifying `.minisig2`
      requires **minisign `2.0.0` or newer, pinned by version and digest** in
      CI workflows and runner images.
    - **Standalone installers for a `minisign2`-pinned release:** MUST verify
      with **minisign `2.0.0` or newer, pinned by version and digest** (the
      same floor as CI). If the host binary is absent, older than `2.0.0`, or
      does not match that pin, the installer obtains the pinned verifier rather
      than running an older host minisign for that release. If it cannot obtain
      the pinned verifier (for example, on an offline host holding only an
      older minisign), it fails closed before installing; it never completes
      installation on a stated Ed25519-only result, and accepts no environment
      override. (The verifier-facing README statement that a person on an older
      minisign has checked only the Ed25519 signature describes that person's
      manual check and does not license an installer.)
    - **Pre-adoption releases and already-shipped binaries:** Releases tagged
      before a repository adopted its `minisign2` pin, and binaries already
      shipped before that adoption release, stay as signed and are outside the
      reach of this rule.

12. **Introducing the second minisign pin is a reviewed trust-material change
    with independent fingerprint publication.** The commit that adds a
    repository's SLH-DSA-SHA2-128s pin and third anchor line is reviewed like
    any key-pin change. Its initial in-band authentication is classical (the
    reviewed repository history and the OpenPGP-signed annotated Git tag on the
    introducing release); in addition, the `minisign2` public-blob fingerprint
    MUST be published through an independent maintainer channel before relying
    parties treat the new key as current. Historical tags pre-dating dual
    adoption remain Ed25519-only as signed and verify against the pins stored
    in their own tagged commits.

13. **Historical manifest list at dual-signing adoption.** When a repository
    that publishes minisign-signed release manifests adopts its `minisign2` pin
    for the first time, it builds and publishes one signed historical manifest
    list — fixed asset name `HISTORICAL-MANIFESTS.v1.ndjson` — as an asset of
    the adopting release, signed with both current keys
    (`HISTORICAL-MANIFESTS.v1.ndjson.minisig` and
    `HISTORICAL-MANIFESTS.v1.ndjson.minisig2`). Source-only repositories that
    have no pre-adoption signed release manifests are not required to publish a
    historical manifest list.

    - **One-time, bounded scope:** Built once at adoption covering every
      eligible historical release before the adoption tag; it never grows. It
      covers `SHA256SUMS` and `SHA512SUMS` manifests only — not Git tags and
      not source archives.
    - **Verified inputs only:** A manifest is included only after its Ed25519
      signature (`.minisig`) verifies against the single Ed25519 pin that was
      current for that tag (including retired pins under §2.8; never multi-key
      trial within one algorithm). Where an operator-side staged copy exists,
      its bytes MUST match the published manifest bytes.
    - **Exclusions inside the signed statement:** Withdrawn or superseded
      releases are excluded with a closed reason and public permanent evidence
      reference, with no digest in the accepted set, so listing never reads as
      a fresh endorsement. Failed or missing sibling manifests are accounted
      for on their own excluded records.
    - **Frozen, public, rebuildable inputs:** The eligible release inventory
      (including whether prereleases are included), withdrawal or supersession
      status, and historical pin mapping are frozen as of adoption and
      identified in the header (`inputs_evidence_ref` and `pin_mapping`) so
      any third party can reproduce the exact unsigned bytes from public inputs
      alone and verify inventory completeness. Any input that is not already
      public is published with the adopting release.
    - **Failure kinds:** A network or fetch failure blocks or retries
      generation; it is never recorded as a missing or invalid manifest.
    - **Verification boundary:** Release tooling builds the unsigned bytes,
      rebuilds them independently from the frozen inputs, verifies both
      signatures against the adoption pins, and publishes. Runtime enforcement
      belongs only on an explicit historical-verification path, if one is ever
      offered; existing release verification rules are unchanged, and consumers
      still check current withdrawal notices themselves.
    - **Format version and later key changes:** The `v1` in
      `HISTORICAL-MANIFESTS.v1.ndjson` is the format version (which names only
      Ed25519 historical pins). A later key transition covering releases signed
      under another key type publishes a new list using the format version
      current at that time; lists for the same repository are distinguished by
      the header's `adoption_tag` and `adoption_commit`, and an older list is
      never replaced.

    The normative byte format, closed reason vocabulary, pin-mapping evidence,
    substitution defenses, worked example, and byte-exact golden fixture are
    specified in
    [Historical Manifest List Format (`HISTORICAL-MANIFESTS.v1.ndjson`)](../standards/historical-manifest-list.md).

### 3. Layout (recommended default, not mandated)

As with ADR-0003's position on record storage, the mandate is the controls
above; the layout below is the default an adopting repository takes unless it
has a reason not to. Crucible adopts it under §4.

| Path                                             | Contents                                                                                                                                                                                               |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `config/release/tagger-identity.txt`             | One line: the exact git tagger string                                                                                                                                                                  |
| `docs/security/release-signing-keys.asc`         | Public OpenPGP export: the approved primary plus the exact signing subkey, nothing else                                                                                                                |
| `docs/security/<repo>-minisign.pub`              | Present in Ed25519-only and dual states: the repository's own current Ed25519 minisign public pin (`Ed`/`ED` blob; comment line, then key line)                                                        |
| `docs/security/<repo>-minisign2.pub`             | Present in dual and SLH-DSA-only states: the repository's own current SLH-DSA-SHA2-128s minisign public pin (`SL` blob; comment line, then key line)                                                   |
| `docs/security/<repo>-minisign-retired-<n>.pub`  | A retired own Ed25519 pin, numbered per algorithm, with its tag range and last signed tag in the README                                                                                                |
| `docs/security/<repo>-minisign2-retired-<n>.pub` | A retired own SLH-DSA-SHA2-128s pin, numbered per algorithm, with its tag range and last signed tag in the README                                                                                      |
| `docs/security/<org>-<tool>-minisign.pub`        | A third-party Ed25519 verification key, named by the producing org and tool, including tools from the same org                                                                                         |
| `docs/security/<org>-<tool>-minisign2.pub`       | A third-party SLH-DSA-SHA2-128s verification key, named by the producing org and tool                                                                                                                  |
| `docs/security/README.md`                        | The verifier-facing statement (§2.9)                                                                                                                                                                   |
| `keys/expected-fingerprints.txt`                 | Closed anchor file identified by label in fixed relative order `gpg`, `minisign`, `minisign2` matching the active state (`gpg` + `minisign`, `gpg` + `minisign` + `minisign2`, or `gpg` + `minisign2`) |
| `keys/expected-fingerprints.ndjson`              | The checker's fingerprint records for the exact same active own current keys, in the same order                                                                                                        |
| `config/release/<checker>-ci-sha256.txt`         | Digest and filename of the checker archive CI downloads                                                                                                                                                |

The anchor file is deliberately closed: it holds only the repository's own
current release-signing keys (`gpg` plus the active `minisign` and/or
`minisign2` slots, identified by label in fixed relative order) and nothing
else. Retired keys and third-party keys are not anchors in this file;
third-party keys are verified by use (§2.6), and any broader key-inventory
format belongs to ADR-0002 rather than this file.

Variable names follow one shape, `<REPO>_<PURPOSE>`, uppercased: the
repository's own short name as prefix, so two repositories' ceremonies run
in one shell without colliding. Each adopting repository records its exact
variable names, its checker's identity and pinned minimum version, and its
adoption state (Ed25519-only, dual, or SLH-DSA-only) in its own tooling or
decision lane; this repository's values are recorded here with its §4 adoption
change. The cross-repository adoption ledger is operating detail kept outside
this repository.

### 4. Adoption

A repository adopts this record at its next release-tooling change. It makes
one tooling change, separate from version bumps and product work, that
commits the pins, removes any second parser, binds the checker and tag as
explicit inputs, and adds the CI verification. Review is against the local
branch; the first tag after adoption is the proof. A later transition between
Ed25519-only, dual, and SLH-DSA-only minisign states follows the same rule: one
dedicated tooling and pin change, reviewed locally and proven by its first
post-change tag, while historical tags stay as signed and verify against the
pins and anchors committed at their own tags. A repository that cannot meet a
control records the deviation in its own decision lane rather than silently
weakening it (EPR-0002).

This repository is conformant in the **Ed25519-only** state. Its initial
adoption change renamed `docs/security/release-minisign.pub` to
`docs/security/crucible-minisign.pub`, added the verifier-facing README and the
two-record NDJSON anchor file, pinned the checker CI downloads, and replaced
the inline anchor check with the designated checker. Its checker is decernor
0.1.8 or newer, bound through `THREELEAPS_CRUCIBLE_DECERNOR_BIN`, and its tag
input is `THREELEAPS_CRUCIBLE_RELEASE_TAG`. Crucible publishes signed tags only
(`assets: []` under PDR-0010), so its minisign pin is committed and anchored
but signs no crucible release file; manifest controls apply if it ever
publishes signed manifests. Crucible remains Ed25519-only (two-line anchor,
unchanged `expected-fingerprints.ndjson`) until a checker release implementing
`SL` public-blob verification and `key_algorithm` is published and the
organization's SLH-DSA-SHA2-128s key is minted, at which point crucible adopts
`docs/security/crucible-minisign2.pub`, the third anchor line, and the updated
checker minimum together. Tags up to `v0.2.0` predate PDR-0008 adoption and
verify with the script from their own commit.

Its first release under the adopted ceremony is `v0.2.1`: tag object
`0f2929ba0fdc5cd20bf73062d7379a60af22f6f3` on commit
`16e6abcb1ee498da60e98f0712a29087ba55bbee`. The tag workflow installed the
digest-pinned checker, verified the committed pins against their anchors and
the signature against the pinned signing subkey, and published the release. An
independent verification from a separate clone, with its own pinned checker and
a throwaway keyring holding only the committed pin, also passed.

## Rationale

- **A pin that is not in the tagged commit is not a pin.** The whole value
  of committed trust material is that the tag object fixes it. An
  environment-supplied file defeats that while looking the same in the
  release assets.
- **One checker, or none.** ADR-0002 defines a single fingerprint-scheme
  vocabulary so producer and consumer do not drift. A local re-derivation
  beside the checker reintroduces that drift, with the added hazard that the
  two can disagree and the ceremony passes on whichever one ran.
- **Two independent manifest signatures require fail-closed dual verification.**
  Treating a missing or unverifiable `.minisig2` on a dual-pin release as a
  silent fallback to Ed25519 would defeat the second pin whenever an attacker
  strips `.minisig2` or downgrades verification. Requiring both signatures
  whenever both pins are committed makes the tagged commit's pin set
  authoritative.
- **Fallbacks are where silent failures live.** PATH lookup, working-tree
  builds, and derived tag names each turn a missing input into a plausible
  wrong answer. Failing before side effects turns the same condition into a
  red step, which is the channel every other release defect already uses
  (PDR-0004, EPR-0002).
- **Trust material should be reviewed as trust material.** A key as a file
  under a security directory is diffed, named, and noticed. The same bytes
  as a Makefile literal are an edit.

## Consequences

**Positive**

- **Who was trusted for a given release — and whether the release is
  Ed25519-only, dual-signed, or SLH-DSA-only — is answerable from the tagged
  commit alone.**
- Existing Ed25519-only anchors on historical tags and in Ed25519-only
  repositories continue to verify without forced regeneration when the checker
  upgrades.
- Key rotation is a reviewed change to named files per algorithm, and a
  forgotten pin update or missing active signature fails closed before the
  first post-rotation tag (as PDR-0004 already requires for the OpenPGP pin).
- Reviewers find every repository's trust material in the same place and
  check it with the same tool.

**Negative / costs (accepted)**

- Repositories that today take the minisign pin from the environment gain a
  committed file and a one-time migration.
- Repositories that refresh anchors into the `key_algorithm` NDJSON form must
  upgrade their pinned checker minimum, CI checker digest pin, and vendored
  record schema copy in the same change because older schemas enforce
  `additionalProperties: false`.
- Repositories that adopt dual manifest signing pin minisign `2.0.0` or newer
  by version and digest in CI and runner images.
- The repository that ships the checker loses the convenience of verifying
  with its own fresh build; it must release behind itself by one version.
- Standalone installers that must embed literals gain coupling tests covering
  current and retired keys for each adopted algorithm.
- Retired pins accumulate in the tree per algorithm. This is the record, not
  clutter.

## Alternatives considered

- **Register a second `fingerprint_scheme` or `kind: "minisign2"` in NDJSON.**
  Rejected. SHA-256 over the decoded 42-byte public blob
  (`alg[2] || key_id[8] || pubkey[32]`) is identical across both minisign
  public-key algorithms, while an explicit `key_algorithm` field
  (`"ed25519"` | `"slh-dsa-sha2-128s"`) paired with blob-prefix validation
  prevents cross-algorithm confusion without duplicating the scheme or breaking
  legacy Ed25519-only anchor verification.
- **Allow opportunistic `.minisig2` verification or a warning-only Ed25519
  install on `minisign2`-pinned releases when an older host minisign is
  present.** Rejected for our own release, staging, updater, and standalone
  installer tooling. Optional verification or a warning followed by a
  successful install turns signature stripping into an accepted path;
  standalone installers obtain a version-and-digest-pinned minisign `2.0.0`+
  verifier or fail closed before installing. External consumers manually
  checking with an older minisign can verify only `.minisig`, and the
  verifier-facing README states explicitly what that check covers and omits.
- **Carve out environment delivery for repositories that do not embed the
  key.** Rejected. It creates a second profile, and the exposure it accepts
  (trusting a file by path at staging time) is the same regardless of
  whether a binary also embeds the key.
- **Widen the anchor file to hold third-party keys.** Rejected. The anchor file
  is scoped strictly to the repository's own current release-signing identity
  (`gpg` plus the active `minisign` and/or `minisign2` slots); third-party tool
  keys are verified by use (§2.6), not anchored as the repository's own release
  identity. A record format that can name whose key a record is belongs in the
  ADR-0002 registry when a consumer needs it.
- **Allow a self-build fallback for the checker's own repository.** Rejected.
  The circularity is the point: the thing being released is the thing
  doing the checking.
- **Grandfather existing file names.** Rejected for this repository, which
  publishes the default and should not be its first exception; its own pin
  was renamed in its adoption change (§4). Other repositories may keep a
  historical name if they record the deviation.

## Appendix: verifier-facing README (reference wording)

### Variant A: Ed25519-only manifest-signing repositories

> Official releases use a GPG-signed annotated Git tag and minisign-signed
> SHA256SUMS and SHA512SUMS manifests. These are separate signatures.
>
> Establish the expected GPG primary and exact signing subkey, and the
> minisign public-blob fingerprint, through an independently trusted
> maintainer channel before accepting downloaded public keys. A key
> distributed beside a signature is not independent authentication.
>
> The public pins are `release-signing-keys.asc` and `<repo>-minisign.pub`.
> Release staging extracts both from the verified tagged commit as inert
> blobs, not from the current checkout or an external public-key locator.
> The published `<repo>-minisign.pub` asset must match the committed file
> byte-for-byte; fingerprint verification remains required.
>
> The text and NDJSON anchors in each tagged commit are derived by
> `<checker> <min version>` or newer. The minisign fingerprint covers the
> decoded public blob, not its comment or whole file. Verify exported
> public material against both anchors with that tool, then use the
> approved minisign public key to verify both manifests and check every
> listed digest. Require the complete expected asset set.
>
> Tag verification reads committed public data in an isolated keyring and
> requires the exact signing subkey. The forge's own "verified" flag is an
> additional check. Historical tags are not retroactively signed.
>
> The tag workflow has read-only permissions. A passing tag workflow is a
> consistency signal; it is not release authorization.

### Variant B: Dual manifest-signing repositories

> Official releases use an OpenPGP-signed annotated Git tag and dual
> minisign-signed `SHA256SUMS` and `SHA512SUMS` manifests. Each manifest
> carries independent Ed25519 (`.minisig`) and SLH-DSA-SHA2-128s (FIPS 205)
> (`.minisig2`) signatures. Verification checks both signatures and the listed
> artifact digests; this covers the artifacts listed in the manifest. The Git
> tag remains OpenPGP-signed. A consumer using minisign older than `2.0.0` can
> check only the Ed25519 signature (`.minisig`) and has not completed the
> required dual-signature verification.
>
> Establish the expected OpenPGP primary and exact signing subkey, and both the
> Ed25519 (`minisign`) and SLH-DSA-SHA2-128s (`minisign2`) public-blob
> fingerprints, through an independently trusted maintainer channel before
> accepting downloaded public keys. A key distributed beside a signature is not
> independent authentication.
>
> The public pins are `release-signing-keys.asc`, `<repo>-minisign.pub`, and
> `<repo>-minisign2.pub`. Release staging extracts them from the verified
> tagged commit as inert blobs, not from the current checkout or an external
> public-key locator. Published `.pub` assets, when attached, must match the
> committed files byte-for-byte; fingerprint verification remains required.
>
> The three-entry text and NDJSON anchors in each tagged commit (`gpg`,
> `minisign`, `minisign2`) are derived by `<checker> <min version>` or newer.
> Each minisign fingerprint covers the decoded 42-byte public blob, not its
> comment line or the whole file, and binds the expected key algorithm. Verify
> exported public material against both anchor files with that tool, then
> verify both `.minisig` and `.minisig2` (using minisign `2.0.0` or newer) on
> each manifest and check every listed digest. Require the complete expected
> asset set.
>
> Tag verification reads committed public data in an isolated keyring and
> requires the exact signing subkey. The forge's own "verified" flag is an
> additional check. Historical tags are not retroactively signed and verify
> against the pins committed at their own tags.
>
> For releases published before dual-signing adoption, the adopting release
> publishes `HISTORICAL-MANIFESTS.v1.ndjson` with `.minisig` and `.minisig2`
> signatures. To check a pre-adoption `SHA256SUMS` or `SHA512SUMS` manifest
> without custom tools, verify `HISTORICAL-MANIFESTS.v1.ndjson` with minisign
> `2.0.0` or newer against the adopting release's `minisign2` pin, confirm line
> 1's `repository`, `adoption_tag`, and `adoption_commit` match the expected
> repository, adopting release tag, and resolved commit, compute the SHA-256 of
> the historical manifest bytes, and locate that digest in the `"sha256"` field
> of an `included` record matching the expected `tag` and `manifest` name (a
> plain text search for `"sha256":"<64-hex-digest>"` locates the record without
> colliding with `ed25519_pin_fingerprint`). This attests under the new key that
> those historical manifest bytes are the ones we published as of adoption; it
> does not re-verify the underlying release assets, does not extend to Git tags
> or source archives, does not endorse a withdrawn or superseded release, and
> does not replace checking current withdrawal notices.
>
> The tag workflow has read-only permissions. A passing tag workflow is a
> consistency signal; it is not release authorization.

## References

- [PDR-0004: The signed tag authorizes publication](PDR-0004-release-publication-gate.md) — the committed-key-pin posture this record generalizes
- [PDR-0010: Verify staged assets before immutable release publication](PDR-0010-verified-immutable-release-publication.md) — maintainer-controlled staged publication and read-only CI
- [EPR-0002: Gates assert on resolved state](EPR-0002-verification-gate-integrity.md) — why fallbacks and derived inputs are rejected
- [ADR-0002: Key-material fingerprint contract](ADR-0002-keymaterial-fingerprint-portable-contract.md) — fingerprint scheme and `key_algorithm` discriminator semantics
- [ADR-0003: Decision & Governance Record Taxonomy](ADR-0003-decision-record-taxonomy.md) — defines PDR; precedent for mandating controls and recommending layout
- [Historical Manifest List Format (`HISTORICAL-MANIFESTS.v1.ndjson`)](../standards/historical-manifest-list.md) — normative byte format, closed exclusion reasons, substitution defenses, worked example, and golden fixture for §2.13

## Revision History

| Date       | Status Change | Summary                                                                                                                                                   | Updated By |
| ---------- | ------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- |
| 2026-10-22 | → proposed    | Committed pins, one checker, explicit checker and tag inputs                                                                                              | cxotech    |
| 2026-10-22 | proposed      | Installer literals, retired-key selection, no env override at verify                                                                                      | cxotech    |
| 2026-10-23 | proposed      | Record this repository's adoption (§4)                                                                                                                    | devlead    |
| 2026-10-24 | → accepted    | Proven by `v0.2.1` (tag `0f2929b`, commit `16e6abc`); independent verify passed                                                                           | devlead    |
| 2026-10-28 | accepted      | §2.10: the signing command pins its signer; configured values are reported                                                                                | devlead    |
| 2026-12-07 | accepted      | Dual minisign pins (Ed25519 + SLH-DSA-SHA2-128s), 3-line anchor state, `key_algorithm` discriminator & legacy compatibility, dual verifier & 2.0.0+ floor | devlead    |
| 2026-12-07 | accepted      | §2.13: historical manifest list (`HISTORICAL-MANIFESTS.v1.ndjson`) at dual-signing adoption, Variant B reference wording, and linked normative appendix   | devlead    |

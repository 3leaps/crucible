# Release Notes

Current release notes for 3leaps Crucible. For complete history, see [CHANGELOG.md](CHANGELOG.md).

For detailed release content, see [docs/releases/](docs/releases/).

> **Note**: This file keeps the latest three releases. Earlier releases, back to
> v0.1.17 (the first public baseline), are in [CHANGELOG.md](CHANGELOG.md) and
> [docs/releases/](docs/releases/).

---

## v0.2.23 (2026-12-15)

**Proposes `contract: authority-delegation/v0` (companion to `org-roster/v0`) and `contract: structure-profile/v0` (`ADR-0023`), and updates and consolidates the agentic role catalog under `PDR-0014`.**

- Proposes `contract: authority-delegation/v0` (`status: proposed`,
  `schemas/authority-delegation/v0/`,
  `docs/standards/authority-delegation-contract.md`, companion to `ADR-0022`):
  five JSON Schemas (`common`, `delegation`, `escalation-policy`,
  `authority-record`, and `authority-snapshot`), two examples (4 snapshot
  records), 17 structural rejects, closure and semantic invariant checks, and
  33 normative resolver/progression vectors
  (`scripts/test-authority-delegation-controls.py`).
- Proposes `contract: structure-profile/v0` (`status: proposed`,
  `schemas/structure-profile/v0/`,
  `docs/standards/structure-profile-contract.md`, `ADR-0023`): content-free
  document structure profile schema with structural closedness proof (6 `$defs`,
  required `maxItems`, unresolved `$ref` detection), bucketed-by-default vs
  exact-mode capacity disclosures, required producer canary set, 5 examples,
  24 schema rejects, and 9 semantic rejects
  (`scripts/test-structure-profile-controls.py`).
- Updates and consolidates the agentic role catalog under `PDR-0014`
  (`docs/decisions/PDR-0014-agentic-roles-update-and-consolidation.md`,
  `status: accepted`): promotes `entarch` (`1.2.0`) to `core` (five-role core
  spine), promotes `analyst`, `advisor`, `opslead`, and `projectmgr` to
  `approved`, documents the data compartmentalization boundary (`dataeng`
  `1.2.0`), consolidates `strategist` into `advisor` (`1.1.0`, `approved`) and
  `secops` into `devsecops` (`1.1.0`, `draft`, strictly separated Engineering
  and explicit-grant Custody modes with non-inheritance of prior grants),
  deprecates `strategist`, `secops`, and `releng`, flattens `cicd`
  `replaced_by` to `[devlead, devsecops]`, sharpens `dispatch` (`1.2.0`), and
  migrates active role handoffs and catalog/guide/attribution/review docs.

`authority-delegation/v0` and `structure-profile/v0` remain `proposed` /
experimental: `v0` shapes may change before downstream engines pin them.
Downstream implementers should pin the signed `v0.2.23` release tag commit.

See [docs/releases/v0.2.23.md](docs/releases/v0.2.23.md).

---

## v0.2.22 (2026-12-14)

**Proposes `contract: org-roster/v0` for organisational rosters, proposes the RFC 10073 composite ML-DSA-65 + Ed25519 proof-suite profile with closed additive schema support for `approval-decision/v0` and `action-grant/v0`, clarifies `filesystem-access/v0` `walk` start-prefix spelling refusal, and updates CI/toolchain pins.**

- Proposes `contract: org-roster/v0` (`status: proposed`,
  `schemas/org-roster/v0/`, `docs/standards/org-roster-contract.md`,
  `ADR-0022`, `DDR-0006`): eight JSON Schemas (`common`, `party`, `unit`,
  `membership`, `reporting-line`, `availability`, `roster-record`, and
  `roster-snapshot`), single declared organisation root and `agent_approval`
  inheritance rules, worked 26-record snapshot example, 25 structural rejects,
  and harness controls (`scripts/test-org-roster-controls.py`).
- Proposes the RFC 10073 composite ML-DSA-65 + Ed25519 proof-suite and raw
  key-representation profile
  (`docs/standards/composite-mldsa65-ed25519-profile.md`, `status: proposed`)
  and adds the closed `proof_machine_mldsa65_ed25519_sha512` arm (exact
  4,500-char padded standard Base64) across `approval-decision/v0` and
  `action-grant/v0` plus `machine_mldsa65_ed25519_sha512` in
  `signer-profile-registry.schema.json`, opt-in composite fixtures, and
  extended controls in `scripts/test-action-grant-controls.py`.
- Clarifies `filesystem-access/v0` (`docs/standards/filesystem-access.md`) so
  an implementation may refuse `walk` with `unsupported_capability` before
  enumeration (omitting `observed_path`) when it cannot verify a start-prefix
  component's stored spelling (for example, under a search-only ancestor), and
  must not substitute an unverified request spelling into `observed_path`.
- Pins Goneat `v0.6.12`, `sfetch` `v0.4.17` (with updated engine commit and
  SHA-256), and the `fulmen-toolbox` `v0.5.20` glibc runner by immutable index
  digest across `Makefile`, `.github/workflows/check.yml`, and
  `.github/workflows/release.yml`, and adds `unzip` to Windows CI Chocolatey
  prerequisites.

`org-roster/v0`, the composite ML-DSA-65 + Ed25519 proof-suite profile, and
`filesystem-access/v0` remain `proposed` / experimental: `v0` shapes may change
before an engine release pins them. Downstream implementers should pin the
signed `v0.2.22` release tag commit.

See [docs/releases/v0.2.22.md](docs/releases/v0.2.22.md).

---

## v0.2.21 (2026-12-08)

**Proposes `contract: sourcerender/v0` for evidence-backed editions, extends `filesystem-access/v0` with filesystem-type rules and opt-in `walk` entry identity, and adds the `HISTORICAL-MANIFESTS.v1.ndjson` historical manifest list format to `PDR-0008`.**

- Proposes `contract: sourcerender/v0` (`status: proposed`,
  `schemas/sourcerender/v0/`, `docs/standards/sourcerender-contract.md`): five
  JSON Schemas (`profile`, `brief`, `evidence-run` with closed `origin_basis`
  and `acquired_at_basis` enums, `observations`, `review`), bulk/aggregate v0
  limits, hostile MHTML/HTML and model-bound security considerations, synthetic
  worked examples (`kitchen`, `catalog`, and `saved-page` with
  `profile:mhtml-dom/v1` MIME/DOM locators, HTML edition readback, and
  missing-resolver `inconclusive` review), and fixture controls
  (`scripts/test-sourcerender-controls.py`).
- Extends `filesystem-access/v0` (`schemas/filesystem-access/v0/`,
  `docs/standards/filesystem-access.md`) with filesystem-type qualification and
  refusal-placement rules (`filesystem_policy` capability-report table,
  explicit allow sets, and fail-closed `unsupported_capability` before acting)
  and opt-in observational `walk` entry identity (`include_identity`,
  `identity`, and `walk_entry_identity`), backed by 11 additive corpus cases
  (120 total) and extended controls.
- Adds the normative `HISTORICAL-MANIFESTS.v1.ndjson` historical manifest list
  format (`PDR-0008` §2.13, `docs/standards/historical-manifest-list.md`)
  covering eligible pre-adoption releases at dual-signing adoption with closed
  exclusion reasons, committed golden fixture
  (`config/release/examples/historical-manifests-v1.golden.ndjson`), and
  independent rebuild + 35 negative controls
  (`scripts/test-historical-manifest-list.py`).

`sourcerender/v0` and `filesystem-access/v0` remain `proposed` / experimental:
`v0` shapes may change before an engine release pins them. Leaving `proposed`
for `sourcerender/v0` requires one engine that emits all five documents and a
second implementation that reads them. Downstream implementers should pin the
signed `v0.2.21` release tag commit.

See [docs/releases/v0.2.21.md](docs/releases/v0.2.21.md).

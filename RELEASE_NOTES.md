# Release Notes

Current release notes for 3leaps Crucible. For complete history, see [CHANGELOG.md](CHANGELOG.md).

For detailed release content, see [docs/releases/](docs/releases/).

> **Note**: This file keeps the latest three releases. Earlier releases, back to
> v0.1.17 (the first public baseline), are in [CHANGELOG.md](CHANGELOG.md) and
> [docs/releases/](docs/releases/).

---

## v0.2.16 (2026-11-30)

**Adds the proposed `identity-evidence-request/v0` envelope contract and `DDR-0005`, extends `ADR-0018` and `repository-classes.md` (`0.1.3`) for pure-compute native Python and TypeScript trees under Profile B, tightens `process-identifier:v0` `host_scope` admission with the macOS vector erratum fix, and hardens `scripts/release-publish.py` with bounded post-create readback retry and doctor diagnostics.**

- Adds the proposed `identity-evidence-request/v0` envelope contract
  (`docs/standards/identity-evidence-request-contract.md`, `DDR-0005`,
  `schemas/identity-evidence-request/v0/`, 3 synthetic examples, 62 admission
  vectors and 2 derivation vectors, and
  `scripts/test-identity-evidence-request-controls.py` with 33 `EPR-0002`
  mutation gates, stateful atomic replay commit, and bounded provenance DAG /
  source intake propagation) without modifying
  `schemas/identity-evidence/v0/report.schema.json`.
- Extends `ADR-0018` and `docs/standards/repository-classes.md` (`0.1.3`) so
  pure-compute Profile B prims may ship locked native Python and/or native
  TypeScript implementations under baseline-graded `conformance/` checks (`P3`),
  updated per-tree sibling compatibility (`P7`, §4.1), and same-PR lockstep
  rules across all operating native trees.
- Fixes `schemas/identity-evidence/v0/profiles/process-identifier/vectors.json`
  (`macos-kinfo-starttime`) to use normative macOS `macos-base-composite`
  `host_scope` (`device` / `unknown`), tightens built-in `host_scope` admission
  and derivation rules (rotating `process-identifier` revision pins), and adds
  bounded post-create REST `/releases` readback retry and doctor diagnostics to
  `scripts/release-publish.py stage`.

`identity-evidence-request/v0` remains draft with
`crypto_profile_status: "not-selected"`, and `repository-classes.md` (`0.1.3`)
remains draft.

See [docs/releases/v0.2.16.md](docs/releases/v0.2.16.md).

---

## v0.2.15 (2026-11-29)

**Adopts tag-only PDR-0010 release publication (first covered release) and PDR-0013 byte-exact CI verification, accepts ADR-0018 and PDR-0010, adds four additive `identity-evidence/v0` host/process identifier and declaration profiles with a reader guide, records `durable-record/v1` implementations, and adds per-tree capability-boundary guidance.**

- Accepts `PDR-0010`, adds `config/release/release-definition.json`,
  `scripts/release-publish.py`, and `scripts/test-release-publish.py`, removes
  `contents: write` from `.github/workflows/release.yml` so release CI is
  strictly read-only, and adopts proposed `PDR-0013` byte-exact verification in
  Linux and Windows (`core.autocrlf=true`) CI.
- Adds four additive `identity-evidence/v0` profiles (`host-identifier`,
  `host-declaration`, `process-identifier`, `process-declaration`) with
  contract-authored positive and negative-control vectors,
  `scripts/test-identity-identifier-controls.py`, the reader guide
  `docs/guides/using-identity-evidence-reports.md`, and `0.1.1` contract
  clarifications, leaving `report.schema.json` and
  `profiles/native-process-observation/` byte-untouched.
- Accepts `ADR-0018`, adds `docs/guides/per-tree-capability-boundary.md`,
  records `3leaps/recordprims` in `docs/standards/durable-record-v1-contract.md`,
  updates `docs/knowledge/cicd/registry/npm-oidc.md` and
  `docs/standards/durable-runner-contract.md`, and fixes `make version-set` to
  preserve single-line `keywords` in `package.json`.

`v0.2.15` is the first release published under tag-only PDR-0010 and covered by
PDR-0013 CI (`PDR-0013` remains proposed). The new `identity-evidence/v0`
profiles remain draft and `durable-record/v1` remains proposed/experimental.

See [docs/releases/v0.2.15.md](docs/releases/v0.2.15.md).

---

## v0.2.14 (2026-11-23)

**Adds the proposed, experimental `record-collection/v0` contract family, files proposed PDR-0011 and PDR-0013, refines proposed PDR-0010, adds a non-normative timestamp source-precision adopter guide, and strengthens release-surface guards and checklist triage.**

- Adds sibling contract family `schemas/record-collection/v0/` (`set` and `list`
  of exact `durable-record/v1` revision pins, `member_count`, `append_only`,
  `closure_claim`, body-backed evidence verification, 6 examples, 14 schema
  reject pairs, 27 behavioral vectors, 7 semantic rejects, and offline controls)
  with zero changes to `durable-record/v1` or `project-work/v0`.
- Files proposed PDR-0011 (package registry publication against verified final
  archive) and proposed PDR-0013 (byte-exact repository data declared in
  `.gitattributes` and verified with Git, plus CI/Windows guidance updates), and
  refines proposed PDR-0010 obligations.
- Adds the non-normative adopter guide
  `docs/guides/durable-record-timestamp-source-precision.md` and strengthens
  `RELEASE_CHECKLIST.md`, `version-set`, and `release-guard-release-surfaces`.

`record-collection/v0` remains proposed/experimental, and PDR-0010, PDR-0011,
and PDR-0013 remain proposed. Crucible stays on PDR-0004 for release publication
and is not yet covered by PDR-0013.

See [docs/releases/v0.2.14.md](docs/releases/v0.2.14.md).

---

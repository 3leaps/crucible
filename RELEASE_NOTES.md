# Release Notes

Current release notes for 3leaps Crucible. For complete history, see [CHANGELOG.md](CHANGELOG.md).

For detailed release content, see [docs/releases/](docs/releases/).

> **Note**: This file keeps the latest three releases. Earlier releases, back to
> v0.1.17 (the first public baseline), are in [CHANGELOG.md](CHANGELOG.md) and
> [docs/releases/](docs/releases/).

---

## v0.2.18 (2026-12-03)

**Adds the proposed `approval-decision/v0` and `action-grant/v0` contract families, extends `data-acquisition/v0` with query profiles, credential placement, and hardened paging execution, adds bounded no-follow `walk` to `filesystem-access/v0`, and adds the standalone `review-run-attempt` sibling record to `review-journal/v0`.**

- Adds the proposed `approval-decision/v0` and `action-grant/v0` contract
  families (`schemas/approval-decision/v0/`, `schemas/action-grant/v0/`, shared
  assurance dimensions `user-presence`, `user-verification`, and
  `effect-reversibility`, shared signer-profile registry, normative standards
  `docs/standards/approval-decision-contract.md` and
  `docs/standards/action-grant-contract.md`, synthetic examples, single-fault
  schema rejects, and `scripts/test-action-grant-controls.py` wired into
  `lint-contracts-1`).
- Extends `data-acquisition/v0` with digest-pinned query parameter profiles
  (`parameter-profile.schema.json`), HTTPS-only `header` and `query` credential
  placement, and hardened executable paging (`offset_limit`, `cursor`,
  `link_next` with HTTP 2xx-only page commit, 429/5xx same-index retry, exact
  `body_raw` `page_digests`, strict JSON decoding, and `%`-encoded host
  refusal).
- Adds bounded no-follow recursive listing (`walk`) to `filesystem-access/v0`
  (`observed-relative-path.schema.json`, mandatory `max_entries` `0..131072`
  and `max_depth` `1..256`, handle-relative no-follow descent, explicit depth
  pruning, optional `observed_path` on eligible `walk` refusals, 17 declarative
  corpus cases, mutation witnesses, and native FIFO probes).
- Adds the standalone `review-run-attempt` (`v0`) sibling record to
  `review-journal/v0` (`review-run-attempt.schema.json` under `object_schemas`,
  preserving `review-manifest.schema.json` as `entry_schema`, portable
  allowlist, sensitivity/access-tier floors, 6 positive examples, 22 `ndiff=1`
  baseline/reject pairs, `scripts/validate-review-run-attempt-set.py`, and
  section 13 in `docs/standards/fierce-collaboration-review.md`).

All new and extended `v0` contract surfaces in this release remain `proposed` /
experimental; downstream consumers should pin the signed `v0.2.18` release tag
commit.

See [docs/releases/v0.2.18.md](docs/releases/v0.2.18.md).

---

## v0.2.17 (2026-12-02)

**Adds the proposed `process-catalog/v0` contract family with deterministic RFC 8785 canonical JSON exports for process signals, exit-code profiles, directional BSD `sysexits.h` mappings, lossy `128 + N` shell presentation, integrity manifest, conformance vectors, and fail-closed CI controls, and clarifies ephemeral publication environment variables in `RELEASE_CHECKLIST.md`.**

- Adds the proposed `process-catalog/v0` contract family
  (`schemas/process-catalog/v0/`, 4 closed Draft 2020-12 schemas, RFC 8785
  canonical JSON exports `signals.data.json`, `exit-codes.data.json`, and
  `MANIFEST.json` binding 31 artifacts and immutable upstream provenance, 36
  curated conformance vectors, 21 fail-closed negative control fixtures,
  byte-exact `scripts/gen-process-catalog.py`, and
  `scripts/test-process-catalog-controls.py` wired into `lint-contracts-1`).
- Clarifies ephemeral publication environment variables in
  `RELEASE_CHECKLIST.md`.

`process-catalog/v0` is `proposed`; Linux signal numbers cover standard
`amd64`/`arm64` ABIs only, Windows console-event mappings are labeled with
`convention: "fulmen-v1"` (not native support), and `128 + N` shell
presentation is strictly a lossy projection.

See [docs/releases/v0.2.17.md](docs/releases/v0.2.17.md).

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

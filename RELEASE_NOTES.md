# Release Notes

Current release notes for 3leaps Crucible. For complete history, see [CHANGELOG.md](CHANGELOG.md).

For detailed release content, see [docs/releases/](docs/releases/).

> **Note**: This file keeps the latest three releases. Earlier releases, back to
> v0.1.17 (the first public baseline), are in [CHANGELOG.md](CHANGELOG.md) and
> [docs/releases/](docs/releases/).

---

## v0.2.20 (2026-12-07)

**Amends `PDR-0008` and `ADR-0002` for dual Ed25519 and SLH-DSA-SHA2-128s (FIPS 205) minisign release pins and anchors, freezes the `approval-decision/v0` policy-exception maximum lifetime at `2592000` seconds, and pins Goneat `v0.6.11` and the `fulmen-toolbox` `v0.5.18` runner.**

- Amends `PDR-0008` in place (`status: "accepted"`) for
  one-current-key-per-algorithm minisign release identity (Ed25519 and
  SLH-DSA-SHA2-128s under FIPS 205), defining the three closed adoption states
  (`Ed25519-only`, `Dual`, and `SLH-DSA-only`) for repositories committing an
  own-release minisign pin, label-identified closed anchors (`gpg`, `minisign`,
  `minisign2`), the `minisign-public-blob-sha256-v1` + `key_algorithm` record
  contract with blob-validated legacy Ed25519 compatibility, fail-closed active
  pin verification (including version-and-digest-pinned minisign `2.0.0`+
  acquisition or refusal for standalone installers), dual third-party pin
  verification, and Ed25519-only plus dual appendix reference wordings; updates
  `ADR-0002` (`proposed`) with the tool-neutral `key_algorithm` subsection and
  clarifies `3leaps/crucible`'s current Ed25519-only posture in
  `docs/security/README.md`.
- Freezes the `approval-decision/v0` policy-exception contract maximum lifetime
  at `2592000` seconds (30 days, exact UTC span `expires_at - issued_at`),
  clamping policy overrides in `scripts/test-action-grant-controls.py` with
  exact `timedelta` comparison and five boundary controls.
- Pins Goneat `v0.6.11` and the `fulmen-toolbox` `v0.5.18` glibc runner by
  immutable index digest across `Makefile`, `.github/workflows/check.yml`, and
  `.github/workflows/release.yml`, updates published validator profile digests
  in the durable-record standards, and protects PDR-0013 byte-exact JSON and
  Markdown paths in `.goneatignore`.

`3leaps/crucible` itself remains in the Ed25519-only minisign pin state until a
SLH-DSA-capable checker release and minted organization key are published;
downstream implementers should pin the signed `v0.2.20` release tag commit.

See [docs/releases/v0.2.20.md](docs/releases/v0.2.20.md).

---

## v0.2.19 (2026-12-03)

**Adds `write_atomic_exclusive` to `filesystem-access/v0`, intersects `durable-runner/v0` retry backoff bands with the `SafeMaxInt` ceiling at finish time, and hardens `data-acquisition/v0` with 8-byte resolved-secret enforcement and byte-by-byte response secret-echo refusal.**

- Adds the bounded write-then-publish without replacement operation
  (`write_atomic_exclusive`) to `filesystem-access/v0` (mandatory `max_bytes`
  `0..67108864` / 64 MiB, `content_length`, optional SHA-256 `content_digest`
  preflight, optional `durability` `sync_data`/`sync_parent`, same-parent
  disjoint exclusive temporary staging, enforced no-replace publication,
  distinct `complete` / `published_cleanup_failed` /
  `published_durability_unmet` accepted outcomes with `leftover_path` and live
  `handle`, `unknown_mutation_outcome` support, 30 declarative corpus cases,
  307 schema controls, and 120 mutation witnesses).
- Intersects the `durable-runner/v0` retry backoff band with
  `[0, SafeMaxInt - t]` (inclusive) at the actual finish decision instant `t`
  alongside any earlier exclusive bound, permitting terminal `failed` when the
  intersection is empty (after cancellation and unresolved-effect precedence),
  adding the `retry.ceiling_cap` guard, `ceiling-cap-off-by-one` source mutant,
  and six new behavioral vectors (419 vectors, 123 guards).
- Hardens `data-acquisition/v0` credential resolution and paging responses with
  an 8 UTF-8 byte minimum resolved-secret length
  (`credential_resolution_failed`) and normative single-layer byte-by-byte
  secret-echo refusal across raw body bytes, decoded JSON keys/strings, cursor,
  and remaining next URL (14 new `walk_pages` vectors, 70 total).

All extended `v0` contract surfaces in this release remain `proposed` /
experimental; downstream consumers should pin the signed `v0.2.19` release tag
commit.

See [docs/releases/v0.2.19.md](docs/releases/v0.2.19.md).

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

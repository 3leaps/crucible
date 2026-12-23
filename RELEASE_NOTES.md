# Release Notes

Current release notes for 3leaps Crucible. For complete history, see [CHANGELOG.md](CHANGELOG.md).

For detailed release content, see [docs/releases/](docs/releases/).

> **Note**: This file keeps the latest three releases. Earlier releases, back to
> v0.1.17 (the first public baseline), are in [CHANGELOG.md](CHANGELOG.md) and
> [docs/releases/](docs/releases/).

---

## v0.2.25 (2026-12-23)

**Proposes `contract: inference-invocation/v0` (`DDR-0007`) to define a provider-neutral retry and audit boundary and external dialect-profile manifests; proposes `ADR-0024` to specify guarantee-driven Rust HTTP client selection and loopback qualification in place of implicit library defaults; and specifies wire byte-span verification, raw signer-registry file pins, and `confirm_each` execution-subject projections across `approval-decision/v0` and `action-grant/v0`.**

- **Honest inference dispatch certainty and modular external dialects (`contract: inference-invocation/v0`, `status: proposed`, `schemas/inference-invocation/v0/`, `DDR-0007`)**:
  defines separate terminal `status`, positive-evidence `dispatch` certainty (`not_sent`, `possibly_sent`, `response_received`), and host hand-off `attempts` (`0` or `1`) so callers can distinguish safe-to-retry pre-send failures from ambiguous mid-flight disconnects or answered calls, while keeping vendor wire formats in external packages indexed by `dialect_profile` manifests. Ships a closed entry union over `invocation.schema.json`, `outcome.schema.json` (with `outcome.profile` transport/dialect discriminator, `^http` prefix reserved to `"http-1.1"` in `v0`, and schema-enforced status, dispatch, attempt, and transport-binding combinations), and `dialect-profile.schema.json` (five required `contract_pins` artifact digests and name-pattern fact-source denylists); whole-document strict JSON parsing (inclusive of outcomes), input bounds (`INV-01`..`INV-07`), host hand-off obligations, ordered decision table (`DEC-01`..`DEC-18`), and the prose rule invalidating any dialect package whose manifest and specification or conformance vectors disagree (`semantic-validation.md`); the `http-1.1` transport profile (`transports/http-1.1.md`, `TR-HTTP-01`..`TR-HTTP-10`); portable result-schema subset (`output-schema-subset.md`); vendor-free synthetic HTTP and non-HTTP witnesses (`21` examples, `81` rejects, `4` self-controls); and profile-bound qualification controls (`scripts/test-inference-invocation-controls.sh`, `scripts/test-inference-invocation-controls.py`).
- **Guarantee-driven Rust HTTP client selection and loopback qualification (`ADR-0024`, `docs/decisions/ADR-0024-http-client-selection-and-qualification.md`, `status: proposed`)**:
  specifies explicit HTTP transport policies and loopback qualification obligations for Rust primitives and tools so that adopting clients do not inherit automatic retries, redirects, transparent decompression, or stale-pool recovery, without imposing async-runtime overhead on blocking callers or a forced fleet migration. Maps promised guarantees to Rust client shapes (`ureq` for bounded blocking calls, optional feature-gated `reqwest` on the caller's Tokio runtime for prompt silent-peer cancellation, and connection-owned transports such as direct `hyper` for connection-level proof), paired with explicit fail-secure policy configuration (verified `https` default, ambient proxy discovery disabled by default, identity encoding or incremental decoded-plus-wire `cap + 1` bounds, monotonic whole-exchange deadlines, and unconditional redirect/retry/stale-pool suppression on single-attempt clients).
- **Byte-exact wire verification, raw registry pinning, and `confirm_each` execution-subject conformance (`approval-decision/v0`, `action-grant/v0`)**:
  specifies byte-level rules and frozen offline vectors for JSON wire spans, vendored signer-registry pins, and `confirm_each` batch and single-mint execution subjects across `docs/standards/approval-decision-contract.md`, `docs/standards/action-grant-contract.md`, `schemas/approval-decision/v0/vectors/*`, `schemas/action-grant/v0/vectors/*`, and `scripts/test-action-grant-controls.py`. Promotes the `3leaps.action-grant-execution.v0` execution-subject projection for `confirm_each` admissions (per-batch `batch_objects` and `batch_bytes` multiplied by `batches` against run budgets, strict one-mint `1x1x0` enforcement before consumption on `issues-credential`, and `stale_plan` mismatch refusal), defines `signer_profile.digest` as the SHA-256 of the exact raw UTF-8 receiver-trusted registry file bytes, and defines embedded JSON wire byte-span extraction (`{`..`}` of `intent` or `payload`, refusing non-canonical inner bytes without normalization while keeping outer whitespace distinct from whole-record digests).

`inference-invocation/v0`, `ADR-0024`, `approval-decision/v0`, and
`action-grant/v0` remain `proposed`: `v0` shapes may change before promotion.
Downstream implementers and external dialect authors should pin the signed
`v0.2.25` release tag commit and published artifact digests.

See [docs/releases/v0.2.25.md](docs/releases/v0.2.25.md) and the non-normative
reader tours
[Using Bounded Inference Invocations and Qualified Transports](docs/guides/using-inference-invocation.md)
and
[Using Portable Approval Decisions and Action Grants](docs/guides/using-approval-decisions-and-action-grants.md).

---

## v0.2.24 (2026-12-21)

**Extends `contract: filesystem-access/v0` with non-blocking open-only regular-file handles (`open_regular`), root-relative no-follow leaf observations (`lookup`), opt-in `read_dir` entry metadata and `expected_directory_identity`, `131,072` `read_dir` `max_entries` ceiling parity with `walk`, required `kind`/`mtime`/`byte_length` on `stat`, unified `identity_mismatch`, and stepwise pre-open mutation controls.**

- Adds `open_regular` (non-blocking, no-follow regular-file open returning a
  held handle, `identity`, `byte_length`, `mtime`, and open-time
  `parent_identity` before reading content, with caller-owned subsequent read
  byte bounds) and `lookup` (root-relative no-follow leaf observation returning
  `kind`, `identity`, `mtime`, `byte_length` for regular files, and actual
  `parent_identity`, failing closed on final links under `no-links/v0` and
  observing them without expansion under `containment/v0`) to
  `filesystem-access/v0` (`docs/standards/filesystem-access.md`,
  `schemas/filesystem-access/v0/`,
  `docs/decisions/ADR-0020-filesystem-access-contract.md`).
- Adds opt-in `read_dir` entry metadata (`metadata: true`,
  `read_dir_entry_metadata` capability-report flag, and `directory_identity`),
  pre-enumeration `expected_directory_identity` verification ahead of
  `max_entries`, raises the `read_dir` `max_entries` and accepted `entries`
  ceiling from `65,536` to `131,072` (matching `walk`), clarifies `walk` and
  metadata `read_dir` refusal ordering, documents held-versus-observed identity
  continuity rules in F6, and unifies expected-identity mismatches across
  `open_root` and `read_dir` under `policy_denied` / `identity_mismatch`.
- Announces three observable breaking changes for pinned `filesystem-access/v0`
  adopters: accepted `stat` results now require `kind`, `mtime`, and (for
  regular-file handles) `byte_length`; `open_root` `expected_identity`
  mismatches refuse with `policy_denied` / `identity_mismatch` instead of
  `io_error`; and `walk` with `include_identity: true` and
  `capabilities.no_xdev: true` refuses a depth-pruned mount point with
  `policy_denied` / `cross_device`. Expands conformance controls to 433 schema
  controls, 16 native Unix probes, 168 logical cases (including stepwise
  `runtime.pre_open` + `runtime.mutations` cases and F8 Windows native runner
  ancestor-rename handling), and 204 mutation witnesses.

`filesystem-access/v0` remains `proposed` / experimental: `v0` shapes may change
before promotion. Downstream implementers should pin the signed `v0.2.24`
release tag commit.

See [docs/releases/v0.2.24.md](docs/releases/v0.2.24.md).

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

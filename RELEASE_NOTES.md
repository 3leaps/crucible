# Release Notes

Current release notes for 3leaps Crucible. For complete history, see [CHANGELOG.md](CHANGELOG.md).

For detailed release content, see [docs/releases/](docs/releases/).

> **Note**: This file keeps the latest three releases. Earlier releases, back to
> v0.1.17 (the first public baseline), are in [CHANGELOG.md](CHANGELOG.md) and
> [docs/releases/](docs/releases/).

---

## v0.2.26 (2026-12-29)

**Proposes `contract: yaml-jcs-rfc8785/v0` (`scheme: jcs-rfc8785-v0`, `ADR-0025`) to specify an implementation-neutral single-document YAML 1.2.2 Core Schema projection onto RFC 7493 I-JSON and RFC 8785 JCS canonical UTF-8 bytes; proposes `contract: capability-registry/v0` (`EPR-0006`) to index atomic technical capabilities, contract requirements, and static repository reuse/exception checks; and extends `approval-decision/v0` with the `evidence_disposition` decision kind, `evidence-decision-companion/v0` subject profile, and digest-pinned `canondocs 0.2.0` CI JCS cross-tests.**

- **Implementation-neutral YAML 1.2.2 Core to RFC 8785 JCS projection (`contract: yaml-jcs-rfc8785/v0`, `status: proposed`, `docs/standards/yaml-jcs-rfc8785-projection.md` `status: draft`, `ADR-0025`, `schemas/yaml-jcs-rfc8785/v0/`)**:
  defines profile scheme `jcs-rfc8785-v0` over YAML 1.2.2 (2021-10-01) Core Schema, RFC 7493 (I-JSON), RFC 8785 (JCS), and SHA-256 with fixed `max_depth = 64` along the expanded container path, single-document stream cardinality (`empty_stream`, `multi_document_stream`), merge-key rejection (`merge_key_rejected`, reserving `jcs-rfc8785-v0-merge-apply`, `jcs-rfc8785-v0-ndjson`, and `jcs-rfc8785-v0-array` outside `v0` conformance), operational budget-stop separation (`too_large` as `"not evaluated"`), and two-stage five-phase twelve-kind refusal evaluation (`stream` whole-stream scan and document-cardinality gate with no requirement to construct or alias-expand documents of a refused stream, followed on the single admitted `document` by earliest-phase-wins at a single node and any applicable violation across distinct nodes). Ships `59` byte-exact derived cases (`20` `accept`, `39` `refuse`), `6` negative schema rejects, `8` self-controls, and offline JCS stage controls (`scripts/test-yaml-jcs-rfc8785-controls.py`) without bundling a YAML parser or claiming conformance for any implementation.
- **Foundation capability registry and static reuse/exception hygiene gate (`contract: capability-registry/v0`, `status: proposed`, `EPR-0006`, `config/capabilities/registry.yaml`, `docs/catalog/capabilities.md`, `schemas/capability-registry/v0/`)**:
  indexes atomic technical capabilities, provider availability across Go, Rust, Python, and TypeScript, and contract-to-capability requirements (`registry.schema.json` supporting `foundation` and additive `overlay` registries), extends `docs/standards/repository-classes.md` (`v0.1.4`) with the `.fulmen/repo.yaml` `capabilities` declaration and four decision-record-backed exception grounds (`missing_language`, `cgo_boundary`, `provider_unreleased`, `deliberate_independence`, validated standalone via `repo-capabilities.schema.json`), adds non-normative `3leaps/canonprims` provider notes to RFC 8785-citing standards, and ships the offline static hygiene checker and controls (`scripts/capability-check.py`, `scripts/test-capability-registry-controls.py`: `24` `R1`..`R4` controls, `5` schema rejects, `5` RFC 8785 oracle golden vectors; static CI/declaration gate rather than runtime qualification).
- **Evidence-disposition decisions, companion subject profile, and digest-pinned JCS CI cross-tests (`approval-decision/v0`, `docs/standards/approval-decision-contract.md`, `schemas/approval-decision/v0/evidence-decision-companion.schema.json`, `scripts/test-action-grant-controls.py`)**:
  adds the `evidence_disposition` decision kind (documented as a coordinated `v0` closed-enum expansion leaving existing `v0` domain strings, canonical bytes, `config/approval-decision/signer-profiles.json`, `review-decision-companion.schema.json`, and prior vectors unchanged) and `evidence-decision-companion/v0` subject profile (`3leaps.evidence-disposition.v0` framed JCS preimage, raw schema digest `sha256:834f4c119be069165eddc4fcb1f577e8d520a0123a19290e212c7973b1c57f5a`, no `countersignature_refs`, granting no `action-grant/v0` execution authority). Enforces mandatory `policy_ref` and closed bidirectional `decision_kind` / `purpose` / `subject.profile_id` pairing (`stale_plan` on cross-kind substitution in either direction), `{id, digest}` pins for producer-owned `endpoint_establishment` and `declared_intent` records with unconditional commitment binding, a closed `digest` | `keyed` `content_commitment` union, separate verifier-derived `deciding_actor_kind` and `content_equality` outputs with zero evidentiary weight on inbound unsigned `assessment`, asymmetric offline `no_decision` verification, `5` examples, `6` schema rejects (`29` total), `5` canonical `.ndjson` wire vectors, and digest-pinned `canondocs 0.2.0` CI JCS cross-tests across `.github/workflows/check.yml` and `.github/workflows/release.yml` (`proof_model: synthetic_offline_binding`, `runtime_qualification: none`).

`yaml-jcs-rfc8785/v0`, `ADR-0025`, `capability-registry/v0`, `EPR-0006`,
`approval-decision/v0`, `action-grant/v0`, and `inference-invocation/v0`
remain `proposed` / `draft`: `v0` shapes may change before promotion, and all
five `v0.2.25` `inference-invocation/v0` external dialect-profile pins remain
unchanged at `v0.2.26`. Downstream implementers should pin the signed `v0.2.26`
release tag commit and published artifact digests.

See [docs/releases/v0.2.26.md](docs/releases/v0.2.26.md).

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

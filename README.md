# 3leaps Crucible

![Version: 0.2.26](https://img.shields.io/badge/version-0.2.26-blue)
![Lifecycle: Beta](https://img.shields.io/badge/lifecycle-beta-blue)
![License: MIT + CC0](https://img.shields.io/badge/license-MIT%20%2B%20CC0-blue)
![Check](https://github.com/3leaps/crucible/actions/workflows/check.yml/badge.svg)

**The common ground for uncommon tools.**

> **Beta**: Crucible's standards are stable enough to reference and adopt. Individual schemas are versioned independently and may still sit at `v0/` (see [Schemas](#schemas)) — those can change; pin to a commit if you need stability. Feedback and issues welcome.

Standards that scale down as gracefully as they scale up. Crucible is the lightweight baseline for 3leaps open source—practical conventions for coding, commits, observability, and AI-assisted development that work for solo projects and multi-repo ecosystems alike.

---

## What is Crucible?

A crucible is a vessel for transformation—where raw materials become refined output. In the 3leaps ecosystem, Crucible holds the foundational standards that shape consistent, high-quality tooling across all projects.

This repository is the **Single Source of Truth (SSOT)** for technical standards shared across:

- **3leaps tools** - CLI utilities, libraries, and applications
- **Adopting repositories** - Projects that extend or adopt 3leaps standards

Intentionally lightweight—no sync machinery, no runtime code. Just clear standards you can reference or clone.

## Quick Start

### Canonical source (GitHub)

The canonical home for all standards is this repository:

```
https://github.com/3leaps/crucible/  (browse or raw files)
```

> A hosted docs site at `crucible.3leaps.dev` is **planned**.
> Until it's live, use GitHub as the canonical source.

### Local Fallback

When network access is unavailable, clone
[`3leaps/crucible`](https://github.com/3leaps/crucible) as a sibling of the
consuming repository:

```bash
# From the consuming repository
git clone https://github.com/3leaps/crucible.git ../crucible

# Reference via relative path
../crucible/docs/coding/baseline.md
```

This catalog is `3leaps/crucible`. Other GitHub organizations also publish a
repository named `crucible` (for example
[`fulmenhq/crucible`](https://github.com/fulmenhq/crucible)). Use the
org-qualified URL above so the sibling named `crucible` is this catalog.

**Convention**: 3leaps tools check for `../crucible/` as a fallback when GitHub is unreachable.

### Access Priority

| Priority  | Source                       | Use Case                           |
| --------- | ---------------------------- | ---------------------------------- |
| 1         | `github.com/3leaps/crucible` | Canonical source (web + raw files) |
| 2         | `../crucible/`               | Local sibling (offline)            |
| (planned) | `crucible.3leaps.dev`        | Hosted docs site                   |

This is a **reference-based model**—we don't sync standards into repositories. For artifacts your code or CI depends on at runtime (schemas, config templates), create local copies with documented provenance. See [Getting Started](docs/getting-started.md) for details.

## Repository Structure

```
3leaps/crucible/
├── config/                    # Configuration data (YAML/JSON, schema-validated)
│   ├── agentic/
│   │   └── roles/             # AI agent role prompts (25 definitions)
│   ├── approval-decision/     # Shared signer-profile registry (proposed)
│   ├── capabilities/          # Public capability registry and contract requirements
│   ├── classifiers/
│   │   └── dimensions/        # Classifier dimension definitions (18 dimensions)
│   └── release/               # Tagger identity, release definition, and decernor archive digest
├── docs/                      # Standards documentation
│   ├── catalog/               # Reusable templates and indexes
│   │   ├── capabilities.md    # Public capability catalog and reuse guidance
│   │   ├── classifiers/       # Classifier dimension catalog
│   │   └── roles/             # Role prompt documentation
│   ├── coding/
│   │   ├── baseline.md        # Output hygiene, exit codes, timestamps, errors
│   │   ├── go.md              # Go coding standards
│   │   ├── python.md          # Python coding standards
│   │   ├── rust.md            # Rust coding standards
│   │   └── typescript.md      # TypeScript coding standards
│   ├── decisions/             # Decision & governance records (the *DR family)
│   ├── guides/                # Run-books and adoption guides
│   ├── releases/              # Detailed release notes per version
│   ├── security/              # Public release keys and the verifier guide
│   ├── operations/
│   │   ├── ci-baseline.md     # CI/CD patterns and gotchas
│   │   └── upstream-sync-guide.md  # How to vendor crucible content
│   ├── repository/
│   │   ├── makefile-minimum.md  # Essential make targets
│   │   ├── commit-style.md      # Commit message conventions
│   │   ├── frontmatter.md       # Document metadata standards
│   │   ├── agents.md            # AI agent collaboration pattern
│   │   └── agent-identity.md    # AI contribution attribution
│   ├── observability/
│   │   └── logging-baseline.md  # Logging levels, streams, format
│   ├── sop/                   # Standard operating procedures (mandatory)
│   │   └── stream-output.md   # stdout/stderr discipline for CLI tools
│   └── standards/             # Classification + portable contracts
├── schemas/                   # JSON schemas for validation
│   ├── action-grant/v0/       # Signed delegated action grants, admission, and effect receipts (proposed)
│   ├── application-control/v0/  # Portable application control and observation (proposed)
│   ├── approval-decision/v0/  # Portable signed approval/denial decisions and floor exceptions (proposed)
│   ├── capability-registry/v0/  # Capability registry and repo declaration block (proposed)
│   ├── agentic/v0/            # Role prompt schema
│   ├── ailink/v0/             # AILink prompt/response schemas
│   ├── auth/v0/               # Session artifact schema
│   ├── classifiers/v0/        # Classifier meta-schemas, agent interface schemas
│   ├── coverage-attestation/v0/  # Coverage attestation (proposed)
│   ├── agent-wait/v0/         # Portable agent wait/poll contract
│   ├── data-artifact/v0/      # Portable data artifact contract
│   ├── sourcerender/v0/       # Evidence-backed reductions and domain profiles (proposed)
│   ├── org-roster/v0/         # Organisational parties, units, memberships, reporting, availability (proposed)
│   ├── authority-delegation/v0/ # Standing delegations, escalation policies, deterministic resolution (proposed)
│   ├── structure-profile/v0/  # Content-free document structure profiles (proposed)
│   ├── data-acquisition/v0/   # Source policy, acquisition scope and registration (proposed)
│   ├── durable-index/v0/      # Object-inventory snapshots, observation plans (proposed)
│   ├── durable-queue/v0/      # At-least-once queue envelope, ledger, profile (proposed)
│   ├── durable-record/v0/     # Revisioned record, journal, receipt, stratum profile (proposed)
│   ├── durable-record/v1/     # Retained records with use restrictions (proposed)
│   ├── durable-runner/v0/     # Task identity, transitions, journaled recovery profile (proposed)
│   ├── filesystem-access/v0/  # Held-root access, containment profiles, capability reports (proposed)
│   ├── forge-infra/v0/        # Forge capabilities, provider profiles, authority bindings
│   ├── foundation/v0/         # Lifecycle phases, release phases, types
│   ├── identity-evidence/v0/  # Scoped identity observations, assessments and wire profiles (proposed)
│   ├── identity-evidence-request/v0/ # Request envelope wrapping observation-only identity-evidence/v0 reports (proposed)
│   ├── inference-invocation/v0/ # Bounded invocation, outcome, dispatch certainty (proposed)
│   ├── inference-path-taxonomy/v0/ # Parties, model pins, and declared paths (proposed)
│   ├── process-catalog/v0/    # Platform process signals, exit-code profiles, and mappings (proposed)
│   ├── process-run/v0/        # Local process telemetry/control (proposed)
│   ├── record-collection/v0/  # Ordered/set collections of durable-record/v1 pins (proposed)
│   ├── recurrence/v0/         # RFC 5545 recurrence rule subset and corpus (proposed)
│   ├── project-work/v0/       # Ready packets, project state, work ledger (draft)
│   ├── seat-spheres/v0/       # Seat function and per-subject spheres rolled into one seat view (draft)
│   ├── review-journal/v0/     # Relied-upon review evidence (draft)
│   ├── segmented-snapshot/v0/ # Immutable snapshot publication and verification (proposed)
│   ├── service-job/v0/        # Portable service job contract
│   └── yaml-jcs-rfc8785/v0/   # YAML 1.2.2 Core to RFC 8785 JCS projection and derived cases (proposed)
├── keys/                      # Fingerprints of the release public keys
└── scripts/                   # Release and automation scripts
```

## For Developers

### Prerequisites

**bun is required** for 3leaps development:

```bash
# Install bun
curl -fsSL https://bun.sh/install | bash

# Or via Homebrew
brew install oven-sh/bun/bun
```

### Bootstrap

```bash
make bootstrap   # Install sfetch, goneat, bun deps, and foundation tools
make check       # Run all quality checks
make fmt         # Format all files
```

### Quality Gates

| Tool     | Purpose           | Files                      |
| -------- | ----------------- | -------------------------- |
| prettier | Formatting        | `*.md`, `*.json`           |
| yamlfmt  | Formatting        | `*.yaml`, `*.yml`          |
| yamllint | Linting           | `*.yaml`, `*.yml`          |
| goneat   | Schema validation | `schemas/**/*.json`        |
| goneat   | Config validation | `config/agentic/**/*.yaml` |

All checks run via `make check` and in GitHub Actions on PR/push.

Key targets:

- `make lint-schemas` — Validate JSON schemas against meta-schemas
- `make lint-config` — Validate role YAML files against role-prompt schema
- `make check-byte-exact` — Verify byte-exact repository data (`schemas/**`, `config/**`, `keys/**`, committed public keys) against committed blobs and `.gitattributes` (PDR-0013)

## AI Agent Roles

Baseline role prompts for AI-assisted development sessions. Each role shapes how an agent approaches work through context engineering. Roles carry a **tier** — default guidance that adopting repos may re-tier: **core** (always-on spine), **supplemental** (adopt by need), **deprecated** (retired). See [PDR-0003](docs/decisions/PDR-0003-role-portfolio-tiering.md) and [PDR-0014](docs/decisions/PDR-0014-agentic-roles-update-and-consolidation.md).

| Role           | Tier         | Category   | Purpose                                               |
| -------------- | ------------ | ---------- | ----------------------------------------------------- |
| `devlead`      | core         | agentic    | Implementation, architecture                          |
| `devrev`       | core         | review     | Code review, four-eyes audit                          |
| `secrev`       | core         | review     | Security analysis                                     |
| `cxotech`      | core         | governance | Strategic fulcrum, brief/ADR approval                 |
| `entarch`      | core         | governance | Technology-side architecture coherence                |
| `uxdev`        | supplemental | agentic    | Interactive experience implementation                 |
| `analyst`      | supplemental | analytics  | Evidence and decision-ready findings                  |
| `advisor`      | supplemental | consulting | Strategic diagnosis, options, and engagement guidance |
| `watcher`      | supplemental | automation | Bounded monitoring and escalation                     |
| `delegate`     | supplemental | governance | Privileged, compartmented assistance                  |
| `projectmgr`   | supplemental | governance | Land a stated unit of work with exact state and GO    |
| `infoarch`     | supplemental | agentic    | Documentation, schemas                                |
| `dataeng`      | supplemental | analytics  | Data architecture, pipelines, lineage                 |
| `mediaeng`     | supplemental | agentic    | Audio, video, graphics, DSP, and render pipelines     |
| `creative`     | supplemental | agentic    | Musical, visual, motion, and editorial craft          |
| `prodmktg`     | supplemental | marketing  | Product positioning and messaging                     |
| `devsecops`    | supplemental | automation | Security/provenance tooling and grant-bounded secops  |
| `dispatch`     | supplemental | governance | Low-privilege estate routing and floor watch          |
| `opslead`      | supplemental | governance | Operating procedures and seat/surface lifecycles      |
| `qa`           | deprecated   | review     | Retired — use `devrev` + task acceptance              |
| `deliverylead` | deprecated   | governance | Retired — use `projectmgr`                            |
| `cicd`         | deprecated   | automation | Retired — use `devlead` + `devsecops`                 |
| `strategist`   | deprecated   | consulting | Retired — use `advisor`                               |
| `secops`       | deprecated   | automation | Retired — use `devsecops` (custody mode)              |
| `releng`       | deprecated   | automation | Retired — use `devlead` + `devsecops` + `projectmgr`  |

See [config/agentic/roles/README.md](config/agentic/roles/README.md) for full catalog and usage.

**Schema**: Roles validate against [`role-prompt.schema.json`](schemas/agentic/v0/role-prompt.schema.json)

## The 3 Leaps Repository Ecosystem

[3 Leaps](https://3leaps.net) maintains `3leaps/crucible` as a lightweight standards baseline for 3leaps projects and adopting repositories.

```
                    ┌─────────────────────────────────────────┐
                    │            3leaps/crucible              │
                    │      (lightweight baseline standards)   │
                    └─────────────────────────────────────────┘
                                        │
           ┌────────────────────────────┼────────────────────────────┐
           │                            │                            │
           ▼                            ▼                            ▼
   ┌───────────────┐           ┌───────────────┐            ┌───────────────┐
   │    3leaps     │           │   adopting    │            │  downstream   │
   │    tools      │           │ repositories  │            │implementations│
   │               │           │               │            │               │
   │  CLI tools    │           │  linked docs  │            │  local rules  │
   │  libraries    │           │  vendored     │            │  adapters     │
   │  policies     │           │  schemas      │            │  extensions   │
   └───────────────┘           └───────────────┘            └───────────────┘
```

### Relationship to Other Repositories

This repository **directly informs** 3leaps projects and can be **referenced by** adopting repositories.

#### 3leaps Org Foundation Layer

| Repository             | Purpose                      | Scope                                      |
| ---------------------- | ---------------------------- | ------------------------------------------ |
| `3leaps/crucible`      | Technical standards baseline | Coding, tooling, observability, AI roles   |
| `3leaps/oss-policies`  | Governance & legal           | Licenses, contributor agreements, security |
| `3leaps/sfetch`        | Secure downloader            | Zero-trust binary fetcher with signatures  |
| `3leaps/seekable-zstd` | Compression library          | Random access + parallel decompression     |

#### Adopting Repositories

| Relationship       | Purpose                                  | Typical Use                           |
| ------------------ | ---------------------------------------- | ------------------------------------- |
| Direct reference   | Link to the public standard              | Standards apply as written            |
| Vendored artifacts | Copy schemas or docs with provenance     | CI reliability or offline use         |
| Local extension    | Add stricter rules for a specific domain | Repo-specific requirements stay local |

## Design Principles

1. **Minimal** - Only what's needed, nothing more
2. **Practical** - Real patterns from real projects
3. **Reference-friendly** - Easy to link, easy to clone
4. **Extensible** - Baseline patterns can be adopted or extended locally

## Schemas

### Experimental snapshot contract

The [segmented-snapshot contract](docs/standards/segmented-snapshot-contract.md)
and [conformance cases](docs/standards/segmented-snapshot-conformance.md) define
a proposed immutable-snapshot companion to data-artifact, with an experimental
[schema bundle and semantic controls](schemas/segmented-snapshot/v0/README.md). See
[ADR-0011](docs/decisions/ADR-0011-segmented-snapshot-contract.md).

### Experimental durable queue contract

The [durable-queue contract](docs/standards/durable-queue-contract.md) defines
a proposed at-least-once queue: envelope, fenced leases, an append-only ledger
with fold rules, capability profiles and a wire binding, independent of
storage engine, with an experimental
[schema bundle, reject pairs and vectors](schemas/durable-queue/v0/README.md).
See [ADR-0012](docs/decisions/ADR-0012-durable-queue-contract.md).

### Experimental durable record contract

The [durable-record contract](docs/standards/durable-record-contract.md) defines
proposed engine-neutral record storage: stable record identity, exact
digest-pinned revisions, digest-bound bodies, provenance and retention intent,
keyed idempotent writes with typed receipts and reconciliation, an append-only
journal, and a stratum profile that declares durability and supported deletion
scope. An experimental
[schema bundle and reject fixtures](schemas/durable-record/v0/README.md) accompany it.
See [ADR-0013](docs/decisions/ADR-0013-durable-record-contract.md).

The [durable-record v1 contract](docs/standards/durable-record-v1-contract.md)
adds holds that block serving, export and reuse of a record while keeping it
readable for authorized audit. A continuation stream that re-records another
stream's content stays unservable until a journaled review shows its
restrictions are current. It is a new major contract version; v0 is
unchanged and there is no automatic migration. Its
[schemas and logical vectors](schemas/durable-record/v1/README.md) qualify no
store. See [ADR-0019](docs/decisions/ADR-0019-durable-record-tombstoning.md).

### Proposed SourceRender contract

The [SourceRender Contract](docs/standards/sourcerender-contract.md) describes how to trace a reader observation through one or more transforms to acquired source bytes. The [proposed v0 schemas and examples](schemas/sourcerender/v0/README.md) cover domain profiles, caller briefs, evidence, observations, and review.

### Proposed Org Roster contract

The [Org Roster Contract](docs/standards/org-roster-contract.md) defines portable, effective-dated records for organisational parties, units, memberships, reporting lines, and coarse unavailability windows. The [proposed v0 schemas and examples](schemas/org-roster/v0/README.md) validate standalone under Draft 2020-12.

### Proposed Authority Delegation contract

The [Authority Delegation Contract](docs/standards/authority-delegation-contract.md) defines bounded delegation grants, ordered escalation policies, deterministic candidate eligibility, and durable step progression over a companion `org-roster/v0` roster. The [proposed v0 schemas, examples, and normative vectors](schemas/authority-delegation/v0/README.md) validate offline under Draft 2020-12 `id-strict` resolution.

### Proposed structure profile contract

The [Structure Profile Contract](docs/standards/structure-profile-contract.md) describes a content-free report of a document's structure that a person can share when the document itself is confidential. The [proposed v0 schema, examples and controls](schemas/structure-profile/v0/README.md) make the guarantee checkable: a valid profile cannot carry text, URLs, names or digests. See [ADR-0023](docs/decisions/ADR-0023-structure-profile-contract.md).

### Experimental data acquisition contract

The [Data Acquisition Contract](docs/standards/data-acquisition-contract.md)
defines proposed source-policy, selected-scope and shared-capacity registration
boundaries. The [schema family and synthetic controls](schemas/data-acquisition/v0/README.md)
separate shape and semantic acceptance from runtime authority qualification.
See [ADR-0014](docs/decisions/ADR-0014-data-acquisition-contract.md).

### Proposed recurrence rule contract

The [Recurrence Rule Contract](docs/standards/recurrence-rule-contract.md)
defines a canonical JSON form for a frozen RFC 5545 RRULE subset, normative
expansion semantics including DST gaps and overlaps, and a
[conformance corpus](schemas/recurrence/v0/README.md) pinned by digest to
IANA tzdb 2026e.

### Draft durable index contract

The [durable-index design](docs/standards/durable-index-contract.md) specializes
segmented snapshots with object inventory rows, observation plans, scoped coverage
and successor rules. The [initial schemas and logical vectors](schemas/durable-index/v0/README.md)
are design controls; the [conformance requirements](docs/standards/durable-index-conformance.md)
identifies the remaining physical corpus and adoption gates. See
[ADR-0017](docs/decisions/ADR-0017-durable-index-contract.md).

### Proposed identity evidence and assurance

The [identity evidence contract](docs/standards/identity-evidence-contract.md)
describes scoped identity observations and assessments, including software-only
environments and optional hardware providers (see also the non-normative reader
tour [Using Identity Evidence Reports](docs/guides/using-identity-evidence-reports.md)).
Its [classifier family](docs/standards/identity-assurance-classification.md)
separates identity binding, key custody, execution isolation and platform
evidence. A [draft schema and logical corpus](schemas/identity-evidence/v0/README.md)
— including host and process identifier/declaration profiles and contract-authored
vectors — checks vocabulary and necessary evidence relationships; it does not
qualify native providers or cryptographic verification. The companion
[identity evidence request contract](docs/standards/identity-evidence-request-contract.md)
([DDR-0005](docs/decisions/DDR-0005-identity-evidence-request-contract-boundary.md),
[schemas/identity-evidence-request/v0/](schemas/identity-evidence-request/v0/README.md))
wraps an unmodified observation-only report with issuer freshness, explicit
audience, binding self-description, and optional session-key possession proof
metadata.

### Draft agent interface classifiers and profiles

Draft [agent interface classifiers](docs/standards/agent-interface-classification.md)
describe one agent interaction along separate dimensions: session lifecycle
relationship, selected entrypoint, carrier per connection hop, and
evidence-derived adapter confidence. A companion
[profile standard](docs/standards/agent-interface-profiles.md) declares per-hop
protocol stacks, execution and context continuity, and distinct delivery,
execution and cursor-commit signals. Values and profiles describe interfaces;
they confer no authority.

### Experimental filesystem access contract

The [filesystem access contract](docs/standards/filesystem-access.md) defines
root-relative names, held-root containment and no-links profiles, bounded read,
write-publish, and listing/walk operations alongside open-only regular-file
handles (with caller-owned read bounds) and root-relative leaf observations,
typed errors and per-operation capability claims. Its
[schema bundle and declarative cases](schemas/filesystem-access/v0/README.md)
provide logical controls; runtime enforcement and adversarial platform
qualification remain the responsibility of adopters. See
[ADR-0020](docs/decisions/ADR-0020-filesystem-access-contract.md).

### Experimental durable runner contract

The [durable runner contract](docs/standards/durable-runner-contract.md)
defines task identity, closed task and attempt transitions, single-authority
journaled recovery, independent durability properties and supplied schedules.
Its [schema bundle, reject pairs and vectors](schemas/durable-runner/v0/README.md)
provide logical controls; runtime, cloud and sealed qualification remain the
responsibility of adopters. See
[ADR-0021](docs/decisions/ADR-0021-durable-runner-contract.md).

### Proposed inference path taxonomy and bounded invocation

Teams calling inference providers need stable names for declared routes without
confusing them with runtime telemetry, and need failed calls to distinguish
safe-to-retry pre-send refusals from ambiguous mid-flight disconnects or
completed provider answers. The
[inference path taxonomy](schemas/inference-path-taxonomy/v0/README.md)
(`contract: inference-path-taxonomy/v0`) defines vendor-neutral records for
parties, model families, exact source-native model pins, and declared path
identities (never evidence of where execution actually ran). Companion
[`contract: inference-invocation/v0`](schemas/inference-invocation/v0/README.md)
([DDR-0007](docs/decisions/DDR-0007-inference-outcome-dimensions-and-evidence-boundary.md))
models one bounded, tool-free structured-output request, separates terminal
`status`, positive-evidence `dispatch` certainty (`not_sent`, `possibly_sent`,
`response_received`), and host hand-off `attempts` (`0` or `1`), and indexes
external vendor dialect packages through release-pinned `dialect_profile`
manifests so provider churn stays out of foundation schemas. Companion
[ADR-0024](docs/decisions/ADR-0024-http-client-selection-and-qualification.md)
pairs those wire rules with guarantee-driven Rust HTTP client selection and
out-of-process loopback qualification in prims and tools (`ureq`, `reqwest`,
and connection-owned transports such as `hyper`). See the non-normative reader
tour
[Using Bounded Inference Invocations and Qualified Transports](docs/guides/using-inference-invocation.md).
In-tree synthetic profiles provide vendor-free offline schema and
profile-binding controls; live provider adapters and HTTP client stacks require
independent qualification.

### Proposed portable approval decisions and action grants

High-consequence automation needs portable signed evidence of who approved or denied
an exact immutable subject without trusting UI notification relays, stacking
partial permissions, or silently normalizing untrusted JSON on the wire. The
[Portable Approval Decision Contract](docs/standards/approval-decision-contract.md)
(`approval-decision/v0`) defines receiver-sealed requests, signed `allow` /
`deny` decisions, review-disposition and evidence-disposition companions, finite
revocable ceremony-floor exceptions, and the shared
[signer-profile registry](config/approval-decision/signer-profiles.json)
(pinned by exact raw file-byte SHA-256, alongside the additive draft
[composite ML-DSA-65 + Ed25519 profile](docs/standards/composite-mldsa65-ed25519-profile.md)).
The companion [Action Grant Contract](docs/standards/action-grant-contract.md)
(`action-grant/v0`) evaluates one signed delegated grant per run—covering
digest-pinned executable adapters, typed in-process operations, and single-mint
credential issuance—with serialized budget consumption, deterministic
`3leaps.action-grant-execution.v0` confirmation subjects under `confirm_each`,
and explicit applied/withheld/unknown effect receipts (see the non-normative
reader tour
[Using Portable Approval Decisions and Action Grants](docs/guides/using-approval-decisions-and-action-grants.md)).
The [approval-decision](schemas/approval-decision/v0/README.md) and
[action-grant](schemas/action-grant/v0/README.md) schema bundles and frozen
`.ndjson` wire vectors check strict byte-span and projection rules offline
using synthetic proof placeholders; real cryptographic signature vectors per
active signer profile and runtime serialization qualification remain adoption
and promotion responsibilities.

### Proposed YAML to RFC 8785 JCS projection

Signing and content-addressing YAML configuration files require one
implementation-neutral rule defining which YAML streams are admitted, how
resolved values map to JSON, and which refusal code wins when multiple rules
fail. [YAML Projection to RFC 8785 Canonical Bytes](docs/standards/yaml-jcs-rfc8785-projection.md)
(`scheme: jcs-rfc8785-v0`, [ADR-0025](docs/decisions/ADR-0025-yaml-jcs-rfc8785-projection-contract.md))
composes YAML 1.2.2 Core Schema, RFC 7493 (I-JSON), RFC 8785 (JCS), and SHA-256
with fixed `max_depth = 64` on the expanded container path, single-document
cardinality, merge-key rejection, and a two-stage five-phase twelve-kind refusal
vocabulary (`stream` -> `document`, keeping operational `too_large` budget stops
separate from profile refusals). Its
[schema bundle and byte-exact derived cases](schemas/yaml-jcs-rfc8785/v0/README.md)
verify the JCS stage offline without bundling a YAML parser or claiming
conformance for any implementation.

### Proposed capability registry and reuse declarations

Multi-repository ecosystems need an explicit, machine-checkable map from atomic
technical capabilities and portable contracts to existing public providers so
new libraries and tools reuse tested primitives rather than silently
reimplementing them. [EPR-0006](docs/decisions/EPR-0006-capability-reuse-and-explicit-exceptions.md)
establishes capability reuse and four decision-record-backed exception grounds
(`missing_language`, `cgo_boundary`, `provider_unreleased`, and
`deliberate_independence`), paired with the public foundation capability
registry [`config/capabilities/registry.yaml`](config/capabilities/registry.yaml),
the human-readable [Capability Catalog](docs/catalog/capabilities.md), the
[proposed `capability-registry/v0` schema bundle](schemas/capability-registry/v0/README.md)
(covering `foundation` and additive `overlay` registries plus the
`.fulmen/repo.yaml` `capabilities` sub-block in
[`docs/standards/repository-classes.md`](docs/standards/repository-classes.md)),
and the offline checker [`scripts/capability-check.py`](scripts/capability-check.py).

### Published schema assets

JSON schemas normally carry a canonical `$id` under the
`schemas.3leaps.dev` namespace:

```
https://schemas.3leaps.dev/<topic>/v0/<schema>.schema.json
```

Portable companion contracts may instead use a hostless `contract:` logical
identifier. The schema registry remains the retrieval origin; retrieval address
does not replace logical identity. See
[ADR-0007](docs/decisions/ADR-0007-separate-documentation-and-schema-registry-origins.md).

> A hosted endpoint at that domain is **planned**. Until then,
> fetch schemas from GitHub (raw) and vendor a pinned copy with documented provenance —
> see the per-family schema READMEs.

**Version convention** (asset-level maturity, independent of the repository's lifecycle):

- `v0/` — Unstable. May change without notice.
- `v1.0.0/`, `v2.0.0/`, etc. — Stable. Follows semantic versioning with deprecation notices.

A `v0/` schema can change regardless of the repo's lifecycle phase. Pin to a specific git commit (and SHA256) if you need stability.

## Contributing

Standards evolve. To propose changes:

1. Open an issue describing the need
2. Reference existing Crucible patterns where applicable
3. Keep it simple - repo-specific complexity belongs in the adopting repository

See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

## Policies

- Security policy and reporting: [SECURITY.md](SECURITY.md)
- Verifying a release (signed tag only; no checksum files): [docs/security/README.md](docs/security/README.md);
  maintainers release with [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md)
- Code of conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- Governance policies: [3leaps/oss-policies](https://github.com/3leaps/oss-policies)

## License

Dual-licensed (`(MIT AND CC0-1.0)`): [CC0-1.0](LICENSE-CC0) for documentation, schemas, role prompts, and standards; [MIT](LICENSE) for code and automation. See [NOTICE](NOTICE) for the scope boundary and trademark notice.

---

**Version**: See [VERSION](VERSION) | **Status**: Building in public

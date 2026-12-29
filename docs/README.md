# 3leaps Standards Documentation

Lightweight, practical standards for 3leaps open source tools.

**New here?** Start with [Getting Started](getting-started.md).

## Categories

### [Coding](coding/)

Language-agnostic coding standards covering output hygiene, error handling, exit codes, and timestamps.

- [baseline.md](coding/baseline.md) - Core conventions all tools must follow

### [Repository](repository/)

Repository structure, automation, and collaboration patterns.

- [makefile-minimum.md](repository/makefile-minimum.md) - Required make targets
- [commit-style.md](repository/commit-style.md) - Commit message format
- [attribution-footer.md](repository/attribution-footer.md) - Footer check, hook, and GitHub Action
- [secure-commits.md](repository/secure-commits.md) - Security-sensitive commit policy
- [frontmatter.md](repository/frontmatter.md) - Document frontmatter metadata
- [agents.md](repository/agents.md) - AI agent collaboration
- [agent-identity.md](repository/agent-identity.md) - AI contribution attribution

### [Observability](observability/)

Logging, metrics, and operational visibility.

- [logging-baseline.md](observability/logging-baseline.md) - Logging fundamentals

### [Operations](operations/)

Operational guides for maintainers and implementers.

- [ci-baseline.md](operations/ci-baseline.md) - CI/CD patterns and gotchas
- [upstream-sync-guide.md](operations/upstream-sync-guide.md) - Vendoring crucible content

### [Guides](guides/)

Run-books and adoption guides — the mechanics companion to the standards.

- [fierce-collaboration-review-card.md](guides/fierce-collaboration-review-card.md) - The minimum conforming relied-upon review on one page
- [running-a-fierce-collaboration-review.md](guides/running-a-fierce-collaboration-review.md) - Executable steps for the fierce-collaboration review standard
- [composing-a-review-panel.md](guides/composing-a-review-panel.md) - Assembling review seats and panels: the five-layer composition model, harness classes, framing blocks, and preflight
- [using-the-forge-infrastructure-contract.md](guides/using-the-forge-infrastructure-contract.md) - Reader tour of `forge-infra/v0`: information model, seven lanes, and sibling contracts
- [agentic-interface-adoption.md](guides/agentic-interface-adoption.md) - Adopting the role catalog and attribution baseline
- [multi-org-github-cli-auth.md](guides/multi-org-github-cli-auth.md) - GitHub CLI auth across orgs
- [per-tree-capability-boundary.md](guides/per-tree-capability-boundary.md) - Observable per-tree capability boundaries for Profile B libraries
- [durable-record-timestamp-source-precision.md](guides/durable-record-timestamp-source-precision.md) - Recording upstream timestamp source precision alongside `durable-record/v1` envelopes
- [using-identity-evidence-reports.md](guides/using-identity-evidence-reports.md) - Reader tour of `identity-evidence/v0`: Identity Evidence Reports, scoped identifiers vs. bare UUIDs, host/process change behavior, and declarations
- [using-inference-invocation.md](guides/using-inference-invocation.md) - Reader tour of `inference-invocation/v0`, `inference-path-taxonomy/v0`, `DDR-0007`, and `ADR-0024`: dispatch certainty for retry policy, external dialect manifests, and guarantee-qualified Rust HTTP clients
- [using-approval-decisions-and-action-grants.md](guides/using-approval-decisions-and-action-grants.md) - Reader tour of `approval-decision/v0` and `action-grant/v0`: verifiable approval evidence, bounded single-grant execution, ceremony floors, and byte-exact wire verification

### [SOP](sop/)

Standard operating procedures - mandatory policies.

- [stream-output.md](sop/stream-output.md) - stdout/stderr discipline for tool chainability

### [Standards](standards/)

Cross-cutting classification standards for data and artifacts, plus contract standards shared across tools.

- [auth-session-artifact.md](standards/auth-session-artifact.md) - Non-secret auth session metadata contract (acquirer ⇄ inspector)
- [agent-wait-contract.md](standards/agent-wait-contract.md) - Portable wait/poll contract for one aggregate waiter per consuming seat
- [application-control-contract.md](standards/application-control-contract.md) - Portable application discovery, control, observation, and evidence contract
- [classifiers-framework.md](standards/classifiers-framework.md) - How the classifiers system fits together (docs + config + schemas)
- [data-acquisition-contract.md](standards/data-acquisition-contract.md) - Proposed upstream policy, acquisition scope, and shared-capacity registration contract
- [sourcerender-contract.md](standards/sourcerender-contract.md) - Proposed source-grounded evidence lineage, caller briefs, domain observations, and edition review contract
- [org-roster-contract.md](standards/org-roster-contract.md) - Proposed organisational parties, units, memberships, reporting lines, and availability contract
- [authority-delegation-contract.md](standards/authority-delegation-contract.md) - Proposed standing delegation grants, escalation policies, and deterministic resolution contract
- [structure-profile-contract.md](standards/structure-profile-contract.md) - Proposed content-free document structure profile contract
- [data-artifact-contract.md](standards/data-artifact-contract.md) - Portable artifact, representation, catalog, provenance, and protection contract
- [filesystem-access.md](standards/filesystem-access.md) - Proposed held-root filesystem access profiles, names, capabilities and recipe controls
- [durable-index-contract.md](standards/durable-index-contract.md) - Proposed object-inventory snapshots, observation plans, and successor rules
- [durable-index-conformance.md](standards/durable-index-conformance.md) - Durable-index design controls, physical corpus, and adoption gates
- [durable-queue-contract.md](standards/durable-queue-contract.md) - Proposed at-least-once queue envelope, leases with fencing, ledger, and capability profiles
- [durable-runner-contract.md](standards/durable-runner-contract.md) - Proposed task identity, closed transitions, single-authority journaled recovery, independent durability properties and supplied schedules
- [durable-record-contract.md](standards/durable-record-contract.md) - Proposed revisioned record and journal semantics, keyed idempotent writes, and stratum profiles
- [durable-record-v1-contract.md](standards/durable-record-v1-contract.md) - Experimental retained-record tombstoning and export restrictions
- [forge-infrastructure-contract.md](standards/forge-infrastructure-contract.md) - Seven-lane forge capability, authority, resolution, and assurance contract
- [historical-manifest-list.md](standards/historical-manifest-list.md) - Normative byte format, exclusion reasons, and golden fixture for `HISTORICAL-MANIFESTS.v1.ndjson` (PDR-0008 §2.13)
- [identity-evidence-contract.md](standards/identity-evidence-contract.md) - Portable observations, provenance, and scoped assurance assessments for hosts, workloads, and keys (draft)
- [identity-evidence-request-contract.md](standards/identity-evidence-request-contract.md) - Portable request envelope wrapping an unmodified observation-only `identity-evidence/v0` report with issuer freshness, audience, and optional possession proof (draft)
- [approval-decision-contract.md](standards/approval-decision-contract.md) - Proposed portable signed approval/denial decisions, receiver-sealed requests, shared signer profiles, and scoped floor exceptions
- [action-grant-contract.md](standards/action-grant-contract.md) - Proposed signed delegated action grants, `confirm_each` execution-subject projections, serialized consumption, and effect receipts
- [composite-mldsa65-ed25519-profile.md](standards/composite-mldsa65-ed25519-profile.md) - Proposed RFC 10073 composite ML-DSA-65 + Ed25519 proof-suite and raw key-representation profile
- [inference-invocation/v0](../schemas/inference-invocation/v0/) - Bounded structured-output invocation, terminal outcome, and dispatch certainty (proposed)
- [inference-path-taxonomy/v0](../schemas/inference-path-taxonomy/v0/) - Parties, model pins, and declared inference paths (proposed)
- [repository-classes.md](standards/repository-classes.md) - Repository classes (prims, bolts, wits, voys, pressers): who calls it, per-class checks, prim profiles and sibling dependencies (draft)
- [recurrence-rule-contract.md](standards/recurrence-rule-contract.md) - Proposed RFC 5545 recurrence rule subset, expansion semantics, and pinned conformance corpus
- [yaml-jcs-rfc8785-projection.md](standards/yaml-jcs-rfc8785-projection.md) - Proposed single-document YAML 1.2.2 Core Schema projection onto RFC 7493 I-JSON and RFC 8785 JCS canonical bytes (draft)
- [secret-surface-boundaries.md](standards/secret-surface-boundaries.md) - Value-free control, MCP and graphical surfaces, isolated secret input and local custody (draft)
- [service-job-contract.md](standards/service-job-contract.md) - Portable catalog, digest-bound submit, and job lifecycle contract
- [project-work-contract.md](standards/project-work-contract.md) - Portable ready-packet, project-state, control-record, and progress-ledger contract
- [seat-spheres-model.md](standards/seat-spheres-model.md) - Seat function and per-subject spheres: relations, default decision rights, rollup rules, RACI mapping, and relation to project-work (draft)
- [data-artifact-contract-examples.md](standards/data-artifact-contract-examples.md) - Source-neutral stress cases and producer adoption preview template
- [data-sensitivity-classification.md](standards/data-sensitivity-classification.md) - Sensitivity levels (UNKNOWN, 0-6)
- [volatility-classification.md](standards/volatility-classification.md) - Update cadence (static → streaming)
- [access-tier-classification.md](standards/access-tier-classification.md) - Distribution control (public → eyes-only)
- [retention-lifecycle-classification.md](standards/retention-lifecycle-classification.md) - Retention periods
- [schema-stability-classification.md](standards/schema-stability-classification.md) - Schema evolution
- [volume-tier-classification.md](standards/volume-tier-classification.md) - Data scale (tiny → massive)
- [velocity-mode-classification.md](standards/velocity-mode-classification.md) - Processing patterns (batch/streaming)

**Domain-scoped (opt-in, not universal baseline):**

- [data-engineering/data-pipeline-principles.md](standards/data-engineering/data-pipeline-principles.md) - Durable data-pipeline engineering principles (28 across 5 axes; EPR-class)
- [agent-interface-classification.md](standards/agent-interface-classification.md) - Agent session, entrypoint, carrier and adapter-confidence dimensions (draft)
- [agent-interface-profiles.md](standards/agent-interface-profiles.md) - Agent interface profiles: per-hop protocols, continuity and signal mappings (draft)
- [identity-assurance-classification.md](standards/identity-assurance-classification.md) - Identity binding, key custody, execution isolation, and platform evidence dimensions (draft)

### [Decisions](decisions/)

Decision and governance records (ADR / PDR / …) — see the [decisions index](decisions/README.md) and the [`*DR` family standard](repository/decision-records.md).

- [ADR-0001](decisions/ADR-0001-schema-config-versioning.md) - Schema and config versioning
- [ADR-0002](decisions/ADR-0002-keymaterial-fingerprint-portable-contract.md) - Key-material fingerprint contract as a portable schema (proposed)
- [ADR-0003](decisions/ADR-0003-decision-record-taxonomy.md) - Decision & governance record taxonomy (the \*DR family)
- [ADR-0008](decisions/ADR-0008-project-work-contract.md) - Portable project-work companion contract (proposed)
- [ADR-0009](decisions/ADR-0009-forge-infrastructure-contract.md) - Neutral forge capabilities and curated provider profiles (proposed)
- [ADR-0010](decisions/ADR-0010-application-control-contract.md) - Portable application control and observation contract (proposed)
- [ADR-0024](decisions/ADR-0024-http-client-selection-and-qualification.md) - HTTP client selection by required guarantee, with qualification obligations (proposed)
- [ADR-0025](decisions/ADR-0025-yaml-jcs-rfc8785-projection-contract.md) - YAML projection to RFC 8785 canonical bytes as a foundation contract (proposed)
- [DDR-0001](decisions/DDR-0001-application-control-data-contract.md) - Application control data contract (proposed)
- [DDR-0007](decisions/DDR-0007-inference-outcome-dimensions-and-evidence-boundary.md) - Inference outcome dimensions and the dispatch evidence boundary (proposed)
- [SecDR-0001](decisions/SecDR-0001-application-controller-authority.md) - Application controller authority (proposed)
- [SecDR-0002](decisions/SecDR-0002-secret-surface-non-disclosure-and-input-isolation.md) - Secret surface non-disclosure and input isolation (proposed)
- [PDR-0001](decisions/PDR-0001-adopt-data-pipeline-principles.md) - Adopt the data-pipeline engineering principles
- [EPR-0006](decisions/EPR-0006-capability-reuse-and-explicit-exceptions.md) - Capability reuse and explicit exceptions (proposed)

### [Catalog](catalog/)

Reusable templates and reference materials.

- [capabilities.md](catalog/capabilities.md) - Public capability registry, provider trees, contract-pin mapping, and reuse exceptions
- [roles/](catalog/roles/) - Role catalog and [active-role selection guide](catalog/roles/active-roles.md)
- [classifiers/](catalog/classifiers/) - Index of classifier dimensions and sources

### [Releases](releases/)

Current release documentation — see [RELEASE_NOTES.md](../RELEASE_NOTES.md) for the rolling summary and [CHANGELOG.md](../CHANGELOG.md) for full history.

- [v0.2.25.md](releases/v0.2.25.md) - Bounded inference invocations (`DDR-0007`), guarantee-qualified Rust HTTP client selection (`ADR-0024`), and byte-exact approval/grant conformance vectors
- [v0.2.24.md](releases/v0.2.24.md) - `filesystem-access/v0` open-only regular-file handles, no-follow `lookup`, metadata `read_dir`, and stepwise mutation controls
- [v0.2.23.md](releases/v0.2.23.md) - `authority-delegation/v0`, content-free `structure-profile/v0` (`ADR-0023`), and agentic role catalog consolidation (`PDR-0014`)

## Design Principles

1. **Minimal** - Only what's needed, nothing more
2. **Practical** - Real patterns from real projects
3. **Reference-friendly** - Easy to link, easy to clone
4. **Extensible** - Baseline patterns can be adopted or extended locally

## Canonical URLs

> The hosted docs site is **planned** (targeted v0.1.x). Today, the canonical source is
> this repository (GitHub). The planned canonical web paths are:

| Document                 | URL                                                                       |
| ------------------------ | ------------------------------------------------------------------------- |
| Getting Started          | `crucible.3leaps.dev/getting-started`                                     |
| Coding Baseline          | `crucible.3leaps.dev/coding/baseline`                                     |
| Makefile Minimum         | `crucible.3leaps.dev/repository/makefile-minimum`                         |
| Commit Style             | `crucible.3leaps.dev/repository/commit-style`                             |
| Secure Commits           | `crucible.3leaps.dev/repository/secure-commits`                           |
| Frontmatter              | `crucible.3leaps.dev/repository/frontmatter`                              |
| Agents                   | `crucible.3leaps.dev/repository/agents`                                   |
| AI Attribution           | `crucible.3leaps.dev/repository/agent-identity`                           |
| Logging Baseline         | `crucible.3leaps.dev/observability/logging-baseline`                      |
| CI/CD Baseline           | `crucible.3leaps.dev/operations/ci-baseline`                              |
| Stream Output            | `crucible.3leaps.dev/sop/stream-output`                                   |
| Auth Session Artifact    | `crucible.3leaps.dev/standards/auth-session-artifact`                     |
| Application Control      | `crucible.3leaps.dev/standards/application-control-contract`              |
| Forge Infrastructure     | `crucible.3leaps.dev/standards/forge-infrastructure-contract`             |
| Using Forge Infra        | `crucible.3leaps.dev/guides/using-the-forge-infrastructure-contract`      |
| Data Sensitivity         | `crucible.3leaps.dev/standards/data-sensitivity-classification`           |
| Classifiers Framework    | `crucible.3leaps.dev/standards/classifiers-framework`                     |
| Volatility               | `crucible.3leaps.dev/standards/volatility-classification`                 |
| Access Tier              | `crucible.3leaps.dev/standards/access-tier-classification`                |
| Retention Lifecycle      | `crucible.3leaps.dev/standards/retention-lifecycle-classification`        |
| Schema Stability         | `crucible.3leaps.dev/standards/schema-stability-classification`           |
| Volume Tier              | `crucible.3leaps.dev/standards/volume-tier-classification`                |
| Velocity Mode            | `crucible.3leaps.dev/standards/velocity-mode-classification`              |
| Data Pipeline Principles | `crucible.3leaps.dev/standards/data-engineering/data-pipeline-principles` |
| Role Catalog             | `crucible.3leaps.dev/catalog/roles`                                       |
| Classifiers Catalog      | `crucible.3leaps.dev/catalog/classifiers`                                 |

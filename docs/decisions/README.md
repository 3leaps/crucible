# Decisions

This directory is **this repo's chosen home** for decision and governance records.
The record types, naming, and lifecycle are defined by the shared standard —
[Decision & Governance Records: the `*DR` family](../repository/decision-records.md),
ratified by [ADR-0003](ADR-0003-decision-record-taxonomy.md). The standard mandates
**no** storage location; `docs/decisions/` is simply the home this repo picked.

## Decision Types

The normative type set lives in the [`*DR` family standard](../repository/decision-records.md):
the full vocabulary is `{ADR, DDR, SecDR, PDR, EPR}`. The types in active use in
this lane:

| Prefix | Type                          | Scope                                                              |
| ------ | ----------------------------- | ------------------------------------------------------------------ |
| ADR    | Architecture Decision Record  | System architecture, patterns, structure                           |
| DDR    | Design / Data Decision Record | API design, schema design, interface choices                       |
| SecDR  | Security Decision Record      | Security controls, threat mitigations                              |
| PDR    | Process Decision Record       | Ways-of-working, governance, standard-set adoption                 |
| EPR    | Engineering Principle Record  | Durable engineering principles that arbitrate a standing trade-off |

## Naming Convention

`<TYPE>-<NNNN>-<kebab-slug>.md` — 4-digit, zero-padded, **per type** (each type numbers
independently, repo-global per type). See the standard for the full rule.

Examples:

- `ADR-0001-schema-config-versioning.md`
- `DDR-0001-classifier-dimension-schema.md`
- `SecDR-0001-secrets-handling.md`

## Status Values

- **proposed** - Under discussion
- **accepted** - Approved and in effect
- **superseded** - Replaced by a later record (see its `Superseded-by:`)
- **rejected** - Considered but not adopted
- **withdrawn** - Pulled by its author before acceptance

## Index

| ID                                                                            | Title                                                                        | Status   | Date       |
| ----------------------------------------------------------------------------- | ---------------------------------------------------------------------------- | -------- | ---------- |
| [ADR-0001](ADR-0001-schema-config-versioning.md)                              | Schema and Config Versioning with v0 and SemVer                              | accepted | 2026-01-22 |
| [ADR-0002](ADR-0002-keymaterial-fingerprint-portable-contract.md)             | Key-Material Fingerprint Contract as a Portable Schema                       | proposed | 2026-06-09 |
| [ADR-0003](ADR-0003-decision-record-taxonomy.md)                              | Decision & Governance Record Taxonomy (the \*DR family)                      | accepted | 2026-06-29 |
| [ADR-0004](ADR-0004-coverage-attestation-contract.md)                         | Coverage Attestation as a Companion Portable Contract                        | proposed | 2026-07-02 |
| [ADR-0005](ADR-0005-operation-record-classification.md)                       | Operation-Record Classification Standard                                     | proposed | 2026-07-02 |
| [ADR-0006](ADR-0006-process-run-contract.md)                                  | Local Process Telemetry & Control as a Companion Portable Contract           | proposed | 2026-07-06 |
| [ADR-0007](ADR-0007-separate-documentation-and-schema-registry-origins.md)    | Separate Crucible Documentation and Schema Registry Origins                  | proposed | 2026-08-19 |
| [ADR-0008](ADR-0008-project-work-contract.md)                                 | Portable Project Work as a Companion Contract                                | proposed | 2026-08-21 |
| [ADR-0009](ADR-0009-forge-infrastructure-contract.md)                         | Separate Neutral Forge Capabilities from Curated Provider Profiles           | proposed | 2026-08-27 |
| [ADR-0010](ADR-0010-application-control-contract.md)                          | Application Control and Observation as a Portable Contract                   | proposed | 2026-09-06 |
| [ADR-0011](ADR-0011-segmented-snapshot-contract.md)                           | Immutable Segmented Snapshots as a Companion Contract                        | proposed | 2026-09-30 |
| [ADR-0012](ADR-0012-durable-queue-contract.md)                                | Durable Queue as a Portable Contract with Engine-Neutral Conformance         | proposed | 2026-10-11 |
| [ADR-0013](ADR-0013-durable-record-contract.md)                               | Durable Record as a Portable Contract with Declared Stratum Guarantees       | proposed | 2026-10-12 |
| [ADR-0014](ADR-0014-data-acquisition-contract.md)                             | Data Acquisition Policy and Planning as a Portable Contract                  | proposed | 2026-10-17 |
| [ADR-0017](ADR-0017-durable-index-contract.md)                                | Durable Object Inventories as a Segmented Snapshot Profile                   | proposed | 2026-10-18 |
| [ADR-0018](ADR-0018-prims-multi-language-commitment.md)                       | Prims Carry a Multi-Language Commitment and May Depend on Sibling Prims      | accepted | 2026-10-25 |
| [ADR-0019](ADR-0019-durable-record-tombstoning.md)                            | Durable Record Tombstoning with Retained Audit History                       | proposed | 2026-10-20 |
| [ADR-0020](ADR-0020-filesystem-access-contract.md)                            | Filesystem Access Through Qualified Held-Root Profiles                       | proposed | 2026-11-13 |
| [ADR-0021](ADR-0021-durable-runner-contract.md)                               | Durable Runner as a Portable Contract with a Core-First Mode Set             | proposed | 2026-11-20 |
| [ADR-0022](ADR-0022-org-roster-and-authority-delegation-contracts.md)         | Separate Org Roster and Authority Delegation as Companion Proposed Contracts | proposed | 2026-12-11 |
| [ADR-0023](ADR-0023-structure-profile-contract.md)                            | Content-Free Structure Profiles as a Portable Contract                       | proposed | 2026-12-11 |
| [ADR-0024](ADR-0024-http-client-selection-and-qualification.md)               | HTTP client selection by required guarantee, with qualification obligations  | proposed | 2026-12-09 |
| [ADR-0025](ADR-0025-yaml-jcs-rfc8785-projection-contract.md)                  | YAML projection to RFC 8785 canonical bytes as a foundation contract         | proposed | 2026-12-23 |
| [DDR-0001](DDR-0001-application-control-data-contract.md)                     | Application Control Data Contract                                            | proposed | 2026-09-06 |
| [DDR-0002](DDR-0002-segmented-snapshot-identity-and-evidence.md)              | Segmented Snapshot Identity and Evidence                                     | proposed | 2026-09-30 |
| [DDR-0003](DDR-0003-portable-path-serialization-at-tool-boundaries.md)        | Portable Path Serialization at Tool Boundaries                               | proposed | 2026-10-02 |
| [DDR-0004](DDR-0004-durable-index-row-and-plan-encoding.md)                   | Durable Index Row and Plan Encoding                                          | proposed | 2026-10-18 |
| [DDR-0005](DDR-0005-identity-evidence-request-contract-boundary.md)           | Identity Evidence Request as a Separate Envelope Contract                    | proposed | 2026-11-30 |
| [DDR-0006](DDR-0006-org-roster-identifiers-and-invariants.md)                 | Org Roster Identifiers, Structural Invariants, and Closed Vocabularies       | proposed | 2026-12-11 |
| [DDR-0007](DDR-0007-inference-outcome-dimensions-and-evidence-boundary.md)    | Inference Outcome Dimensions and the Dispatch Evidence Boundary              | proposed | 2026-12-09 |
| [SecDR-0001](SecDR-0001-application-controller-authority.md)                  | Application Controller Authority                                             | proposed | 2026-09-06 |
| [SecDR-0002](SecDR-0002-secret-surface-non-disclosure-and-input-isolation.md) | Secret Surface Non-Disclosure and Input Isolation                            | proposed | 2026-11-13 |
| [PDR-0001](PDR-0001-adopt-data-pipeline-principles.md)                        | Adopt the Data-Pipeline Engineering Principles                               | accepted | 2026-06-29 |
| [PDR-0002](PDR-0002-worktree-per-task.md)                                     | One git worktree per concurrent task                                         | accepted | 2026-06-29 |
| [PDR-0003](PDR-0003-role-portfolio-tiering.md)                                | Role portfolio tiering: core, supplemental, deprecated                       | accepted | 2026-06-29 |
| [PDR-0004](PDR-0004-release-publication-gate.md)                              | The signed tag authorizes publication; CI verifies and publishes             | accepted | 2026-07-17 |
| [PDR-0005](PDR-0005-adopt-fierce-collaboration-review.md)                     | Adopt the fierce-collaboration multi-agent review process                    | proposed | 2026-07-23 |
| [PDR-0006](PDR-0006-shipping-charter.md)                                      | Crucible ships no consumer-linked code                                       | accepted | 2026-07-28 |
| [PDR-0007](PDR-0007-curate-role-catalog.md)                                   | Curate the role catalog around proven decision boundaries                    | accepted | 2026-08-19 |
| [PDR-0008](PDR-0008-release-public-identity-in-tree.md)                       | Release public identity is committed, checked by one tool, bound explicitly  | accepted | 2026-10-22 |
| [PDR-0010](PDR-0010-verified-immutable-release-publication.md)                | Verify staged assets before immutable release publication                    | accepted | 2026-10-23 |
| [PDR-0011](PDR-0011-verified-package-registry-publication.md)                 | Authorize package registry publication against the verified final archive    | proposed | 2026-10-23 |
| [PDR-0012](PDR-0012-publishing-qualification-claims-from-presser-evidence.md) | Publishing qualification claims from presser evidence                        | proposed | 2026-11-22 |
| [PDR-0013](PDR-0013-byte-exact-repository-data.md)                            | Byte-exact repository data is declared and verified by Git                   | proposed | 2026-11-23 |
| [PDR-0014](PDR-0014-agentic-roles-update-and-consolidation.md)                | Update and consolidate the agentic role catalog                              | accepted | 2026-12-15 |
| [EPR-0001](EPR-0001-published-artifact-dependency-integrity.md)               | Published Artifacts Carry an Integral Dependency Graph                       | accepted | 2026-07-22 |
| [EPR-0002](EPR-0002-verification-gate-integrity.md)                           | Gates Assert on Resolved State and Are Proven Able to Fail                   | accepted | 2026-07-20 |
| [EPR-0003](EPR-0003-claim-integrity.md)                                       | Durable Claims Assert on What Exists and Move When It Moves                  | proposed | 2026-07-27 |
| [EPR-0004](EPR-0004-publication-surfaces-preserve-domains-of-concern.md)      | Publication Surfaces Preserve Domains of Concern                             | proposed | 2026-08-19 |
| [EPR-0005](EPR-0005-test-evidence-independence.md)                            | Test Evidence Is Independent of the Implementation It Judges                 | proposed | 2026-10-09 |
| [EPR-0006](EPR-0006-capability-reuse-and-explicit-exceptions.md)              | Capability Reuse and Explicit Exceptions                                     | proposed | 2026-12-23 |

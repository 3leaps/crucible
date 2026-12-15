---
id: "PDR-0014"
title: "Update and consolidate the agentic role catalog"
status: "accepted"
date: "2026-12-15"
last_updated: "2026-12-15"
deciders:
  - "@3leapsdave"
scope: "Crucible foundation / reusable agentic role catalog"
tags:
  - "process"
  - "roles"
  - "governance"
  - "agentic"
relates-to:
  - "PDR-0003 role portfolio tiering"
  - "PDR-0007 curate role catalog"
  - "role-prompt schema v0"
---

# PDR-0014: Update and Consolidate the Agentic Role Catalog

## Status

**Accepted.** Updates the portfolio assignments and operating boundaries
recorded in [PDR-0007](PDR-0007-curate-role-catalog.md) while preserving
PDR-0007's decision history and
[PDR-0003](PDR-0003-role-portfolio-tiering.md)'s tier semantics.

## Context

Continued multi-repository adoption of the role catalog exposed three places
where portfolio tiering and role boundaries needed adjustment: `entarch`
operates as part of the default spine alongside `cxotech`, several `draft`
roles have enough operating evidence to move to `approved`, and three
overlapping role clusters (`advisor`/`strategist`, `devsecops`/`secops`, and
`releng`) created routing and grant-boundary ambiguity.

## Decision

### 1. Five-role core spine (`entarch` → `core`)

Promote `entarch` from `tier: supplemental` to `tier: core`, forming a
five-role default core spine: `cxotech`, `entarch`, `devlead`, `devrev`, and
`secrev`.

Per PDR-0003, `tier` remains default adoption guidance — not a measure of
authority, not a requirement to run a resident process, and not a new
mandatory panel seat or approval gate. Downstream repositories retain local
re-tiering freedom.

### 2. Promote proven roles on operating evidence

Promote `analyst`, `opslead`, and `projectmgr` from `draft` to `approved` for
ordinary adoption. Leave `watcher`, `delegate`, and newly consolidated role
definitions (`advisor`, `devsecops`) at `draft` until operating evidence
supports approval.

### 3. Consolidate overlapping roles and enforce mode and grant boundaries

Apply the following routing and boundary rules across the active catalog:

- **`advisor` / `strategist`:** Consolidate strategic diagnosis, options,
  foresight, and engagement advisory under `advisor` (`draft`), deprecating
  `strategist` (`replaced_by: [advisor]`). Keep `analyst` distinct for
  evidence collection and reproducible findings.
- **`dispatch` / `opslead`:** Keep `dispatch` scoped to low-privilege live
  routing, floor watch, handoff health, and coordination-tool operation; keep
  written operating procedures, seat/identity lifecycle records, and
  operating-convention baselines under `opslead` (holding no secrets and
  handing live credential revocation to an authorized custodian or human
  maintainer).
- **`devsecops` / `secops`:** Consolidate under `devsecops` (`draft`) with
  two strictly separated operating modes:
  - **Engineering mode (default):** zero live secrets, zero private keys,
    zero standing access, and no custodianship grant. Owns repository
    security tooling, CI gates, and signing and provenance control
    engineering.
  - **Custody mode (explicit grant only):** live-asset operation requires an
    explicit, revocable asset-custodianship grant naming the exact assets,
    environments, operations, expiry, and audit requirements. Prior grants
    issued for deprecated `secops` do **not** transfer by rename and must be
    explicitly re-issued. A seat holding an active custody grant must not
    author or modify repository controls protecting assets covered by that
    grant while the grant is in force. Independent security assessment and
    residual-risk separation remain with `secrev` and human maintainers.
- **`releng` and `cicd`:** Deprecate `releng`
  (`replaced_by: [devlead, devsecops, projectmgr]`) and flatten `cicd`'s
  `replaced_by` to `[devlead, devsecops]`. Route release-graph and workflow
  work to `devlead`, signing and provenance control engineering to
  `devsecops` (engineering mode), and multi-repository release coordination
  to `projectmgr`. Live signing, release tagging, and publication remain
  exclusively with human maintainers or an explicitly authorized grant
  holder.

### 4. Data compartmentalization boundary

Raw or sensitive source data stays on authorized `dataeng` seats;
implementation seats (`devlead`, `uxdev`) receive sanitized briefs or
synthetic fixtures generally and interact with confidential data only under a
named, revocable, instance-specific procedure approved by the operator. For
example, such a procedure may be necessary in analytics pipelines where
certain development requires access to production datasets or details about
live data. An exception governs access only: raw, confidential, or production
data still never enters a `devlead` or `uxdev` repository working tree. The
security or compliance review seat that owns that boundary (`secrev`, or the
organization's designated compliance reviewer) must confirm that any exception
is in force and consistent with the organization's documented policies.

## Consequences

### Positive

- The default core spine reflects multi-repository architectural practice
  without adding mandatory ceremony or changing approval authority.
- Consolidations remove overlapping seats while preserving explicit
  custody-grant separation and independent `secrev` review.
- Data compartmentalization states a practical default while making
  operator-approved exceptions auditable by review and compliance streams.

### Costs

- Downstream repositories and operator rosters referencing `strategist`,
  `secops`, or `releng` must migrate to the active replacement slugs and
  re-issue any required custody grants explicitly.
- Newly consolidated `advisor` and `devsecops` definitions remain `draft`
  and require field review before approval.

## Acceptance

- All canonical role prompts validate against `role-prompt.schema.json`.
- Zero active roles escalate to themselves or to any deprecated role slug.
- Every deprecated role carries `status: deprecated`, `tier: deprecated`,
  active-only `replaced_by` targets, and no independent `outputs` or
  `authority`.
- `devsecops` states engineering-vs-custody mode separation, non-inheritance
  of legacy `secops` grants, no self-modification of controls under an active
  custody grant, and independent `secrev` review directly in the role prompt.
- Catalog indexes, adoption guides, and attribution standards reflect the
  updated active and deprecated sets.

## Revision History

| Date       | Status Change | Summary                                                                             | Updated By  |
| ---------- | ------------- | ----------------------------------------------------------------------------------- | ----------- |
| 2026-12-15 | → accepted    | Update and consolidate the agentic role catalog and data compartmentalization rules | @3leapsdave |

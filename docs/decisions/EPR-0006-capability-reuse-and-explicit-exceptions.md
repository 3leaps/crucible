---
id: "EPR-0006"
title: "Reuse registered capabilities and declare exceptions explicitly"
status: "proposed"
date: "2026-12-23"
last_updated: "2026-12-23"
deciders:
  - "@3leapsdave"
  - "entarch"
scope: "Crucible foundation / repository classes and dependency reuse"
tags: ["reuse", "capabilities", "dependencies", "prims", "exceptions"]
relates-to:
  - "crucible ADR-0018 (multi-language prims)"
  - "crucible EPR-0001 (published artifact dependency integrity)"
  - "crucible EPR-0002 (verification gate integrity)"
  - "crucible EPR-0005 (test evidence independence)"
  - "docs/standards/repository-classes.md"
---

# EPR-0006: Reuse Registered Capabilities and Declare Exceptions Explicitly

## Status

**Proposed.** Companion artifacts:
[`schemas/capability-registry/v0/`](../../schemas/capability-registry/v0/README.md),
[`config/capabilities/registry.yaml`](../../config/capabilities/registry.yaml),
[`docs/standards/repository-classes.md`](../standards/repository-classes.md),
and `scripts/capability-check.py`.

## Context

When a multi-repository catalog builds shared primitives—such as canonical JSON
serialization, Core YAML loading, durable record journals, recurrence expansion,
or held-root filesystem access—re-implementing an existing primitive inside a
consuming library or tool multiplies subtle behavioral divergence, weakens
conformance guarantees, and hides maintenance debt.

Code review of a pull-request diff reliably evaluates what was added, not which
existing dependency is **absent** from a package manifest. Prose reminders alone
do not catch an omitted dependency when an author does not consult the catalog
before writing code.

Conversely, legitimate cases exist where a consumer cannot or must not import a
registered provider: a target language binding may not yet be published, a
pure-Go tree cannot link a `cgo` binding, a provider may not yet have a public
tagged release, or an upstream contract oracle or qualification harness must
remain independent of the library under test
([EPR-0005](EPR-0005-test-evidence-independence.md)).

## Principle

**A repository that needs a registered foundation capability MUST either depend
on and import the registered provider in every applicable language tree or
record a reviewed exception in `.fulmen/repo.yaml` backed by an in-repository
decision record.**

1. **Determine capability obligations from observable declarations, not source
   heuristics:**
   - **Contract-derived obligations:** Pinning a Crucible contract version makes
     a repository an implementer of that contract by default and binds it to the
     capabilities that contract requires in the capability registry. A
     repository that only vendors fixtures for a contract without implementing
     it MUST declare `fixtures_only` with a reviewed reason.
   - **Manifest-derived obligations:** A package manifest MUST NOT adopt a
     third-party package listed as `replaces` by a registered capability
     provider unless covered by a reviewed exception, and `.fulmen/repo.yaml`
     `leaf` and `capabilities` declarations MUST agree with actual manifest
     dependencies and source imports.
   - **Actual usage, not unused manifest entries:** Satisfying a capability in a
     language tree requires both a manifest dependency (with a compatible
     resolved version) and actual import/use by the consuming package or
     workspace member.

2. **Constrain exceptions to four reviewed grounds:**
   An exception entry in `.fulmen/repo.yaml` (`capabilities.choices`) names the
   capability, consuming language tree, role (`runtime`, `tool`, or `test`), and
   an existing decision record in the consuming repository justifying one of:
   - `missing_language` — the registered provider does not yet ship an
     implementation for the required language tree;
   - `cgo_boundary` — importing the registered provider would introduce `cgo`
     into a pure-Go (`CGO_ENABLED=0`) tree;
   - `provider_unreleased` — the provider has not yet published a public tagged
     release required for a public consumer; or
   - `deliberate_independence` — an upstream contract oracle or qualification
     harness (`presser`) maintains an independent reference witness with
     explicit scope boundaries and cross-tests against the provider
     ([EPR-0005](EPR-0005-test-evidence-independence.md)).

   A defect or missing feature inside an available provider is fixed in the
   provider rather than bypassed through an unrecorded local copy.

3. **Keep public and private catalogs separable:**
   The foundation registry in `config/capabilities/registry.yaml` lists public
   providers only. Organizations with private or pre-release providers layer
   additive overlays conforming to the same schema without naming private
   repositories on public surfaces.

## Consequences

### Positive

- Missing provider dependencies become deterministic machine findings (`R1`–`R3`
  in `scripts/capability-check.py`) even when `.fulmen/repo.yaml` omits a
  `capabilities` block.
- Legitimate exceptions remain visible, bounded by tree and role (`runtime`,
  `tool`, `test`), and tied to an auditable decision record.
- Crucible's own stdlib verification helpers (such as
  `scripts/rfc8785-canonicalize.py`) operate under an explicit oracle-only
  scope with cross-tests rather than an implicit exemption.

### Trade-offs

- Repositories that vendor Crucible contract schemas solely as test fixtures
  must record a brief `fixtures_only` declaration so deterministic contract-pin
  checks distinguish them from contract implementers.
- Unpinned repositories that neither pin a contract, declare a capability, nor
  import a replaced third-party package rely on brief/scaffold review and
  advisory source-signal checks (`R4`) rather than deterministic manifest
  checks.
- `scripts/capability-check.py` is a standard-library static CI hygiene gate
  over well-formed UTF-8 repository manifests, lockfiles, and common
  package-manager configuration files. It fails closed on symlinks, non-UTF-8
  BOM encodings, malformed structured declarations, and detected registry or
  source redirects, but it does not claim full runtime parser equivalence with
  every package manager against deliberately obfuscated configuration; build
  and lockfile install verification plus code review remain complementary
  controls.

---
title: "Using Identity Evidence Reports"
description: "Reader tour of contract: identity-evidence/v0 — Identity Evidence Reports, why scoped derived identifiers differ from bare UUIDs, how host and process identifiers change over time, and what declarations establish"
author: "cxotech"
author_of_record: "Dave Thompson <dave.thompson@3leaps.net>"
supervised_by: "@3leapsdave"
date: "2026-11-29"
last_updated: "2026-11-29"
status: "draft"
category: "guide"
tags:
  - identity
  - evidence
  - contracts
  - security
  - how-to
---

# Using Identity Evidence Reports

The [Identity Evidence Contract](../standards/identity-evidence-contract.md) and
[Identity Assurance Classification](../standards/identity-assurance-classification.md)
are the normative specifications. This guide is the practical tour: what an
**Identity Evidence Report** contains, why its identifiers differ from ordinary
UUIDs, how reports and identifiers behave as hosts and processes change over
time, and how a **declaration** carries bounded utility when code cannot run on
the target resource. Where this guide and the normative standards disagree, the
standards win.

Companion schemas, profiles, and vectors live under
[`schemas/identity-evidence/v0/`](../../schemas/identity-evidence/v0/).

## One-sentence version

An **Identity Evidence Report** is a structured, canonicalized **point-in-time
snapshot** of profile-pinned observations or declarations about a host, process,
session, or key — separating _what was captured at that instant_ from _how an
evaluator or policy service later trusts it_.

## Naming the pieces (read this first)

Think of an **Identity Evidence Report** like an instrument reading or hardware
telemetry frame taken at `collected_at`, not a narrative status summary — while
each entry inside `evidence[]` or `capabilities[]` is an individual **record**
within that report (and distinct from storage-journal contracts such as
`durable-record`). Clear terminology keeps evidence, cryptographic signing, and
authorization from collapsing into one word:

| Term                                      | What it is                                                                                                                                                                                                                                                                                                                                                                                                                                                                       | What it is **not**                                                                                                                                                                                                                       |
| ----------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Identity Evidence Report**              | The portable, canonical RFC 8785 JSON point-in-time snapshot (`contract: "identity-evidence/v0"`, [`report.schema.json`](../../schemas/identity-evidence/v0/report.schema.json)). Observation-only reports omit `evaluator` and have `assessments: []`.                                                                                                                                                                                                                          | Not a narrative status update, cryptographic signature, bearer token, certificate, or authorization grant.                                                                                                                               |
| **Identifier** (and **`HostScope`**)      | A structured record in `report.identifiers[]` carrying `{ namespace, value, derivation {id, revision}, stability, clone_behavior }` for one subject. Under the host and process identifier/declaration profiles, `value` holds a `sha256:<64 lowercase hex>` token (the outer `identity-evidence/v0` envelope also accepts other `1..=512`-character values under their own pinned derivations). When passed into process observation, the host tuple is carried as `HostScope`. | Not a secret (low-entropy serials can be guessed under a public namespace), not authentication, not proof that the collection is recent (`collected_at` is a claimed timestamp), and not proof of exclusive physical-machine uniqueness. |
| **Evidence record & payload**             | An entry in `report.evidence[]` binding `method` (`os-observation`, `declaration`, …), `collector`, `collected_at`, `digest`, and a pinned `format_profile` whose schema defines the detailed source/probe payload.                                                                                                                                                                                                                                                              | Not self-authenticating: any caller can write JSON claiming `os-observation` unless bound to a verified transport, launch boundary, or key proof.                                                                                        |
| **Evidence request** _(separate wrapper)_ | A later, separate request contract (not in Crucible `0.2.15`) that will wrap an unmodified Identity Evidence Report with an audience, an issuer-supplied fresh value, and optional key proof of possession.                                                                                                                                                                                                                                                                      | Not part of `identity-evidence/v0` itself; keeping request fields outside the report lets plain evidence consumers use reports with no issuer in the loop.                                                                               |

> [!IMPORTANT]
> Avoid calling an Identity Evidence Report or its derived identifier a
> **signature**. In security reviews, a signature implies cryptographic signing
> with a private key. Informal prose may compare a deterministic identifier to a
> _fingerprint_, while schemas and APIs use **Identity Evidence Report**,
> **Identifier**, and **Evidence**.

## Why derived identifiers differ from a bare UUID

A bare UUID (`v4` random or `v5` SHA-1 name hash) is a 128-bit label with its
provenance stripped away. Once `550e8400-e29b-41d4-a716-446655440000` is stored
in a database or config file, a consumer cannot tell how it was produced,
whether its input was a real hardware identifier or an OEM placeholder, or
whether it will survive a reboot or duplicate across a VM clone.

Scoped identifiers inside an Identity Evidence Report solve four gaps that bare
UUIDs leave open:

1. **Re-derivation from state vs. file persistence (idempotency):**
   - A random `UUIDv4` persists only if written to disk. Deleting the file
     rotates the identity; cloning a VM image or container layer silently gives
     every clone the same "unique" UUID.
   - A raw `UUIDv5` (`SHA-1(namespace, name)`) is deterministic, but discards
     _which_ source was read, _which_ normalization and placeholder deny-list
     ran (for example, rejecting `00000000-0000-0000-0000-000000000000` or
     `"Not Settable"` instead of hashing garbage into a valid-looking UUID), and
     _whether_ the input was observed from the OS or typed by hand.
2. **Scoped unlinkability and pinned recipes:**
   - Identifier equality requires matching `(namespace, derivation, value)`, not
     displayed bytes alone. Two independent consumers supplying different
     namespaces derive unlinkable `sha256:<64hex>` values on the same machine,
     while `derivation.id` pins the exact domain-separated SHA-256 preimage and
     canonicalization rules.
   - Full 256-bit SHA-256 values preserve collision margin even when an
     adversary can grind declared strings offline. Where an external database
     column or UI requires a 36-character UUID slot, a profile may specify a
     deterministic one-way RFC 9562 `UUIDv8` formatting projection from the
     256-bit digest while keeping full `sha256:<64hex>` in the report.
3. **Explicit lifecycle and failure semantics (`stability`, `clone_behavior`, and capability probes):**
   - A bare UUID treats an ephemeral container ID, `/etc/machine-id`, and a
     hardware-backed key as equally durable. An `Identifier` declares its
     intended `stability` (`process`, `boot`, `installation`, `enrollment`,
     `device`, or `unknown`) and `clone_behavior` (`copyable`, `regenerated`,
     `device-bound`, or `unknown`), alongside seven-state capability probes
     (`available`, `not-present`, `inaccessible`, `unsupported`, `not-probed`,
     `error`, `unknown`). "Permission denied reading DMI" is never conflated
     with "no hardware ID present."
4. **Multi-signal comparison instead of binary pass/fail:**
   - Because a report carries per-source identifiers, a base-tier composite, and
     boot continuity (`boot_id`) together, an off-host comparator can often
     distinguish a clean reboot, an unprivileged vs. elevated run, and many OS
     reimages or VM replacements. It cannot detect every replacement (such as a
     live-memory clone, or a golden image that left a static `machine-id`), and
     a macOS reimage may leave the base composite unchanged. Those limits belong
     in the comparison rules as well as the lifecycle table below.

## Host and process symmetry

Hosts and processes follow the same pattern at two scopes:

- **Host is the general case of any execution environment** (`physical-device`,
  `os-installation`, `virtual-machine`, `container`) — whether a developer
  workstation, a CI runner, an ephemeral cloud sandbox, or a backend server.
- **Process is the general case of any running workload** (`process`) — whether
  a long-lived daemon, a batch job, or an autonomous agent session running
  inside an OS process.

```mermaid
flowchart LR
  H["Host Subject<br/>(observed or declared)"] --> HI["Host Identifier(s)<br/>+ HostScope"]
  HI --> P["Process Subject<br/>(PID + PID ns + boot_id +<br/>clock-scoped start_identity)"]
  P --> PI["Process Incarnation Identifier"]
```

Combining both identifiers gives any downstream consumer an immediate,
three-way operational signal:

- **Same host identifier + same process identifier:** matching incarnation tuple
  on the same host. Token equality alone cannot prove uninterrupted execution
  (see sub-tick PID reuse and wall-clock start-time residuals below; corroborate
  with a retained continuity handle or freshness policy where required).
- **Same host identifier + new process identifier:** the workload or agent
  process restarted while remaining on the same host (observed restarts normally
  change the token via `pid` or `start_identity`; declared processes change
  only when the caller supplies changed incarnation inputs).
- **New host identifier + new process identifier:** the workload moved or its
  underlying VM/container was replaced.

## How an Identity Evidence Report changes over time

Reports are **immutable snapshots**: every collection mints a new `report_id`
and advances `created_at` and `collected_at`. Old timestamps are never refreshed
in place. Instead, an evaluator or consumer compares two reports and inspects
which internal identifiers held steady and which moved:

| Underlying event                                                         | Base-tier host composite                                                                                                           | Per-source host identifiers                                                                       | `boot_id` continuity                                   | Process incarnation identifier                                                                                                                                                                                                                             | Off-host interpretation                                                                                                             |
| ------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- | ------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| **Process restarts** (same boot)                                         | **Unchanged**                                                                                                                      | **Unchanged**                                                                                     | **Unchanged**                                          | **Normally changes** on observed path (`pid` or clock-scoped `start_identity` changes, except rare same-PID reuse within a Linux sub-tick or macOS wall-clock/microsecond window); **changes on declared path only if declared incarnation inputs change** | Same host and boot; new process incarnation when the token changes (token equality alone does not prove uninterrupted execution).   |
| **Clean host reboot**                                                    | **Unchanged**                                                                                                                      | **Unchanged**                                                                                     | **Changes**                                            | **Changes** (`boot_id` and `start_identity` change)                                                                                                                                                                                                        | **Same host** across a reboot.                                                                                                      |
| **Privilege shift** (unprivileged user vs. elevated root probe on Linux) | **Unchanged** (composite uses only the fixed unprivileged base tier)                                                               | Opt-in elevated source (`dmi-product-uuid`) flips between `inaccessible` and `available`          | **Unchanged**                                          | **Unchanged** (for the same target process)                                                                                                                                                                                                                | **Same host** — elevating privileges never mimics a host replacement.                                                               |
| **OS reimage / reinstall on the same machine**                           | **Changes** on Linux (new `/etc/machine-id`); **Unchanged** on macOS (`IOPlatformUUID`)                                            | Installation source changes; hardware-scoped source stays **unchanged** where previously recorded | **Changes**                                            | **Changes**                                                                                                                                                                                                                                                | New OS installation; linkable to prior hardware only if an elevated/device source was captured.                                     |
| **Ephemeral cloud VM or sandbox replaced**                               | **Changes** (unless a golden image left a static `machine-id`)                                                                     | Sources change (subject to `copyable` caveats on golden images)                                   | **Changes**                                            | **Changes**                                                                                                                                                                                                                                                | **Host replaced** — downstream consumers trigger re-enrollment rather than silently carrying authority forward.                     |
| **Live VM clone or snapshot rollback**                                   | **Unchanged**                                                                                                                      | **Unchanged**                                                                                     | Unchanged on live-memory restore; changes on cold boot | May match or change                                                                                                                                                                                                                                        | **Not detectable from one snapshot alone.** Requires off-host history (replay state, sequence regression, or session-key mismatch). |
| **Editorial fix to profile docs vs. algorithm change**                   | **Unchanged** on editorial fix (preimage binds `derivation.id`, not prose hash); **Changes** only on a new `derivation.id` version | Same                                                                                              | **Unchanged**                                          | Same                                                                                                                                                                                                                                                       | Documentation updates never churn deployed identifiers.                                                                             |

## Observed vs. declared evidence — how a declaration holds confidence

Not every resource can run a local collector binary. Hosted agent sandboxes may
block binary downloads or `/proc` access, and external databases, SaaS endpoints,
or partner servers are outside the caller's execution control altogether. For
those cases, `identity-evidence/v0` supports `method: "declaration"` under
dedicated declaration profiles (`host-declaration`, `process-declaration`).

### Rule zero: a declaration file never proves itself

A declaration payload is a canonicalized statement of named attributes (such as
platform, account, region, instance or service name, and operator labels) hashed
under a declaration-specific domain tag with `stability: "unknown"`. **The JSON
bytes alone establish zero confidence that a host is what it claims to be or
that a neighbor on a shared account did not copy the file.** For that reason:

- Declaration profiles use distinct schemas and `derivation.id` URNs from
  `os-observation` profiles so neither can validate as the other.
- Library APIs represent declared and observed identifiers as distinct types so
  a declaration cannot silently satisfy an `ObservedHostScope` parameter.
- In an observation-only report, `method: "declaration"` is the emit-side
  provenance label; minting an `identity-binding: declared` _assessment_ still
  requires an explicit `evaluator`.

### Where confidence in a declaration actually comes from

Confidence never comes from the resource self-attesting; it comes from **who
authored the declaration, how the surrounding protocol binds it at enrollment or
use time, and how policy caps its blast radius**. Two real-world patterns
illustrate the difference:

#### 1. Unowned external backends and target resources (referential integrity)

When naming a remote database, third-party API, or managed service where your
collector never runs, an untrusted workload is _not_ claiming its own identity.
Instead, **an authenticated operator or infrastructure pipeline** generates the
declaration off-host from canonical external coordinates (provider, account or
tenant ID, region, FQDN/ARN, expected TLS issuer or SPKI pin).

- **Why it holds confidence:** The declaration comes from a trusted authoring
  boundary and gives policies, short-lived grants, and audit logs a
  collision-resistant target identifier — ensuring an approval scoped to a
  staging analytics endpoint can never be confused with a production billing
  endpoint.
- **How target authenticity is verified:** At connection time, the client or
  mediator still verifies the remote service through standard transport
  authentication (TLS certificate verification, cloud IAM account boundary, or
  OIDC audience), matching the live endpoint against the declared properties.

#### 2. Restricted or no-code hosted workloads (extrinsic ceremony + bounded policy)

When an active workload running inside a locked sandbox presents a declaration
about _itself_, the file on disk is copyable by design (`clone_behavior:
"copyable"` or `"unknown"`). Confidence is therefore extrinsic and explicitly
bounded across three layers:

1. **Operator-side authorship:** An operator-side tool generates the declaration
   off-host. Confidence comes from that external authorship, from transport
   verification at use time, and from policy ceilings proportional to unverified
   self-assertion — not from the declaration bytes. A later request contract may
   add a short-lived issuer-supplied fresh value; that mechanism is not part of
   `identity-evidence/v0` or of Crucible `0.2.15`.
2. **Transport corroboration and concurrency checks:** Even without local OS
   reads, the receiving service observes external signals (authenticated control
   channel, network egress range, and single-active-session replay tracking that
   flags concurrent use of the same declaration).
3. **Proportional policy ceilings:** Because `method: "declaration"` is
   preserved end-to-end and never promoted to `os-observation`, downstream
   policy can restrict declaration-backed workloads to narrower scopes, shorter
   validity windows, or human-approved actions while requiring observed
   evidence and proof of key possession for higher-assurance operations.

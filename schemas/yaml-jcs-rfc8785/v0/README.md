# `yaml-jcs-rfc8785/v0` Schema Bundle and Derived Cases

- **Capability:** `contract: yaml-jcs-rfc8785/v0` (`status: proposed`)
- **Profile scheme:** `jcs-rfc8785-v0`
- **Normative specification:** [`docs/standards/yaml-jcs-rfc8785-projection.md`](../../../docs/standards/yaml-jcs-rfc8785-projection.md)
- **Decision record:** [`ADR-0025`](../../../docs/decisions/ADR-0025-yaml-jcs-rfc8785-projection-contract.md)

## Contents

| Path | Role |
| --- | --- |
| `contract.json` | Contract manifest, pinned base specifications, fixed `jcs-rfc8785-v0` projection parameters (`single`, `merge_keys: reject`, `max_depth: 64`), reserved variants, two-stage (`stream`, `document`) and five-phase refusal mapping, closed twelve-kind refusal set, and reserved budget outcome (`too_large`) |
| `cases.schema.json` | JSON Schema (Draft 2020-12) validating `cases.json`, including exact `(stage, phase) -> refusal` constraints and Stage 2 distinct-node `any_of` expectations |
| `cases.json` | Derived conformance cases covering every projection rule (`YP-01`..`YP-08`), every closed refusal kind across Stage 1 and Stage 2, numeric and depth boundaries (including alias expansion across `64` / `65`), and two-stage refusal precedence (`D1-PRECEDENCE`) |
| `inputs/` | Byte-exact input fixtures stored without Git EOL or encoding conversion (`PDR-0013`), including ill-formed UTF-8 (`.bin`), UTF-8 BOM, CRLF scalars, and EOF-terminated block scalars |
| `rejects/` | Negative schema controls proving `cases.schema.json` rejects stage/phase/refusal mismatches, reserved `too_large` as a profile refusal, unprefixed digests, and wrong phase ordering |

## Verification scope

`scripts/test-yaml-jcs-rfc8785-controls.py` checks `contract.json`,
`cases.schema.json`, `rejects/`, byte-exact `inputs/` SHA-256 digests, full
rule/refusal/phase coverage, and the RFC 8785 JCS canonicalization + SHA-256
digest of every `accept` expectation using Crucible's reviewed stdlib JCS
oracle (`scripts/rfc8785-canonicalize.py`), cross-tested against an independent
ECMAScript witness when `node` is available.

Crucible intentionally carries no YAML parser (`PDR-0006`); the YAML 1.2.2 Core
to I-JSON projection step of each case is derived directly from the cited
sections of YAML 1.2.2, RFC 7493, RFC 8785, and
`docs/standards/yaml-jcs-rfc8785-projection.md`. Adopters pin an exact Crucible
release tag commit and vendor `inputs/` by raw Git blob bytes rather than
through line-ending-converting checkouts.

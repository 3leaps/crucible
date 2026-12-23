# `capability-registry/v0` Schema Bundle

- **Capability:** `contract: capability-registry/v0` (`status: proposed`)
- **Principle record:** [`EPR-0006`](../../../docs/decisions/EPR-0006-capability-reuse-and-explicit-exceptions.md)
- **Process standard:** [`docs/standards/repository-classes.md`](../../../docs/standards/repository-classes.md)
- **Public foundation registry:** [`config/capabilities/registry.yaml`](../../../config/capabilities/registry.yaml)
- **Human catalog view:** [`docs/catalog/capabilities.md`](../../../docs/catalog/capabilities.md)

## Schemas

| File | Validates |
| --- | --- |
| `contract.json` | Contract manifest for `contract: capability-registry/v0` |
| `registry.schema.json` | `config/capabilities/registry.yaml` (`registry_kind: foundation`) and additive org-local private overlays (`registry_kind: overlay`) |
| `repo-capabilities.schema.json` | The `capabilities` block inside `.fulmen/repo.yaml` (`choices` keyed by `(id, tree, role)` with `provider` XOR `exception`, plus optional `contract_pins` `fixtures_only` overrides) |
| `examples/` | Valid registry, overlay, and `.fulmen/repo.yaml` `capabilities` block examples |
| `rejects/` | Negative schema controls (both `provider` and `exception` set, missing `reason`, coarse non-spec capability id, unknown `exception.kind`, invalid contract pattern) |

## Reference checker

`scripts/capability-check.py` evaluates deterministic rules `R1` (contract-pin
derived capability needs across active language trees, distinguishing manifest
requirements from actual package/crate usage and resolved lockfile versions),
`R2` (replaced third-party packages), `R3` (`.fulmen/repo.yaml` `leaf` and
`capabilities` consistency against manifests and exception decision records),
and advisory `R4` (source signal scan), using an external qualified YAML-to-JSON
loader or JSON-compatible inputs with no custom YAML parser.

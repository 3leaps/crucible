# Foundation Capability Catalog

Machine-validated source of truth:
[`config/capabilities/registry.yaml`](../../config/capabilities/registry.yaml)
([`schemas/capability-registry/v0/`](../../schemas/capability-registry/v0/README.md),
[`EPR-0006`](../decisions/EPR-0006-capability-reuse-and-explicit-exceptions.md),
[`docs/standards/repository-classes.md`](../standards/repository-classes.md)).

Query or audit a repository with `scripts/capability-check.py`:

```bash
# Search registered capabilities by keyword, standard, or alias
python3 scripts/capability-check.py --query rfc8785

# Check a classed repository against contract pins, manifests, and .fulmen/repo.yaml
python3 scripts/capability-check.py --repo /path/to/repo
```

## Public Foundation Providers

| Capability ID                             | Provider                        | Go                                                              | Rust                              | Python                   | TypeScript                       | CLI                      | Guardrail (`do_not_reinvent`)                                                                                                      |
| ----------------------------------------- | ------------------------------- | --------------------------------------------------------------- | --------------------------------- | ------------------------ | -------------------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------- |
| `canonical-json/rfc8785`                  | `3leaps/canonprims` (`prims`)   | `shipped` (`github.com/3leaps/canonprims/canon`, pure Go)       | `shipped` (`canonprims-json`)     | `shipped` (`canonprims`) | `shipped` (`@3leaps/canonprims`) | —                        | Do not implement custom sorted-key JSON encoders, ASCII-only JCS subsets, or `jq -S` digest pipelines in library or product code.  |
| `yaml-load/1.2.2-core`                    | `3leaps/yamlprims` (`prims`)    | `shipped` (`github.com/3leaps/yamlprims/yaml`, pure Go)         | `shipped` (`yamlprims`)           | `shipped` (`yamlprims`)  | `shipped` (`@3leaps/yamlprims`)  | —                        | Do not write custom YAML parsers, YAML 1.1 loaders, or ad-hoc YAML-to-I-JSON walkers when loading untrusted or canonicalized YAML. |
| `yaml-canonical-cli/jcs-rfc8785`          | `3leaps/canondocs` (`bolt`)     | —                                                               | —                                 | —                        | —                                | `cli-only` (`canondocs`) | Do not build bespoke shell/jq/yq canonicalization scripts for CLI config digests when `canondocs` provides verified JCS output.    |
| `durable-record/v1-store`                 | `3leaps/recordprims` (`prims`)  | `shipped` (`github.com/3leaps/recordprims`, pure Go)            | `shipped` (`recordprims`)         | `planned`                | `planned`                        | —                        | Do not build bespoke NDJSON append/seal/tombstone stores for `durable-record/v1` streams outside `recordprims`.                    |
| `filesystem-access/v0-held-root`          | `3leaps/fsprims` (`prims`)      | `shipped` (`github.com/3leaps/fsprims/root`, pure Go)           | `shipped` (`fsprims-root`)        | `planned`                | `shipped` (`@3leaps/fsprims`)    | —                        | Do not hand-roll lexical path-cleaning containment or TOCTOU-prone symlink checks in place of held-root directory handles.         |
| `process-containment/timeout-and-signals` | `3leaps/sysprims` (`prims`)     | `shipped` (`github.com/3leaps/sysprims/timeout`, pure Go)       | `shipped` (`sysprims-timeout`)    | `shipped` (`sysprims`)   | `shipped` (`@3leaps/sysprims`)   | —                        | Do not hand-roll Unix process-group / Windows Job Object termination or OS signal tables in application runners.                   |
| `recurrence/rfc5545-rrule`                | `3leaps/sysprims` (`prims`)     | `shipped` (`github.com/3leaps/sysprims/go/recurrence`, pure Go) | `shipped` (`sysprims-recurrence`) | `shipped` (`sysprims`)   | `shipped` (`@3leaps/sysprims`)   | —                        | Do not implement custom calendar recurrence or DST gap/overlap expansion logic outside `sysprims` recurrence support.              |
| `object-storage/conditional-put`          | `3leaps/storageprims` (`prims`) | `planned`                                                       | `shipped` (`storageprims-core`)   | `planned`                | `planned`                        | —                        | Do not wrap cloud storage SDKs directly for preconditioned CAS writes when `storageprims` provides qualified outcome semantics.    |

## Contract-Derived Requirements

Repositories that pin a Crucible contract version are treated as implementers of
that contract by default (unless `fixtures_only` is explicitly declared with a
reviewed reason in `.fulmen/repo.yaml` `capabilities.contract_pins`). See
`contract_requirements` in
[`config/capabilities/registry.yaml`](../../config/capabilities/registry.yaml)
for the exact contract-to-capability mapping enforced by rule `R1`.

## Additive Overlays

The public registry lists confirmed public repositories only. Organizations with
private or pre-release providers supply `--overlay <path>` files with
`registry_kind: overlay` conforming to
[`schemas/capability-registry/v0/registry.schema.json`](../../schemas/capability-registry/v0/registry.schema.json).

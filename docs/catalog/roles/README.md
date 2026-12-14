# Role Catalog

**Canonical URL** (planned): `https://crucible.3leaps.dev/catalog/roles`

Reusable, schema-validated role prompts for supervised and autonomous agent
sessions. The machine-readable source is
[`config/agentic/roles/`](../../../config/agentic/roles/README.md).

Start with the [active role portfolio](active-roles.md) for a human- and
agent-readable selection guide that excludes deprecated roles from the working
set.

## Portfolio

### Core

- [`devlead`](../../../config/agentic/roles/devlead.yaml) — implementation
- [`devrev`](../../../config/agentic/roles/devrev.yaml) — independent correctness review
- [`secrev`](../../../config/agentic/roles/secrev.yaml) — security review
- [`cxotech`](../../../config/agentic/roles/cxotech.yaml) — product-side direction
- [`entarch`](../../../config/agentic/roles/entarch.yaml) — technology-side coherence

### Supplemental

- [`uxdev`](../../../config/agentic/roles/uxdev.yaml) — interactive experience
- [`dataeng`](../../../config/agentic/roles/dataeng.yaml) — data systems
- [`prodmktg`](../../../config/agentic/roles/prodmktg.yaml) — positioning and messaging
- [`analyst`](../../../config/agentic/roles/analyst.yaml) — evidence and findings
- [`advisor`](../../../config/agentic/roles/advisor.yaml) — strategic diagnosis, options, and engagement guidance
- [`watcher`](../../../config/agentic/roles/watcher.yaml) — bounded monitoring
- [`delegate`](../../../config/agentic/roles/delegate.yaml) — privileged, compartmented assistance
- [`projectmgr`](../../../config/agentic/roles/projectmgr.yaml) — land a stated unit of work with exact state and GO
- [`dispatch`](../../../config/agentic/roles/dispatch.yaml) — low-privilege estate routing and floor watch
- [`opslead`](../../../config/agentic/roles/opslead.yaml) — operating procedures, seat and identity lifecycle records, and operating-convention baselines
- [`infoarch`](../../../config/agentic/roles/infoarch.yaml) — information structure
- [`devsecops`](../../../config/agentic/roles/devsecops.yaml) — security/provenance tooling (engineering mode) and grant-bounded live security operations (custody mode)
- [`mediaeng`](../../../config/agentic/roles/mediaeng.yaml) — deterministic audio, video, graphics, DSP, and rendering pipelines
- [`creative`](../../../config/agentic/roles/creative.yaml) — musical arrangement, video editing, vector illustration, and procedural media

### Deprecated

- [`qa`](../../../config/agentic/roles/qa.yaml) — use `devrev` plus task acceptance criteria
- [`deliverylead`](../../../config/agentic/roles/deliverylead.yaml) — use `projectmgr`
- [`cicd`](../../../config/agentic/roles/cicd.yaml) — use `devlead` for workflows; `devsecops` for security, signing, and provenance controls
- [`strategist`](../../../config/agentic/roles/strategist.yaml) — use `advisor`
- [`secops`](../../../config/agentic/roles/secops.yaml) — use `devsecops` (custody mode under explicit re-issued grant)
- [`releng`](../../../config/agentic/roles/releng.yaml) — use `devlead` (release graph), `devsecops` (signing/provenance controls), and `projectmgr` (coordination)

Tier indicates default adoption, not status or authority. Consult each prompt's
`status`, `outputs`, `authority`, escalation paths, and exclusions.

## Product and technology actors

Long-running agent systems benefit from a durable product/technology pair:

- `cxotech` acts on the product side: problem choice, user value, bets, and priority.
- `entarch` acts on the technology side: system boundaries, contracts, compatibility,
  and architectural integrity.

They are peers with different decision domains. Human maintainers retain
authority for consequential organizational, financial, public, and breaking
commitments.

`delegate` is the principal-facing coordination role. It receives no authority
from the role alone: each deployment requires explicit, compartmented grants
for information access, actions, and disclosure.

`opslead` stewards operating procedures, seat and identity lifecycle records,
and operating-convention baselines (merge policy, labels, publication
conventions, naming): it owns the process and the record without holding
secrets, while `dispatch` operates low-privilege coordination routing and
`devsecops` (in custody mode) owns asset custodianship and security-hardening
baselines.

`devsecops` operates in two strictly separated modes: in engineering mode
(default), it builds security tooling, CI security gates, signing and
verification controls, provenance tooling, credential-lifecycle tooling, and
supply-chain pinning in repositories without live secrets or custodianship
grants; in custody mode (explicit grant only), it operates live identities,
credentials, and infrastructure controls under an explicit, revocable
custodianship grant. A seat holding an active custody grant must not author or
modify repository controls protecting those assets, and independent security
review always remains with `secrev`.

`mediaeng` and `creative` separate deterministic media systems from authored
craft: `mediaeng` engineers codecs, DSP, graphics/vector processing, and
rendering pipelines with explicit signal, timing, and resource invariants, while
`creative` authors musical arrangements, editorial timelines, illustrations, and
structured media works under human creative direction.

## Adoption

Reference a canonical role from `AGENTS.md`, then keep repository commands and
local constraints in repository guidance. If vendoring, pin the source and do
not hand-maintain a divergent full copy.

The `extends` field is provenance-only in the experimental `v0` schema; it does
not merge role documents.

See the [machine-readable catalog](../../../config/agentic/roles/README.md) for
selection guidance and validation commands.

# AI Attribution

**Canonical URL** (hosted site planned — v0.1.x): `https://crucible.3leaps.dev/repository/agent-identity`

Public attribution guidance for AI-assisted contributions in 3leaps
repositories.

## Scope

This standard defines what public commit and review metadata should say when AI
tools assist with a change. It does not define private account provisioning,
runtime identity, chat routing, session memory, or internal coordination
workflows.

## Principles

1. **Human accountability is explicit.** A human maintainer remains responsible
   for accepting the change.
2. **The AI role is described generically.** Use a public role slug such as
   `devlead`, `devrev`, `secrev`, `devsecops`, `infoarch`, or `docs`.
3. **Metadata is durable.** Commit messages, PR descriptions, and review
   comments should be written as public records.
4. **Private context stays out.** Do not include private task identifiers,
   private channel names, internal filesystem paths, customer details, secrets,
   or non-public repository names.

## Commit Attribution

Use the repository's commit style and end every materially AI-assisted commit
message and PR body with the three-line attribution footer:

```text
docs(example): clarify validation guidance

Updates the validation guidance with a focused example and expected failure
mode.

Role: devlead
Co-authored-by: <Model> <noreply@3leaps.net>
Committer-of-Record: @3leapsdave
```

Use a bare role slug in `Role`, not a bot username or internal roster label.
The attribution domain may be `3leaps.net`, `3leaps.dev`, `fulmenhq.dev`, or
`lanytehq.dev`; use the same trailer order and bare `@3leapsdave` accountable
human across organizations. See [attribution-footer.md](attribution-footer.md)
for checker and PR-body enforcement.

## Role Labels

Recommended public role labels:

| Role        | Use When                                                                |
| ----------- | ----------------------------------------------------------------------- |
| `devlead`   | Implementation, testing, routine CI, release workflows, or maintenance  |
| `devrev`    | Independent correctness, test-strategy, or change review                |
| `secrev`    | Security review or security-sensitive guidance                          |
| `devsecops` | Security tooling, CI security gates, signing, or provenance engineering |
| `infoarch`  | Documentation, schema, or information-architecture work                 |
| `docs`      | Documentation-only changes without a narrower fit                       |

Repositories may document additional public role labels when the label is useful
to external readers.

## PR And Review Text

PR descriptions and reviews should describe:

- What changed.
- How it was verified.
- Which public role perspective was applied, when useful.

They should not include:

- Private planning context.
- Internal escalation routes.
- Private tool, service, or repository names.
- Local-only paths or machine-specific setup details.

## Examples

Good:

```text
Role: devlead
Co-authored-by: GPT-5 <noreply@3leaps.net>
Committer-of-Record: @3leapsdave
```

Avoid:

- Private roster labels in `Role`.
- Internal task identifiers in public metadata.
- Internal coordination thread names.

## Related Standards

- [commit-style.md](commit-style.md) - Commit message format and attribution
- [agents.md](agents.md) - Public AGENTS.md pattern for AI collaboration
- [secure-commits.md](secure-commits.md) - Commit hygiene for sensitive changes

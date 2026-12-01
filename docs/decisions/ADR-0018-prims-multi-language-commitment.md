---
id: "ADR-0018"
title: "Prims carry a multi-language commitment and may depend on sibling prims"
status: "accepted"
date: "2026-10-25"
last_updated: "2026-11-30"
deciders:
  - "@3leapsdave"
  - "cxotech"
  - "entarch"
scope: "Crucible foundation / repository classes"
tags: ["repository", "prims", "bindings", "conformance", "dependencies"]
---

# ADR-0018: Prims Carry a Multi-Language Commitment and May Depend on Sibling Prims

## Status

Accepted. Companion to the repository-classes standard
(`docs/standards/repository-classes.md`), which carries the observable checks.

## Context

The estate's primitive libraries share one suffix and one promise: another
program calls them in-process. Until now each repo decided its own language
story. Some ship a Rust core with a C ABI and cgo for Go; some ship Rust only
with bindings promised; one planned a pure-Go core. Consumers could not tell
from the name what they would get, and Go consumers that cannot carry cgo had
no path at all.

A second question arrived with the first dual-implementation prim: may a prim
depend on another prim, and what does that do to a pure-Go tree if the sibling
is Rust-core-only?

## Decision

1. **Every prim declares a commitment to Rust, Go, TypeScript and Python
   consumers.** Each binding is shipped or planned; a planned binding has its
   package name reserved. A CLI, if present, is a thin diagnostic surface over
   the same library and never a second implementation. It is a declared
   extension of fulmen's `library` category, which otherwise has no
   executables.
2. **Two profiles.** Profile A is one Rust core; Go uses cgo over the prim's
   JSON C ABI, TypeScript comes from Rust via napi-rs for native OS/syscall
   capabilities or Rust-compiled WebAssembly (`wasm32-unknown-unknown` /
   `wasm-bindgen`) for pure-compute deterministic libraries, Python uses PyO3
   and maturin, and no binding re-implements logic. Profile B is locked parallel implementations in
   pure Go and Rust, in one repo, under one contract, one version and one tag,
   passing one shared conformance suite; by default TypeScript and Python come
   from the Rust tree using those same binding mechanisms. For a pure-compute
   prim where an independently installable pure-Python wheel (`py3-none-any`) or
   WebAssembly-free JavaScript/TypeScript portability is required, Python and/or
   TypeScript may instead be shipped as locked native implementations (with
   optional native wheel accelerators permitted alongside the pure wheel when
   both expose the same public API and pass the same vector suite), each
   declared as its own implementation extension in `.fulmen/repo.yaml`
   (independently of any language-only capability extension) and governed by the
   same baseline-graded conformance and same-PR lockstep rules as Rust and Go
   while keeping any diagnostic CLI in one canonical host tree. Profile A is the
   default. Profile B is chosen when pure Go (or multi-tree native portability)
   is a requirement. A Profile B prim bootstraps one tree at a time: it declares
   which trees operate, grades normalized outputs, bytes and refusal codes from
   every operating tree against independently authored expectations for the same
   pinned inputs (never snapshotted from an operating tree), and applies the
   same-PR lockstep rule across all operating native trees once `locked`.
3. **Prims may depend on sibling prims** under four rules. The sibling is
   pinned at a tagged release and is public by the dependent's own first
   public release; before that, an exact-commit pin of a private sibling is
   allowed. No sibling implementation or package-specific type appears in the
   dependent's public API, contract or conformance vectors (a sibling's public
   algorithm, a neutral schema, or a byte-level expected result may be
   referenced), checked by an exported-API scan per tree. A Profile B pure-Go
   tree depends only on cgo-free Go modules, so a Profile A sibling serves the
   Rust tree (and Rust-derived bindings) only; likewise, any declared native
   Python or native TypeScript tree consumes only a compatible sibling package
   under the same tagged-release rule (or pre-release exact-commit pin allowance
   above) and never reimplements a sibling's logic. When an operating tree needs
   a capability its sibling does not yet offer on that tree, either the sibling
   adds a compatible implementation or the dependent declares the gap as a
   per-tree capability difference in its repo declaration, tested as an explicit
   `unsupported` refusal, advertised in its profile, and scoped out of the
   cross-tree baseline parity requirement for that capability alone while
   keeping common behavior in lockstep. The dependent does not reimplement the
   sibling's logic to close it. The prim
   dependency graph is acyclic; a prim may declare itself a leaf, enforced by a
   dependency check, and foundation prims should be leaves.


4. **Unsuffixed library+CLI toolkits may adopt the profiles.** They declare
   their library and CLI surfaces (optionally TUI), with no daemon or HTTP
   server under P5. This does not assign them a suffixed class. Profile B uses
   the same Rust/pure-Go (`CGO_ENABLED=0`) shared-vector, bootstrap-to-locked,
   root-module, single-version and single-tag rules. The full operator CLI/TUI
   stays in one canonical host tree; a second CLI is not required. Unlike
   prims' four-language commitment, Python and TypeScript bindings may be
   on-demand (`optional`), or `planned`/`shipped`, produced from Rust and graded
   against shared vectors when present, in either toolkit profile. In toolkit
   Profile A, Go may also be optional and uses the Rust C ABI when offered;
   a native pure-Go twin selects Profile B. Host-only interfaces do not exempt
   shared library behavior from parity.
5. **Legacy CGo modules have an explicit cutover.** Already-tagged nested
   modules retain `scope: legacy-go-module` and their tag choreography for
   maintenance patches on the old line. At a planned pre-1.0 minor or stable
   major boundary, introduce an operating pure-Go root `go.mod` at the repo
   URL (with Go's `/vN` module/import suffix for major versions N >= 2),
   shared vectors and declared bootstrap/lock status; retire nested CGo
   archives and secondary tags for the new line. Existing pure-Go sub-modules
   may fold into the root or remain documented compatibility extensions.
   Historical tags remain intact. The changelog and release notes document
   import migration and retained compatibility versioning; repository-classes
   §4.3 carries the observable cutover checks.

## Consequences

- A consumer can read a prim's profile and know whether cgo is required.
- Profile B multiplies implementation cost across each operating native tree
  (two by default, up to four when pure-compute native Python and TypeScript
  extensions are declared). Grading normalized outputs, bytes and refusal codes
  from every operating tree (and any optional accelerator build) against one
  independently authored expectation baseline for the same pinned inputs is what
  keeps those trees one product rather than separate forks, without requiring
  pairwise cross-matrix runs.
- A Profile A prim that a Profile B prim's Go tree needs becomes a candidate
  for its own pure-Go tree. That decision belongs to the sibling's owners and
  is made when a Go consumer needs it, not speculatively.
- Reimplementing a sibling's primitive in Go to avoid the dependency is ruled
  out. It recreates the duplication the family exists to retire.
- The machine-readable taxonomy and the repo-declaration schema named by the
  standard follow in a separate change. Until they land, the class check is a
  manual review step, not an executable gate.
- How a dependent names a sibling-provided stratum on the wire (for example
  the `runtime.stratum` field of a durable-record stratum profile) belongs to
  the contract it implements, not to the repository-classes standard.

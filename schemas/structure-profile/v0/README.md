# Structure Profile v0

Proposed experimental capability `contract: structure-profile/v0`. Resolve
[contract.json](contract.json) from a trusted pinned Crucible revision. The
[standard](../../../docs/standards/structure-profile-contract.md) defines the
counting rules, consistency rules and refusals.

[structure-profile.schema.json](structure-profile.schema.json) describes a
content-free report of one document's structure. Every object is closed,
every string is a schema constant or enum member, and every number is a
bounded non-negative integer, so a valid profile cannot carry text, URLs,
names or digests from the profiled document.

The [examples](examples/) are profiles of synthetic web captures: one in
bucketed mode, one in exact mode, one with unresolved external and local
references, one refusal, and one refusal raised before the format was
identified (`format: unknown`).
[rejects/schema](rejects/schema/) holds documents the schema must refuse,
each one change from an example (for example a free string in a count, an
unknown key, an exact count in bucketed mode, or a refusal with a message).
[rejects/semantic](rejects/semantic/) holds schema-valid documents that
break a consistency rule; each file is named `reject-<rule>--<label>.json`.

Run `python3 scripts/test-structure-profile-controls.py` at repository root
with the repository's pinned goneat on PATH. The controls prove the
closed-vocabulary properties of the schema, check that mutations breaking
each property are detected, validate the examples, and check every reject.

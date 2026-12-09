# Portable output schema subset (v0)

`output.schema` is a JSON Schema (2020-12 keyword semantics) restricted to the
subset below. The subset is small enough for every provider adapter to express
natively and for every implementation to validate locally without a general
JSON Schema engine. A host that needs richer constraints validates its full
product schema itself after a `completed` outcome.

## Allowed keywords

| Keyword | Constraint |
| --- | --- |
| `type` | A single string: `object`, `array`, `string`, `number`, `integer`, `boolean`, or `null`. Type arrays are not in the subset. |
| `properties` | Object of subschemas. |
| `required` | Array of unique property names, each declared in `properties`. |
| `additionalProperties` | Must be present on every `type: object` schema and must be `false`. |
| `items` | A single subschema. Required on every `type: array` schema. |
| `enum` | Non-empty array of unique strings, numbers, booleans, or nulls. |
| `const` | A string, number, boolean, or null. |
| `description`, `title` | Strings. Annotations only. |

The root schema has `type: object`. Nesting depth is at most 8. A schema has at
most 256 subschemas in total.

## Everything else

Any other keyword, including `$ref`, `$defs`, `anyOf`, `oneOf`, `allOf`,
`pattern`, `format`, `minimum`, `maximum`, `minLength`, `maxLength`,
`minItems`, `maxItems`, and `uniqueItems`, produces
`unsupported`/`schema_keyword` with `unsupported_requirement`
`schema_keyword:<name>`. A structural rule violation, such as a missing
`additionalProperties: false` or `items`, produces `unsupported`/`schema_shape`.
An adapter may decline additional keywords its provider cannot express, using
the same codes. It never drops a keyword silently.

## Local validation

Local validation applies the same subset: type, required, closed properties,
items, enum, and const. `integer` accepts a JSON number with no fractional
part. Numbers compare by mathematical value. Duplicate object member names in
the output are `invalid_output`/`not_json`.

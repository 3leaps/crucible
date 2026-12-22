# Portable output schema subset (v0)

`output.schema` is a JSON Schema (2020-12 keyword semantics) restricted to the
subset below. Every schema in the subset can be expressed natively by the
structured-output features of the supported providers, including those that
require every property to be required, and can be validated locally without a
general JSON Schema engine. A host that needs richer constraints validates
its full product schema itself after a `completed` outcome.

The schema is walked as parsed JSON (strict profile). Implementations never
resolve references, fetch `$schema` or `$id` values, or perform any I/O while
checking or applying it.

## Allowed keywords

| Keyword                | Constraint                                                                                                                                                                                   |
| ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `type`                 | Required on every subschema. A single string: `object`, `array`, `string`, `number`, `integer`, `boolean`, or `null`.                                                                        |
| `properties`           | Only on `type: object`. Optional when the object declares no properties (treated as `{}`). An object whose values are subschemas.                                                            |
| `required`             | Only on `type: object`. Required whenever `properties` is non-empty; optional (treated as `[]`) when `properties` is absent or empty. An array listing every name in `properties`, once each. |
| `additionalProperties` | Required on every `type: object` subschema, with value `false`.                                                                                                                              |
| `items`                | Required on every `type: array` subschema, and only there. A single subschema.                                                                                                               |
| `enum`                 | Only on scalar types (`string`, `number`, `integer`, `boolean`, `null`). 1 to 64 unique values (under the equality rules in Local validation), each satisfying the subschema's `type`.       |
| `const`                | Only on scalar types (`string`, `number`, `integer`, `boolean`, `null`). A value satisfying the subschema's `type`.                                                                          |
| `description`, `title` | Strings. Annotations only.                                                                                                                                                                   |

When a provider's wire format requires explicit `properties` and `required`
members on empty object schemas, a dialect encoder normalizes an omitted
`properties` to `{}` and an omitted `required` to `[]` on the wire without
changing local validation.

## Bounds

- The root subschema has `type: object`.
- Depth: the root is at depth 1. A subschema under `properties` or `items` is
  one deeper than its parent. Depth is at most 8.
- Count: every subschema, including the root, counts once. The total is at
  most 256.
- Every string in the schema (property names, annotations, enum and const
  strings) is at most 1024 UTF-8 bytes.
- Property names contain no control characters (U+0000 to U+001F, U+007F).
- Path budget: for every subschema, the cost of the path from the root is at
  most 4096, where each `properties` step costs 1 plus the length of the
  property name after RFC 6901 escaping (`~` to `~0`, `/` to `~1`), counted
  in characters, and each `items` step costs 9. An `items` step stands for an
  array index, which has at most 8 digits because the response cap is at
  most 64 MiB. Every violation pointer is therefore at most 4096
  characters.

A subschema that is not a JSON object (including the boolean schemas `true`
and `false`) violates the subset.

## Check order and reporting

The check visits subschemas in pre-order: a subschema, then its `properties`
children in code-point order of their names, then its `items` child. At each
subschema it checks, in order:

1. the node is a JSON object (`schema_shape:subschema`), within the depth
   bound (`schema_shape:depth`), and within the count bound
   (`schema_shape:size`);
2. every keyword is allowed, taking keywords in code-point order
   (`schema_keyword:<name>`);
3. `type` is present and valid (`schema_shape:type`), and at the root `type`
   is `object` (`schema_shape:root_type`);
4. `description`, `title` are strings (`schema_shape:description`,
   `schema_shape:title`);
5. `enum`, then `const`: when present, `type` is a scalar type (`string`,
   `number`, `integer`, `boolean`, or `null`), `enum` is an array of 1 to 64
   unique values (under the equality rules in Local validation) each
   satisfying `type` (`schema_shape:enum`), and `const` satisfies `type`
   (`schema_shape:const`);
6. keywords placed on the wrong type (`schema_shape:<keyword>`, taking
   `properties`, `required`, `additionalProperties`, `items` in that order);
7. for objects: `additionalProperties` is present and `false`
   (`schema_shape:additionalProperties`), `properties` (when present) is an
   object whose member names contain no control characters
   (`schema_shape:properties`), and `required` (when present or when
   `properties` is non-empty) is an array of strings listing every name in
   `properties` once (`schema_shape:required`); for arrays: `items` is
   present (`schema_shape:items`). Non-object child values under `properties`
   or `items` are reported when visiting that child in step 1
   (`schema_shape:subschema`);
8. string lengths in this subschema, then the path budget of each child in
   visiting order (`schema_shape:size`).

The first failure is reported as `unsupported` with the reason and
`unsupported_requirement` shown.

## Local validation

Local validation applies the subset to the parsed output value. At each
instance location it checks, in order:

1. `type`;
2. `enum`;
3. `const`;
4. for objects: each name in `required`, in array order, is present (a
   missing member is reported at this object's pointer with keyword
   `required`); then each instance member, in code-point order of its name,
   is declared in `properties` (an undeclared member is reported at this
   object's pointer with keyword `additionalProperties`) and is validated
   recursively;
5. for arrays: each item, in index order.

The first failure is reported as `invalid_output`/`schema_violation` with a
`violation` (see semantic-validation.md for pointer construction).

Number semantics:

- `integer` accepts a number whose mathematical value is an integer, so `1`,
  `1.0`, and `1e0` are integers.
- `enum` and `const` compare numbers by exact mathematical value, never
  through binary floating point, and without eager exponent zero-expansion.
- Strings compare by code points after JSON unescaping.

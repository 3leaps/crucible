#!/usr/bin/env python3
"""structure-profile/v0 controls: closed-vocabulary proof, examples and rejects.

Invocation set (PDR-0006): Python 3 stdlib and goneat JSON Schema validation.
No network requests.

1. Closed-vocabulary proof. Walks every subschema of the entry schema and
   fails unless every object is closed, every string position is a constant
   or enum member, every number is a bounded non-negative integer, and no
   keyword that admits open text (pattern, format, patternProperties,
   propertyNames, ...) appears. A schema that passes cannot validate a
   document that carries free text. Mutated copies of the schema, one per
   rule, must each fail the proof.
2. Examples validate and pass the semantic rules.
3. Schema rejects fail validation; semantic rejects validate but fail the
   semantic rule named in their file name. Every reject is exactly one
   change from an example, and every semantic rule has a reject.
"""

import copy
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = ROOT / "schemas/structure-profile/v0"
SCHEMA = BASE / "structure-profile.schema.json"
EXAMPLES = BASE / "examples"
REJECTS = BASE / "rejects"
SAFE_MAX = 9007199254740991

_jspec = importlib.util.spec_from_file_location(
    "jcs", ROOT / "scripts/rfc8785-canonicalize.py"
)
_jcs = importlib.util.module_from_spec(_jspec)
_jspec.loader.exec_module(_jcs)

FAILURES = []


def fail(msg):
    FAILURES.append(msg)


def load(path):
    return _jcs.jcs_loads(pathlib.Path(path).read_text(encoding="utf-8"))


# --- 1. closed-vocabulary proof ------------------------------------------------

OPEN_KEYWORDS = {
    "pattern",
    "format",
    "patternProperties",
    "propertyNames",
    "unevaluatedItems",
    "unevaluatedProperties",
    "dependentSchemas",
    "contentMediaType",
    "contentEncoding",
    "contentSchema",
    "$dynamicRef",
    "$anchor",
}
# Every keyword the proof understands. Anything else is a violation, so a
# keyword this walker does not model can never open a loophole.
KNOWN_KEYWORDS = {
    "$schema",
    "$id",
    "$defs",
    "$ref",
    "title",
    "description",
    "type",
    "const",
    "enum",
    "minimum",
    "maximum",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "prefixItems",
    "contains",
    "minItems",
    "maxItems",
    "uniqueItems",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "if",
    "then",
    "else",
}
CLOSED_TYPES = {"object", "array", "integer", "boolean", "string", "null"}


def scalar_ok(value):
    """Enum or const members: ASCII strings, safe non-negative integers,
    booleans, or arrays of those. Floats never."""
    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return 0 <= value <= SAFE_MAX
    if isinstance(value, str):
        return value.isascii()
    if isinstance(value, list):
        return all(scalar_ok(v) for v in value)
    return False


def closed_vocabulary_violations(schema):
    """Return a list of (json-pointer, rule) violations; empty means proven.

    Each subschema is walked in one of three modes:
      value:     it alone decides what the position admits, so it must be
                 closed by itself: a const, an enum, a local $ref, a type
                 from CLOSED_TYPES, or a oneOf/anyOf whose branches are all
                 value-closed.
      refine:    it is applied together with a closed schema for the same
                 instance (allOf/oneOf/anyOf branches and then/else under a
                 closed node, or a property of such a branch that the
                 enclosing closed object declares), so it can only narrow.
      condition: it admits nothing by itself (if, not, contains).
    Open keywords, unknown keywords, external refs, floats and unbounded
    integers are violations in every mode.
    """
    out = []
    defs = schema.get("$defs") or {}

    def resolve(node):
        seen = 0
        while isinstance(node, dict) and "$ref" in node and seen < 16:
            ref = node["$ref"]
            if not ref.startswith("#/$defs/"):
                return None
            node = defs.get(ref[len("#/$defs/") :])
            seen += 1
        return node if isinstance(node, dict) else None

    def types_of(node):
        t = node.get("type")
        return [t] if isinstance(t, str) else list(t or [])

    def self_closed(node):
        types = types_of(node)
        return (
            "const" in node
            or "enum" in node
            or ("$ref" in node and node["$ref"].startswith("#/$defs/"))
            or (bool(types) and set(types) <= CLOSED_TYPES)
        )

    def walk(node, ptr, mode, anchor):
        if not isinstance(node, dict):
            if node is True and mode == "value":
                out.append((ptr, "true_schema"))
            return
        for k in sorted(node.keys() - KNOWN_KEYWORDS - OPEN_KEYWORDS):
            out.append((ptr, "unknown_keyword:" + k))
        for k in sorted(OPEN_KEYWORDS & node.keys()):
            out.append((ptr, "open_keyword:" + k))
        if "$ref" in node:
            ref = node["$ref"]
            if not ref.startswith("#/$defs/"):
                out.append((ptr, "external_ref"))
            elif ref[len("#/$defs/") :] not in defs:
                out.append((ptr, "unresolved_ref"))
        if "const" in node and not scalar_ok(node["const"]):
            out.append((ptr, "const_value"))
        if "enum" in node and not (
            isinstance(node["enum"], list)
            and node["enum"]
            and all(scalar_ok(v) for v in node["enum"])
        ):
            out.append((ptr, "enum_value"))
        types = types_of(node)
        fixed = "const" in node or "enum" in node
        if set(types) - CLOSED_TYPES:
            out.append((ptr, "number_type" if "number" in types else "open_type"))
        if "string" in types and not fixed:
            out.append((ptr, "free_string"))
        if "integer" in types and not fixed:
            if (
                node.get("minimum") != 0
                or not isinstance(node.get("maximum"), int)
                or node["maximum"] > SAFE_MAX
            ):
                out.append((ptr, "unbounded_integer"))
        if "object" in types and node.get("additionalProperties") is not False:
            out.append((ptr, "open_object"))
        if "array" in types and "items" not in node and "prefixItems" not in node:
            out.append((ptr, "untyped_array"))
        if "array" in types and (
            not isinstance(node.get("maxItems"), int)
            or isinstance(node.get("maxItems"), bool)
            or node["maxItems"] < 0
            or node["maxItems"] > SAFE_MAX
        ):
            out.append((ptr, "unbounded_array"))
        if (
            "array" in types
            and "prefixItems" in node
            and node.get("items") is not False
        ):
            out.append((ptr, "open_tuple"))
        if isinstance(node.get("additionalProperties"), dict):
            out.append(
                (f"{ptr}/additionalProperties", "schema_valued_additional_properties")
            )

        closed = self_closed(node)
        branches = [b for m in ("oneOf", "anyOf") for b in (node.get(m) or [])]
        if mode == "value" and not closed and not branches and not node.get("allOf"):
            out.append((ptr, "unconstrained_position"))
        # A value node closed only by oneOf/anyOf/allOf has each branch
        # walked as a value below, so every branch must be closed itself.

        # The closed schema that a refinement of this node narrows.
        here = node if closed else anchor
        for k, sub in sorted((node.get("$defs") or {}).items()):
            walk(sub, f"{ptr}/$defs/{k}", "value", None)
        for k, sub in sorted((node.get("properties") or {}).items()):
            sub_ptr = f"{ptr}/properties/{k}"
            if mode == "condition":
                walk(sub, sub_ptr, "condition", None)
            elif closed and "object" in types:
                walk(sub, sub_ptr, "value", None)
            elif mode == "refine":
                target = resolve(anchor) if anchor is not None else None
                declared = (target or {}).get("properties") or {}
                if (
                    target is None
                    or target.get("additionalProperties") is not False
                    or k not in declared
                ):
                    out.append((sub_ptr, "refinement_undeclared_property"))
                    walk(sub, sub_ptr, "value", None)
                else:
                    walk(sub, sub_ptr, "refine", declared[k])
            else:
                out.append((sub_ptr, "properties_without_object_type"))
                walk(sub, sub_ptr, "value", None)
        for m in ("items",):
            if m in node:
                walk(
                    node[m],
                    f"{ptr}/{m}",
                    "condition" if mode == "condition" else "value",
                    None,
                )
        for i, sub in enumerate(node.get("prefixItems") or []):
            walk(
                sub,
                f"{ptr}/prefixItems/{i}",
                "condition" if mode == "condition" else "value",
                None,
            )
        for m in ("contains", "not", "if"):
            if m in node:
                walk(node[m], f"{ptr}/{m}", "condition", None)
        for m in ("then", "else"):
            if m in node:
                walk(
                    node[m],
                    f"{ptr}/{m}",
                    "condition" if mode == "condition" else "refine",
                    here,
                )
        for i, sub in enumerate(node.get("allOf") or []):
            sub_mode = (
                "condition"
                if mode == "condition"
                else ("refine" if closed or mode == "refine" else "value")
            )
            walk(sub, f"{ptr}/allOf/{i}", sub_mode, here)
        for m in ("oneOf", "anyOf"):
            for i, sub in enumerate(node.get(m) or []):
                if mode == "condition":
                    sub_mode = "condition"
                elif closed or mode == "refine":
                    sub_mode = "refine"
                else:
                    sub_mode = "value"
                walk(sub, f"{ptr}/{m}/{i}", sub_mode, here)

    walk(schema, "#", "value", None)
    return out


def check_proof(schema):
    violations = closed_vocabulary_violations(schema)
    for ptr, rule in violations:
        fail(f"closed vocabulary: {rule} at {ptr}")

    # The proof must catch each class of loophole.
    def put(*path_and_value):
        *path, key, value = path_and_value

        def mutate(s):
            node = s
            for k in path:
                node = node[k]
            node[key] = value

        return mutate

    mutations = [
        ("free_string", put("properties", "note", {"type": "string"})),
        ("open_object", put("additionalProperties", True)),
        (
            "open_keyword:pattern",
            put("$defs", "x", {"type": "string", "enum": ["a"], "pattern": "^a$"}),
        ),
        (
            "open_keyword:propertyNames",
            put(
                "$defs",
                "y",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "propertyNames": {"enum": ["a"]},
                },
            ),
        ),
        (
            "schema_valued_additional_properties",
            put("additionalProperties", {"enum": ["1"]}),
        ),
        ("unbounded_integer", put("$defs", "uint", {"type": "integer", "minimum": 0})),
        (
            "number_type",
            put("$defs", "uint", {"type": "number", "minimum": 0, "maximum": 1}),
        ),
        ("enum_value", put("$defs", "size_class", {"enum": ["0", 1.5]})),
        (
            "external_ref",
            put(
                "properties",
                "rules_revision",
                {"$ref": "https://example.invalid/x.json"},
            ),
        ),
        ("untyped_array", put("$defs", "z", {"type": "array"})),
        # Typeless positions that look constrained but admit any string.
        (
            "unconstrained_position",
            put("properties", "note", {"properties": {"a": {"const": "x"}}}),
        ),
        ("unconstrained_position", put("properties", "note", {"not": {"const": "x"}})),
        ("unconstrained_position", put("properties", "note", {"minItems": 0})),
        (
            "unconstrained_position",
            put("properties", "note", {"oneOf": [{"const": "a"}, {}]}),
        ),
        ("true_schema", put("properties", "note", {"anyOf": [{"const": "a"}, True]})),
        (
            "unknown_keyword:dependentRequired",
            put("$defs", "uint", "dependentRequired", {}),
        ),
        (
            "open_keyword:unevaluatedItems",
            put("properties", "capabilities", "unevaluatedItems", True),
        ),
        (
            "refinement_undeclared_property",
            put("allOf", 1, "then", "properties", "note", {"minItems": 0}),
        ),
        ("open_type", put("$defs", "w", {"type": ["boolean", "texty"]})),
        (
            "unbounded_array",
            put(
                "$defs",
                "u",
                {"type": "array", "items": {"enum": ["a", "b"]}},
            ),
        ),
        (
            "unresolved_ref",
            put("properties", "rules_revision", {"$ref": "#/$defs/does_not_exist"}),
        ),
    ]
    for rule, mutate in mutations:
        mutated = copy.deepcopy(schema)
        mutate(mutated)
        found = {r for _, r in closed_vocabulary_violations(mutated)}
        if rule not in found:
            fail(f"proof control: mutation {rule} not detected (found {sorted(found)})")


# --- 2. schema validation via goneat ---------------------------------------------


def schema_valid(path):
    completed = subprocess.run(
        [
            "goneat",
            "validate",
            "data",
            "--schema-file",
            str(SCHEMA),
            "--data",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.returncode == 0


def schema_valid_value(value):
    with tempfile.TemporaryDirectory(prefix="structure-profile-control-") as tmp:
        path = pathlib.Path(tmp) / "instance.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return schema_valid(path)


# --- 3. semantic rules -------------------------------------------------------------

UNRESOLVED_REFS = ("external", "file", "missing_cid", "unresolved")


def count_class_bounds(label):
    """Return (lo, hi) inclusive integer bounds for a count_class label (hi=None for unbounded)."""
    if label == "0":
        return (0, 0)
    if label == "1":
        return (1, 1)
    if label.startswith("ge_"):
        return (int(label[3:]), None)
    lo_s, hi_s = label.split("_", 1)
    return (int(lo_s), int(hi_s))


def bucketed_total_consistent(total_label, family_labels):
    """True iff total_label's interval intersects [sum(family minima), sum(family maxima)]."""
    t_lo, t_hi = count_class_bounds(total_label)
    f_lo = 0
    f_hi = 0
    for lbl in family_labels:
        lo, hi = count_class_bounds(lbl)
        f_lo += lo
        if hi is None or f_hi is None:
            f_hi = None
        else:
            f_hi += hi
    if t_hi is not None and t_hi < f_lo:
        return False
    if f_hi is not None and t_lo > f_hi:
        return False
    return True


def semantic_reasons(doc):
    """Cross-field rules a schema cannot state. Returns the set of reasons."""
    reasons = set()
    if doc.get("outcome") != "profiled":
        return reasons
    defs = load(SCHEMA)["$defs"]
    classes = defs["count_class"]["enum"]
    bucketed = doc["count_mode"] == "bucketed"

    def rank(v):
        return classes.index(v) if bucketed else v

    wc = doc["web_capture"]
    d = wc["document"]
    if rank(d["inline_scripts"]) > rank(d["scripts"]):
        reasons.add("inline_scripts_exceed_scripts")
    if rank(wc["tags"]["script"]) > rank(d["scripts"]):
        reasons.add("script_tags_exceed_scripts")
    if rank(d["subframe_documents"]) > rank(d["html_subdocuments"]):
        reasons.add("subframes_exceed_html_subdocuments")
    if d["html_subdocuments"] != wc["resources"]["html"]:
        reasons.add("html_subdocuments_mismatch")
    if bucketed:
        if not bucketed_total_consistent(d["resources"], wc["resources"].values()):
            reasons.add("resource_total_mismatch")
    elif d["resources"] != sum(wc["resources"].values()):
        reasons.add("resource_total_mismatch")
    gaps = any(wc["references"][k] not in (0, "0") for k in UNRESOLVED_REFS)
    if wc["offline_complete"] and gaps:
        reasons.add("offline_complete_with_unresolved_refs")
    if not wc["offline_complete"] and not gaps:
        reasons.add("offline_incomplete_without_unresolved_refs")
    return reasons


SEMANTIC_RULES = {
    "inline_scripts_exceed_scripts",
    "script_tags_exceed_scripts",
    "subframes_exceed_html_subdocuments",
    "html_subdocuments_mismatch",
    "resource_total_mismatch",
    "offline_complete_with_unresolved_refs",
    "offline_incomplete_without_unresolved_refs",
}


def diff_paths(a, b, ptr=""):
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{ptr}/{k}")
            else:
                out += diff_paths(a[k], b[k], f"{ptr}/{k}")
        return out
    if type(a) is not type(b) or a != b:
        return [ptr]
    return []


def main():
    schema = load(SCHEMA)
    check_proof(schema)

    examples = {p.name: load(p) for p in sorted(EXAMPLES.glob("*.json"))}
    if not examples:
        fail("no examples")
    seen = set()
    for name, doc in examples.items():
        if not schema_valid(EXAMPLES / name):
            fail(f"example rejected by schema: {name}")
        reasons = semantic_reasons(doc)
        if reasons:
            fail(f"example fails semantic rules {sorted(reasons)}: {name}")
        seen.add((doc["count_mode"], doc["outcome"]))
    for need in (
        ("bucketed", "profiled"),
        ("exact", "profiled"),
        ("bucketed", "refused"),
    ):
        if need not in seen:
            fail(f"no example with count_mode={need[0]} outcome={need[1]}")

    def single_change(value, path):
        if not any(len(diff_paths(e, value)) == 1 for e in examples.values()):
            fail(f"reject is not one change from an example: {path.name}")

    schema_rejects = sorted((REJECTS / "schema").glob("reject-*.json"))
    if not schema_rejects:
        fail("no schema rejects")
    for path in schema_rejects:
        value = load(path)
        if schema_valid(path):
            fail(f"schema reject accepted: {path.name}")
        single_change(value, path)

    covered = set()
    semantic_rejects = sorted((REJECTS / "semantic").glob("reject-*.json"))
    for path in semantic_rejects:
        reason, sep, label = path.stem[len("reject-") :].partition("--")
        if not sep or not label or reason not in SEMANTIC_RULES:
            fail(
                f"semantic reject name must be reject-<rule>--<label>.json: {path.name}"
            )
            continue
        value = load(path)
        if not schema_valid(path):
            fail(f"semantic reject is not schema-valid: {path.name}")
        got = semantic_reasons(value)
        if got != {reason}:
            fail(
                f"semantic reject {path.name}: expected {{{reason}}}, got {sorted(got)}"
            )
        single_change(value, path)
        covered.add(reason)
    for rule in sorted(SEMANTIC_RULES - covered):
        fail(f"semantic rule without a reject: {rule}")

    # The in-memory path agrees with the file path.
    first = next(iter(examples.values()))
    if not schema_valid_value(first):
        fail("in-memory validation disagrees with file validation")

    # Bucketed interval-intersection straddling control:
    # 2_3 + 4_7 => sum in [6, 10], which straddles 4_7 and 8_15 (both valid),
    # while 2_3 (too small) and 16_31 (too large) fail.
    if not (
        bucketed_total_consistent("4_7", ["2_3", "4_7"])
        and bucketed_total_consistent("8_15", ["2_3", "4_7"])
        and not bucketed_total_consistent("2_3", ["2_3", "4_7"])
        and not bucketed_total_consistent("16_31", ["2_3", "4_7"])
        and bucketed_total_consistent("ge_1048576", ["ge_1048576", "1"])
        and not bucketed_total_consistent("524288_1048575", ["ge_1048576", "0"])
    ):
        fail("bucketed resource interval-intersection straddling control failed")

    if FAILURES:
        for f in FAILURES:
            print("FAIL " + f, file=sys.stderr)
        return 1
    print(
        f"structure-profile controls: proof ok ({len(schema.get('$defs', {}))} defs), "
        f"{len(examples)} examples, {len(schema_rejects)} schema rejects, {len(semantic_rejects)} semantic rejects"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

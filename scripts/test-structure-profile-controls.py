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
    "unevaluatedProperties",
    "dependentSchemas",
    "contentMediaType",
    "contentEncoding",
    "contentSchema",
    "$dynamicRef",
    "$anchor",
}
SUBSCHEMA_MAPS = ("properties", "$defs")
SUBSCHEMA_LISTS = ("allOf", "anyOf", "oneOf", "prefixItems")
SUBSCHEMA_ONE = (
    "items",
    "contains",
    "not",
    "if",
    "then",
    "else",
    "additionalProperties",
)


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
    """Return a list of (json-pointer, rule) violations; empty means proven."""
    out = []

    def walk(node, ptr, constrained):
        if not isinstance(node, dict):
            if node is True:
                out.append((ptr, "true_schema"))
            return
        for k in sorted(OPEN_KEYWORDS & node.keys()):
            out.append((ptr, "open_keyword:" + k))
        if "$ref" in node and not node["$ref"].startswith("#/$defs/"):
            out.append((ptr, "external_ref"))
        for key in ("const",):
            if key in node and not scalar_ok(node[key]):
                out.append((ptr, "const_value"))
        if "enum" in node and not (
            isinstance(node["enum"], list)
            and node["enum"]
            and all(scalar_ok(v) for v in node["enum"])
        ):
            out.append((ptr, "enum_value"))
        types = node.get("type")
        types = [types] if isinstance(types, str) else (types or [])
        fixed = "const" in node or "enum" in node
        if "number" in types:
            out.append((ptr, "number_type"))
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
        if (
            "array" in types
            and "prefixItems" in node
            and node.get("items") is not False
        ):
            out.append((ptr, "open_tuple"))
        # A leaf position must be constrained by type, const, enum or $ref.
        if not types and not fixed and "$ref" not in node and not constrained:
            if not any(
                k in node
                for k in SUBSCHEMA_LISTS
                + (
                    "if",
                    "not",
                    "properties",
                    "items",
                    "contains",
                    "minItems",
                    "maxItems",
                )
            ):
                out.append((ptr, "unconstrained_position"))
        for m in SUBSCHEMA_MAPS:
            for k, sub in sorted((node.get(m) or {}).items()):
                walk(sub, f"{ptr}/{m}/{k}", False)
        for m in SUBSCHEMA_LISTS:
            for i, sub in enumerate(node.get(m) or []):
                walk(sub, f"{ptr}/{m}/{i}", True)
        for m in SUBSCHEMA_ONE:
            if m in node and m != "additionalProperties":
                walk(
                    node[m],
                    f"{ptr}/{m}",
                    m in ("if", "then", "else", "not", "contains"),
                )
            elif m == "additionalProperties" and isinstance(node.get(m), dict):
                out.append((f"{ptr}/{m}", "schema_valued_additional_properties"))

    walk(schema, "#", False)
    return out


def check_proof(schema):
    violations = closed_vocabulary_violations(schema)
    for ptr, rule in violations:
        fail(f"closed vocabulary: {rule} at {ptr}")
    # The proof must catch each class of loophole.
    mutations = {
        "free_string": lambda s: s["properties"].__setitem__(
            "note", {"type": "string"}
        ),
        "open_object": lambda s: s.__setitem__("additionalProperties", True),
        "open_keyword:pattern": lambda s: s["$defs"].__setitem__(
            "x", {"type": "string", "enum": ["a"], "pattern": "^a$"}
        ),
        "open_keyword:propertyNames": lambda s: s["$defs"].__setitem__(
            "y",
            {
                "type": "object",
                "additionalProperties": False,
                "propertyNames": {"enum": ["a"]},
            },
        ),
        "schema_valued_additional_properties": lambda s: s.__setitem__(
            "additionalProperties", {"enum": ["1"]}
        ),
        "unbounded_integer": lambda s: s["$defs"].__setitem__(
            "uint", {"type": "integer", "minimum": 0}
        ),
        "number_type": lambda s: s["$defs"].__setitem__(
            "uint", {"type": "number", "minimum": 0, "maximum": 1}
        ),
        "enum_value": lambda s: s["$defs"].__setitem__(
            "size_class", {"enum": ["0", 1.5]}
        ),
        "external_ref": lambda s: s["properties"].__setitem__(
            "rules_revision", {"$ref": "https://example.invalid/x.json"}
        ),
        "untyped_array": lambda s: s["$defs"].__setitem__("z", {"type": "array"}),
    }
    for rule, mutate in mutations.items():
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
        if rank(d["resources"]) < max(rank(v) for v in wc["resources"].values()):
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

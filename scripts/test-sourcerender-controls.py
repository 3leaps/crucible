#!/usr/bin/env python3
"""Replay published synthetic byte-span witnesses. This is a fixture checker."""

import copy
from email import policy
from email.parser import BytesParser
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import tempfile
from xml.etree import ElementTree

BASE = Path(__file__).resolve().parents[1] / "schemas/sourcerender/v0"


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def unique_members(pairs):
    members = {}
    for key, value in pairs:
        require(key not in members, "duplicate-member")
        members[key] = value
    return members


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_members)


class Refusal(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def validate(schema, instance):
    subprocess.run(
        ["goneat", "validate", "data", "--schema-file", schema, "--data", instance],
        check=True,
    )


def artifact(metadata, raw):
    require(
        metadata["size"] == len(raw) and metadata["digest"] == digest(raw),
        "artifact-mismatch",
    )


def lineage(run, bodies, resolvers=None):
    producers = {}
    for key, source in run["sources"].items():
        artifact(source["artifact"], bodies[key])
        producers[key] = set()
    steps = set()
    for step in run["steps"]:
        inputs = set(step["inputs"])
        require(step["id"] not in steps and inputs <= producers.keys(), "invalid-step")
        steps.add(step["id"])
        for key, metadata in step["outputs"].items():
            require(key not in producers, "redefined-artifact")
            artifact(metadata, bodies[key])
            producers[key] = inputs
    anchors = run["anchors"]
    unresolved_profile_locators = []
    for anchor_id, anchor in anchors.items():
        key = anchor["artifact_id"]
        require(key in producers, "unknown-artifact")
        loc = anchor["locator"]
        raw = bodies[key]
        if loc["kind"] == "byte-span":
            start, end = loc["start"], loc["end"]
            require(
                0 <= start < end <= len(raw)
                and digest(raw[start:end]) == loc["slice_digest"],
                "bad-locator",
            )
        elif resolvers is not None and loc["kind"] in resolvers:
            resolvers[loc["kind"]](raw, loc["value"])
        elif resolvers is not None:
            unresolved_profile_locators.append((anchor_id, loc["kind"]))
        else:
            raise Refusal("unsupported-locator")
        parents = anchor["parents"]
        require(bool(parents) == bool(producers[key]), "missing-or-unexpected-parent")
        for parent in parents:
            require(
                parent in anchors and anchors[parent]["artifact_id"] in producers[key],
                "wrong-parent",
            )
    # Each parent crosses a step backwards, so every accepted path terminates at a source.
    return "inconclusive" if unresolved_profile_locators else "pass"


def replay_fields(run, bodies, recipe_path):
    step, join = run["steps"]
    require(
        digest(recipe_path.read_bytes()) == step["producer"]["config_digest"],
        "stale-recipe",
    )
    recipe = read(recipe_path)
    fields = []
    for source in step["inputs"]:
        root = ElementTree.fromstring(bodies[source])
        nodes = root.findall(recipe["field"])
        require(
            root.tag == recipe["record"] and len(nodes) == 1 and nodes[0].text,
            "ambiguous-field",
        )
        fields.append(nodes[0].text)
    require(bodies["fields"] == ("\n".join(fields) + "\n").encode(), "projection-loss")
    require(
        join["inputs"] == ["fields"]
        and bodies["selected"] == (" | ".join(fields) + "\n").encode(),
        "projection-loss",
    )


def observation_roles(claim, rule, anchors):
    require(
        all(key in anchors and "role" in anchors[key] for key in claim["evidence"]),
        "unresolved-evidence",
    )
    cited = {anchors[key]["role"] for key in claim["evidence"]}
    required = set(rule["required_roles"])
    require(required <= cited <= required.union(rule["optional_roles"]), "wrong-role")


def check_attribution(claim, anchors, expected):
    # The two copy-only fixtures have an independent source for each role.
    # For transformations that change the meaning or bytes, use a domain oracle.
    for key in claim["evidence"]:
        anchor = anchors[key]
        expected_source = expected[anchor["role"]]
        while anchor["parents"]:
            require(len(anchor["parents"]) == 1, "wrong-origin")
            parent = anchors[anchor["parents"][0]]
            require(
                parent["locator"]["slice_digest"] == anchor["locator"]["slice_digest"],
                "wrong-origin",
            )
            anchor = parent
        require(anchor["artifact_id"] == expected_source, "wrong-origin")


def reference_check(claims, reference, rendered):
    require(claims.keys() == reference.keys(), "omitted-or-extra")
    for key, claim in claims.items():
        require(claim["target"] == reference[key]["target"], "wrong-target")
        require(claim.get("value") == reference[key].get("value"), "wrong-value")
        require(claim["summary"] == reference[key]["text"], "wording-changed")
    # The synthetic plain-text edition displays one approved claim per line.
    require(
        rendered.decode().splitlines() == [v["text"] for v in reference.values()],
        "render-loss",
    )


def reject(reason, fn, *args):
    try:
        fn(*args)
    except Refusal as exc:
        if str(exc) == reason:
            return
        raise
    raise AssertionError("accepted negative control: " + reason)


def check_brief(brief, expected_digest, raw, claims):
    require(digest(raw) == expected_digest, "stale-brief")
    answered = set()
    for claim in claims.values():
        require(set(claim["answers"]) <= brief["questions"].keys(), "unknown-question")
        answered.update(claim["answers"])
    # These two references each require a supported comparison for every question.
    require(answered == brief["questions"].keys(), "unanswered-question")


def review_disposition(checks, required, claims):
    statuses = {}
    for check in checks:
        kind = check["kind"]
        require(
            kind in required and kind not in statuses, "unexpected-or-duplicate-check"
        )
        require(set(check.get("claim_ids", [])) <= claims.keys(), "unknown-claim")
        statuses[kind] = check["status"]
    if "finding" in statuses.values():
        return "finding"
    if statuses.keys() != set(required) or "inconclusive" in statuses.values():
        return "inconclusive"
    return "pass"


def check_example(folder):
    for name in ("profile", "brief", "evidence-run", "observations", "review"):
        validate(BASE / (name + ".schema.json"), folder / (name + ".json"))
    profile, brief, run, observations, review = [
        read(folder / (name + ".json"))
        for name in ("profile", "brief", "evidence-run", "observations", "review")
    ]
    for expected, name in [
        (run["profile_digest"], "profile"),
        (brief["profile_digest"], "profile"),
        (profile["parameters_schema_digest"], "target.schema"),
        (observations["evidence_run_digest"], "evidence-run"),
        (review["observations_digest"], "observations"),
        (review["reference_digest"], "reference"),
    ]:
        require(
            expected == digest((folder / (name + ".json")).read_bytes()),
            "stale-binding",
        )
    bodies = {
        p.stem: p.read_bytes() for p in folder.iterdir() if p.suffix in {".txt", ".xml"}
    }
    lineage(run, bodies)
    recipe_path = folder.parent / "field-selection.json"
    replay_fields(run, bodies, recipe_path)
    claims = observations["claims"]
    brief_bytes = (folder / "brief.json").read_bytes()
    check_brief(brief, observations["brief_digest"], brief_bytes, claims)
    reject(
        "stale-brief",
        check_brief,
        brief,
        observations["brief_digest"],
        brief_bytes + b" ",
        claims,
    )
    altered = copy.deepcopy(claims)
    altered["change"]["answers"] = ["another-question"]
    reject(
        "unknown-question",
        check_brief,
        brief,
        observations["brief_digest"],
        brief_bytes,
        altered,
    )
    reject(
        "unanswered-question",
        check_brief,
        brief,
        observations["brief_digest"],
        brief_bytes,
        {},
    )
    target_schema = folder / "target.schema.json"
    with tempfile.TemporaryDirectory() as tmp:
        parameter_file = Path(tmp) / "parameters.json"
        parameter_file.write_text(json.dumps(brief["parameters"]))
        validate(target_schema, parameter_file)
        for claim in claims.values():
            rule = profile["claim_kinds"][claim["kind"]]
            required, optional = (
                set(rule["required_roles"]),
                set(rule["optional_roles"]),
            )
            require(
                (required | optional) <= profile["source_roles"].keys()
                and not required & optional,
                "undeclared-or-ambiguous-role",
            )
            require(
                rule["target_schema_digest"] == digest(target_schema.read_bytes()),
                "stale-target-schema",
            )
            target = Path(tmp) / "target.json"
            target.write_text(json.dumps(claim["target"]))
            validate(target_schema, target)
            require(
                ("value_schema_digest" in rule) == ("value" in claim), "value-presence"
            )
            if "value" in claim:
                value_schema = folder / "value.schema.json"
                require(
                    digest(value_schema.read_bytes()) == rule["value_schema_digest"],
                    "stale-value-schema",
                )
                value_file = Path(tmp) / "value.json"
                value_file.write_text(json.dumps(claim["value"]))
                validate(value_schema, value_file)
            observation_roles(claim, rule, run["anchors"])
    reference = read(folder / "reference.json")
    check_attribution(claims["change"], run["anchors"], reference["change"]["origins"])
    artifact(review["rendered"], bodies["reader"])
    reference_check(claims, reference, bodies["reader"])
    checks = review["checks"]
    required = profile["required_checks"]
    require(review_disposition(checks, required, claims) == "pass", "incomplete-review")
    partial = checks[:1]
    assert review_disposition(partial, required, claims) == "inconclusive"
    assert (
        review_disposition([{**partial[0], "status": "finding"}], required, claims)
        == "finding"
    )
    assert (
        review_disposition(
            [{**checks[0], "status": "inconclusive"}, *checks[1:]], required, claims
        )
        == "inconclusive"
    )
    reject(
        "unexpected-or-duplicate-check",
        review_disposition,
        checks + partial,
        required,
        claims,
    )
    reject(
        "unexpected-or-duplicate-check",
        review_disposition,
        [{**checks[0], "kind": "undeclared"}],
        required,
        claims,
    )

    reject(
        "artifact-mismatch", lineage, run, {**bodies, "first": bodies["first"] + b" "}
    )
    bad = copy.deepcopy(run)
    bad["steps"][0]["producer"]["config_digest"] = digest(b"changed")
    reject("stale-recipe", replay_fields, bad, bodies, recipe_path)
    reject(
        "projection-loss",
        replay_fields,
        run,
        {**bodies, "fields": bodies["fields"].splitlines(True)[0]},
        recipe_path,
    )
    bad = copy.deepcopy(run)
    bad["steps"].reverse()
    reject("invalid-step", lineage, bad, bodies)
    bad = copy.deepcopy(run)
    bad["anchors"]["first-selected"]["parents"] = ["first"]
    reject("wrong-parent", lineage, bad, bodies)
    bad = copy.deepcopy(run)
    bad["anchors"]["first-field"]["locator"]["start"] += 1
    reject("bad-locator", lineage, bad, bodies)
    # A swapped pair still satisfies the generic role-set and shape checks.
    bad = copy.deepcopy(run["anchors"])
    left, right = bad["first-selected"], bad["second-selected"]
    left["role"], right["role"] = right["role"], left["role"]
    observation_roles(
        claims["change"], profile["claim_kinds"][claims["change"]["kind"]], bad
    )
    reject(
        "wrong-origin",
        check_attribution,
        claims["change"],
        bad,
        reference["change"]["origins"],
    )
    altered = copy.deepcopy(claims)
    altered["change"]["evidence"].pop()
    reject(
        "wrong-role",
        observation_roles,
        altered["change"],
        profile["claim_kinds"][altered["change"]["kind"]],
        run["anchors"],
    )
    if "value" in claims["change"]:
        altered = copy.deepcopy(claims)
        altered["change"]["value"]["current"] += 1
        reject("wrong-value", reference_check, altered, reference, bodies["reader"])
    altered = copy.deepcopy(claims)
    altered["change"]["target"] = {"level": "individual"}
    reject("wrong-target", reference_check, altered, reference, bodies["reader"])
    reject("omitted-or-extra", reference_check, {}, reference, bodies["reader"])
    reject("render-loss", reference_check, claims, reference, b"")
    print(
        f"[ok] {folder.name}: verified bindings, lineage, typed claim, rendered edition and negative controls"
    )


class DomIndex(HTMLParser):
    """Build deterministic /tag[n] element paths and normalized text content."""

    VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.child_counts = [{}]
        self.texts = {}

    def handle_starttag(self, tag, attrs):
        counts = self.child_counts[-1]
        idx = counts.get(tag, 0) + 1
        counts[tag] = idx
        parent_path = self.stack[-1][1] if self.stack else ""
        if tag in ("html", "head", "body") and idx == 1:
            path = f"{parent_path}/{tag}"
        else:
            path = f"{parent_path}/{tag}[{idx}]"
        self.texts.setdefault(path, [])
        if tag not in self.VOID_TAGS:
            self.stack.append((tag, path))
            self.child_counts.append({})

    def handle_endtag(self, tag):
        while self.stack:
            open_tag, _ = self.stack.pop()
            self.child_counts.pop()
            if open_tag == tag:
                break

    def handle_data(self, data):
        for _, path in self.stack:
            self.texts[path].append(data)

    def text_at(self, path):
        if path not in self.texts:
            return None
        return " ".join("".join(self.texts[path]).split())


def resolve_mhtml_dom(raw, value):
    """Independent profile:mhtml-dom/v1 locator resolver."""
    require(
        isinstance(value, dict)
        and {"mime_part", "content_id", "media_type", "dom_path", "text_digest"}
        <= value.keys(),
        "bad-locator",
    )
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    require(
        msg.get_content_type() == "multipart/related"
        and msg.is_multipart()
        and not msg.defects,
        "bad-locator",
    )
    parts = list(msg.iter_parts())
    part_index = value["mime_part"]
    require(
        isinstance(part_index, int) and 1 <= part_index <= len(parts), "bad-locator"
    )
    part = parts[part_index - 1]
    require(
        part.get_content_type() == value["media_type"]
        and part.get("Content-ID", "").strip("<>") == value["content_id"],
        "bad-locator",
    )
    payload = part.get_payload(decode=True)
    require(payload is not None and not part.defects, "bad-locator")
    html_text = payload.decode(part.get_content_charset() or "utf-8")
    dom = DomIndex()
    dom.feed(html_text)
    dom.close()
    extracted = dom.text_at(value["dom_path"])
    require(
        extracted is not None
        and digest(extracted.encode("utf-8")) == value["text_digest"],
        "bad-locator",
    )


class ReaderHtmlInspector(HTMLParser):
    """Extract CSP meta header, active-content flags, and rendered claim items/targets."""

    FORBIDDEN_TAGS = {
        "script",
        "iframe",
        "object",
        "embed",
        "svg",
        "math",
        "form",
        "base",
    }
    URI_ATTRS = {"href", "src", "action", "formaction", "xlink:href"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.csp = None
        self.unsafe_html = False
        self.items = {}
        self.targets = {}
        self._current_item = None
        self._current_text = []
        self._in_code = False
        self._code_buf = []
        self._last_item_id = None

    def handle_starttag(self, tag, attrs):
        tag_lower = tag.lower()
        if tag_lower in self.FORBIDDEN_TAGS:
            self.unsafe_html = True
        for name, val in attrs:
            name_lower = name.lower()
            if name_lower.startswith("on"):
                self.unsafe_html = True
            if name_lower in self.URI_ATTRS and val:
                cleaned = "".join(ch for ch in val if ord(ch) > 0x20).lower()
                if cleaned.startswith(("javascript:", "vbscript:", "data:")):
                    self.unsafe_html = True
        attr_map = {k.lower(): v for k, v in attrs}
        if tag_lower == "meta":
            raw_http_equiv = attr_map.get("http-equiv") or ""
            if raw_http_equiv.lower() == "content-security-policy":
                self.csp = attr_map.get("content", "")
            elif raw_http_equiv.strip().lower() == "refresh":
                self.unsafe_html = True
        elif tag_lower == "span" and "data-item" in attr_map:
            self._current_item = attr_map["data-item"]
            self._last_item_id = self._current_item
            self._current_text = []
        elif tag_lower == "code" and self._last_item_id is not None:
            self._in_code = True
            self._code_buf = []

    def handle_endtag(self, tag):
        tag_lower = tag.lower()
        if tag_lower == "span" and self._current_item is not None:
            self.items[self._current_item] = " ".join(
                "".join(self._current_text).split()
            )
            self._current_item = None
        elif tag_lower == "code" and self._in_code:
            self.targets[self._last_item_id] = json.loads("".join(self._code_buf))
            self._in_code = False

    def handle_data(self, data):
        if self._current_item is not None:
            self._current_text.append(data)
        elif self._in_code:
            self._code_buf.append(data)


def parse_strict_csp(csp_value):
    require(
        bool(csp_value)
        and csp_value.isascii()
        and all(ch in "\t\n\f\r" or 0x20 <= ord(ch) <= 0x7E for ch in csp_value),
        "unsafe-html-edition",
    )
    directives = {}
    for raw_part in csp_value.split(";"):
        part = raw_part.strip(" \t\r\n\f")
        if not part:
            continue
        tokens = re.split(r"[ \t\r\n\f]+", part)
        name = tokens[0].lower()
        require(name not in directives, "unsafe-html-edition")
        directives[name] = [t.lower() for t in tokens[1:]]
    require(
        directives.keys() <= {"default-src", "style-src", "base-uri"}
        and directives.get("default-src") == ["'none'"]
        and directives.get("base-uri") == ["'none'"],
        "unsafe-html-edition",
    )
    if "style-src" in directives:
        require(
            directives["style-src"] in (["'unsafe-inline'"], ["'none'"]),
            "unsafe-html-edition",
        )


def check_saved_page_lineage(claims, anchors, reference):
    require(claims.keys() == reference.keys(), "omitted-or-extra")
    for key, claim in claims.items():
        expected_digest = digest(reference[key]["quote"].encode("utf-8"))
        for aid in claim["evidence"]:
            anchor = anchors[aid]
            require(
                anchor["locator"]["kind"] == "byte-span"
                and anchor["locator"]["slice_digest"] == expected_digest
                and len(anchor["parents"]) == 1,
                "wrong-origin",
            )
            parent = anchors[anchor["parents"][0]]
            require(
                parent["locator"]["kind"] == "profile:mhtml-dom/v1"
                and parent["locator"]["value"]["text_digest"] == expected_digest,
                "wrong-origin",
            )


def check_reader_html(rendered_bytes, claims, reference):
    inspector = ReaderHtmlInspector()
    inspector.feed(rendered_bytes.decode("utf-8"))
    inspector.close()
    require(not inspector.unsafe_html, "unsafe-html-edition")
    parse_strict_csp(inspector.csp)
    require(
        claims.keys() == reference.keys()
        and inspector.items.keys() == reference.keys(),
        "render-loss",
    )
    for key, ref in reference.items():
        require(claims[key]["target"] == ref["target"], "wrong-target")
        require(inspector.items[key] in ref["accepted"], "render-loss")
        require(inspector.items[key] == claims[key]["summary"], "render-loss")
        require(inspector.targets.get(key) == ref["target"], "wrong-target")


def validate_rejects(schema, obj):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "invalid.json"
        path.write_text(json.dumps(obj, indent=2) + "\n")
        result = subprocess.run(
            ["goneat", "validate", "data", "--schema-file", schema, "--data", path],
            capture_output=True,
            encoding="utf-8",
        )
        if result.returncode == 0:
            raise AssertionError("schema accepted invalid object")


def check_saved_page(folder):
    for name in ("profile", "brief", "evidence-run", "observations", "review"):
        validate(BASE / (name + ".schema.json"), folder / (name + ".json"))
    validate(BASE / "review.schema.json", folder / "review-inconclusive.json")

    profile, brief, run, observations, review, review_inc = [
        read(folder / (name + ".json"))
        for name in (
            "profile",
            "brief",
            "evidence-run",
            "observations",
            "review",
            "review-inconclusive",
        )
    ]
    for expected, name in [
        (run["profile_digest"], "profile"),
        (brief["profile_digest"], "profile"),
        (profile["parameters_schema_digest"], "parameters.schema"),
        (observations["evidence_run_digest"], "evidence-run"),
        (review["observations_digest"], "observations"),
        (review_inc["observations_digest"], "observations"),
        (review["reference_digest"], "reference"),
        (review_inc["reference_digest"], "reference"),
    ]:
        require(
            expected == digest((folder / (name + ".json")).read_bytes()),
            "stale-binding",
        )

    bodies = {
        "page": (folder / "glaze-cake.mhtml").read_bytes(),
        "projected": (folder / "projected.txt").read_bytes(),
        "reader": (folder / "reader.html").read_bytes(),
    }

    # 1. With profile:mhtml-dom/v1 resolver registered: lineage + locators pass.
    resolvers = {"profile:mhtml-dom/v1": resolve_mhtml_dom}
    require(lineage(run, bodies, resolvers=resolvers) == "pass", "locator-failure")

    # 2. Without resolver registered: inconclusive (never pass), matching review-inconclusive.json.
    require(
        lineage(run, bodies, resolvers={}) == "inconclusive", "expected-inconclusive"
    )

    claims = observations["claims"]
    brief_bytes = (folder / "brief.json").read_bytes()
    check_brief(brief, observations["brief_digest"], brief_bytes, claims)

    target_schema = folder / "target.schema.json"
    params_schema = folder / "parameters.schema.json"
    with tempfile.TemporaryDirectory() as tmp:
        parameter_file = Path(tmp) / "parameters.json"
        parameter_file.write_text(json.dumps(brief["parameters"]))
        validate(params_schema, parameter_file)
        for claim in claims.values():
            rule = profile["claim_kinds"][claim["kind"]]
            require(
                rule["target_schema_digest"] == digest(target_schema.read_bytes()),
                "stale-target-schema",
            )
            target = Path(tmp) / "target.json"
            target.write_text(json.dumps(claim["target"]))
            validate(target_schema, target)
            observation_roles(claim, rule, run["anchors"])

    reference = read(folder / "reference.json")
    check_saved_page_lineage(claims, run["anchors"], reference)
    artifact(review["rendered"], bodies["reader"])
    artifact(review_inc["rendered"], bodies["reader"])
    check_reader_html(bodies["reader"], claims, reference)

    required = profile["required_checks"]
    require(
        review_disposition(review["checks"], required, claims) == "pass",
        "incomplete-review",
    )
    # Omitted optional claim_ids must be accepted cleanly (no KeyError).
    no_claim_ids_checks = [
        {k: v for k, v in c.items() if k != "claim_ids"} for c in review["checks"]
    ]
    require(
        review_disposition(no_claim_ids_checks, required, claims) == "pass",
        "incomplete-review",
    )
    require(
        review_disposition(review_inc["checks"], required, claims) == "inconclusive",
        "expected-inconclusive-review",
    )
    inc_by_kind = {c["kind"]: c["status"] for c in review_inc["checks"]}
    require(
        inc_by_kind.get("locator-resolution") == "inconclusive"
        and all(
            status == "pass"
            for kind, status in inc_by_kind.items()
            if kind != "locator-resolution"
        ),
        "wrong-inconclusive-check",
    )
    # Negative controls: stale rendered digest on review-inconclusive and wrong inconclusive check.
    reject(
        "artifact-mismatch",
        artifact,
        {**review_inc["rendered"], "digest": digest(b"stale")},
        bodies["reader"],
    )
    misattributed_inc = [
        {**c, "status": "pass"}
        if c["kind"] == "locator-resolution"
        else ({**c, "status": "inconclusive"} if c["kind"] == "render-readback" else c)
        for c in review_inc["checks"]
    ]
    mis_by_kind = {c["kind"]: c["status"] for c in misattributed_inc}
    require(mis_by_kind["locator-resolution"] != "inconclusive", "expected-mismatch")

    # Negative controls for saved-page MHTML / profile locator / basis fields / HTML readback.
    reject(
        "artifact-mismatch",
        lineage,
        run,
        {**bodies, "page": bodies["page"] + b" "},
        resolvers,
    )
    bad = copy.deepcopy(run)
    bad["anchors"]["src-glaze"]["locator"]["value"]["dom_path"] = "/html/body/p[99]"
    reject("bad-locator", lineage, bad, bodies, resolvers)

    bad = copy.deepcopy(run)
    bad["anchors"]["src-glaze"]["locator"]["value"]["text_digest"] = digest(b"tampered")
    reject("bad-locator", lineage, bad, bodies, resolvers)

    bad_no_origin_basis = copy.deepcopy(run)
    del bad_no_origin_basis["sources"]["page"]["origin_basis"]
    validate_rejects(BASE / "evidence-run.schema.json", bad_no_origin_basis)

    bad_no_time_basis = copy.deepcopy(run)
    del bad_no_time_basis["sources"]["page"]["acquired_at_basis"]
    validate_rejects(BASE / "evidence-run.schema.json", bad_no_time_basis)

    omitted_html = bodies["reader"].replace(b'data-item="glaze"', b'data-item="other"')
    reject("render-loss", check_reader_html, omitted_html, claims, reference)

    swapped_parent = copy.deepcopy(run["anchors"])
    swapped_parent["line-glaze"]["parents"] = ["src-flour"]
    reject(
        "wrong-origin",
        check_saved_page_lineage,
        claims,
        swapped_parent,
        reference,
    )

    bad_obs_target = copy.deepcopy(claims)
    bad_obs_target["glaze"]["target"] = {"component": "batter", "role": "ingredient"}
    reject(
        "wrong-target",
        check_reader_html,
        bodies["reader"],
        bad_obs_target,
        reference,
    )

    script_html = bodies["reader"].replace(
        b"</main>", b"<script>alert(1)</script></main>"
    )
    reject("unsafe-html-edition", check_reader_html, script_html, claims, reference)

    relaxed_csp_html = bodies["reader"].replace(
        b"base-uri 'none'",
        b"base-uri 'none'; script-src 'unsafe-inline'",
    )
    reject(
        "unsafe-html-edition", check_reader_html, relaxed_csp_html, claims, reference
    )

    onerror_html = bodies["reader"].replace(
        b"</main>",
        b'<img src="x" onerror="alert(1)"/></main>',
    )
    reject("unsafe-html-edition", check_reader_html, onerror_html, claims, reference)

    js_uri_html = bodies["reader"].replace(
        b'href="review.html#source-2"',
        b'href="javascript:alert(1)"',
    )
    reject("unsafe-html-edition", check_reader_html, js_uri_html, claims, reference)

    tab_js_uri_html = bodies["reader"].replace(
        b'href="review.html#source-2"',
        b'href="java&#9;script:alert(1)"',
    )
    reject("unsafe-html-edition", check_reader_html, tab_js_uri_html, claims, reference)

    spaced_js_uri_html = bodies["reader"].replace(
        b'href="review.html#source-2"',
        b'href="j a v a s c r i p t\n:alert(1)"',
    )
    reject(
        "unsafe-html-edition",
        check_reader_html,
        spaced_js_uri_html,
        claims,
        reference,
    )

    nbsp_csp_html = bodies["reader"].replace(
        b"default-src 'none'",
        "default-src\u00a0'none'".encode("utf-8"),
    )
    reject("unsafe-html-edition", check_reader_html, nbsp_csp_html, claims, reference)

    padded_csp_equiv_html = bodies["reader"].replace(
        b'http-equiv="Content-Security-Policy"',
        b'http-equiv=" Content-Security-Policy "',
    )
    reject(
        "unsafe-html-edition",
        check_reader_html,
        padded_csp_equiv_html,
        claims,
        reference,
    )

    meta_refresh_html = bodies["reader"].replace(
        b"</head>",
        b'<meta http-equiv="refresh" content="0;url=https://example.invalid"/></head>',
    )
    reject(
        "unsafe-html-edition",
        check_reader_html,
        meta_refresh_html,
        claims,
        reference,
    )

    print(
        f"[ok] {folder.name}: verified MHTML/DOM locator, inconclusive missing-resolver path, origin/time basis, and Go-rendered HTML readback"
    )


if __name__ == "__main__":
    for example in ("kitchen", "catalog"):
        check_example(BASE / "examples" / example)
    check_saved_page(BASE / "examples" / "saved-page")

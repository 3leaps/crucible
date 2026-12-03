#!/usr/bin/env python3
"""Synthetic shape/pin/semantic controls; no runtime or authority qualification.

Invocation set (PDR-0006): Python 3 stdlib and goneat JSON Schema validation.
No network requests or instance-selected executable/schema paths are used.

Fixtures on disk are the vectors. Schema rejects live in rejects/schema/ as
reject-<object>--<name>.json. Semantic rejects live in rejects/semantic/ as
reject-<reason>--<name>/ directories holding only the objects that differ from
the baseline; an absent object is the corresponding file in examples/. Ledger
rejects live in rejects/ledger/ as reject-<reason>--<name>/ledger.json: an
ordered list of registration results checked as one authority's record.
Vectors whose outcome depends on this checker's profile carry a
checker-profile.json label.
"""

import copy
import datetime as dt
import hashlib
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import unicodedata
import posixpath
from urllib.parse import parse_qsl, quote, urljoin, urlsplit, urlunsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = ROOT / "schemas/data-acquisition/v0"
EXAMPLES = BASE / "examples"
REJECTS = BASE / "rejects"
STANDARD = ROOT / "docs/standards/data-acquisition-contract.md"
KINDS = ("source-policy", "acquisition-plan", "registration-result")
SCHEMA_KINDS = KINDS + ("parameter-profile",)
FORBIDDEN_CREDENTIAL_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "upgrade",
        "proxy-authorization",
        "te",
        "trailer",
        "keep-alive",
        "range",
        "if-range",
        "if-none-match",
        "accept-encoding",
        "accept",
        "user-agent",
        "cookie",
    }
)
_tspec = importlib.util.spec_from_file_location(
    "rfc3339", ROOT / "scripts/rfc3339-instant.py"
)
_rfc3339 = importlib.util.module_from_spec(_tspec)
_tspec.loader.exec_module(_rfc3339)
_FRACTION = re.compile(r"[Tt]\d{2}:\d{2}:\d{2}\.(\d+)")
_ARRAY_INDEX_RE = re.compile(r"\A(?:0|[1-9][0-9]*)\Z")
MAX_IJSON_SAFE_INT = (1 << 53) - 1
# This checker's profile: exact instants to the microsecond, response-body
# byte meters only. Vectors that depend on it are labelled.
PROFILE = {"timestamp_resolution": "microsecond", "byte_basis": ["response_body"]}
PROFILE_REASONS = {
    "unrepresentable_precision": "timestamp_resolution",
    "unsupported_meter_basis": "byte_basis",
}
PLANS = (
    EXAMPLES / "acquisition-plan.json",
    EXAMPLES / "acquisition-plan-compromise.json",
)
BASELINE = {
    "source-policy": EXAMPLES / "source-policy.json",
    "acquisition-plan": EXAMPLES / "acquisition-plan.json",
}


class Refusal(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def _check_decoded_json(obj, max_depth=256):
    """Iterative check for lone UTF-16 surrogates (U+D800..U+DFFF) and nesting depth."""
    stack = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            raise ValueError("JSON nesting depth exceeded")
        if isinstance(cur, str):
            for ch in cur:
                if 0xD800 <= ord(ch) <= 0xDFFF:
                    raise ValueError("lone surrogate in decoded JSON")
        elif isinstance(cur, dict):
            for k, v in cur.items():
                stack.append((k, depth + 1))
                stack.append((v, depth + 1))
        elif isinstance(cur, list):
            for item in cur:
                stack.append((item, depth + 1))


def strict_load(raw):
    def pairs(items):
        keys = [k for k, _ in items]
        require(len(keys) == len(set(keys)), "duplicate_key")
        return dict(items)

    def reject_constant(_val):
        raise ValueError("non-JSON constant")

    parsed = json.loads(raw, object_pairs_hook=pairs, parse_constant=reject_constant)
    _check_decoded_json(parsed)
    return parsed


def instant(value):
    """Exact UTC instant. This checker resolves microseconds and refuses any
    finer non-zero fraction rather than truncating it."""
    require(isinstance(value, str) and value.endswith("Z"), "utc_required")
    m = _FRACTION.search(value)
    require(
        not (m and len(m.group(1)) > 6 and m.group(1)[6:].strip("0")),
        "unrepresentable_precision",
    )
    try:
        return _rfc3339.parse_rfc3339(value, reject_submicrosecond_nonzero=True)
    except ValueError:
        raise Refusal("invalid_time")


def invisible(c):
    """Whitespace, C0/C1 control or format character: never part of a v0 URL."""
    return c.isspace() or unicodedata.category(c) in ("Cc", "Cf")


def encoded(value):
    return (json.dumps(value, indent=2) + "\n").encode()


def digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def same_scope(a, b):
    return (
        set(a["target_ids"]) == set(b["target_ids"])
        and a["time_scope"] == b["time_scope"]
    )


def ceiling(meter, headroom_bps, interval):
    """Most a rolling-window meter can admit in interval, after headroom."""
    usable = meter["limit"] * (10000 - headroom_bps) // 10000
    windows = -(-interval // dt.timedelta(seconds=meter["window_seconds"]))
    return usable * windows


def rfc3986_encode(text):
    return quote(text.encode("utf-8"), safe=b"-._~")


def unsafe_param_char(c, allow_ascii_space=False):
    if allow_ascii_space and c == " ":
        return False
    return invisible(c)


def canonicalize_query(profile):
    seen = set()
    parts = []
    for entry in profile["parameters"]:
        name = entry["name"]
        value = entry["value"]
        require(
            not any(unsafe_param_char(c, allow_ascii_space=False) for c in name)
            and not any(unsafe_param_char(c, allow_ascii_space=True) for c in value),
            "unsafe_parameter_value",
        )
        if profile["duplicate_names"] == "forbid":
            require(name not in seen, "duplicate_parameter_name")
        seen.add(name)
        parts.append(rfc3986_encode(name) + "=" + rfc3986_encode(value))
    return "&".join(parts)


def normalized_host_port(u, reason="unsafe_next_page_url"):
    """Deterministic ASCII-only case-insensitive host profile; refuses raw IDN, percent-encoded hosts, and trailing dots."""
    require(bool(u.netloc) and u.netloc.isascii() and "%" not in u.netloc, reason)
    host = u.hostname
    require(bool(host), reason)
    require(host.isascii() and "%" not in host and not host.endswith("."), reason)
    port = u.port if u.port is not None else 443
    return host.lower(), port


def _check_raw_path_hygiene(raw_path):
    lowered = raw_path.lower()
    require(
        "\\" not in raw_path
        and "//" not in raw_path
        and "%2e" not in lowered
        and "%2f" not in lowered
        and "%5c" not in lowered,
        "unsafe_next_page_url",
    )
    segments = raw_path.split("/")
    require("." not in segments and ".." not in segments, "unsafe_next_page_url")


def check_next_page_url(endpoint_uri, allowed_path_prefix, next_url, request_url=None):
    require(
        "#" not in next_url
        and "\\" not in next_url
        and not any(invisible(c) for c in next_url),
        "unsafe_next_page_url",
    )
    try:
        raw_next = urlsplit(next_url)
    except ValueError:
        raise Refusal("unsafe_next_page_url")
    if raw_next.path:
        _check_raw_path_hygiene(raw_next.path)
    resolved = urljoin(request_url or endpoint_uri, next_url)
    require(
        "#" not in resolved
        and "\\" not in resolved
        and not any(invisible(c) for c in resolved),
        "unsafe_next_page_url",
    )
    try:
        base_u = urlsplit(endpoint_uri)
        next_u = urlsplit(resolved)
        base_origin = normalized_host_port(base_u)
        next_origin = normalized_host_port(next_u)
    except ValueError:
        raise Refusal("unsafe_next_page_url")
    require(
        next_u.scheme == "https"
        and not next_u.username
        and not next_u.password
        and "@" not in next_u.netloc
        and not next_u.fragment
        and next_origin == base_origin,
        "unsafe_next_page_url",
    )
    raw_path = next_u.path or "/"
    _check_raw_path_hygiene(raw_path)
    norm_path = posixpath.normpath(raw_path)
    prefix = allowed_path_prefix or (base_u.path or "/")
    norm_prefix = posixpath.normpath(prefix)
    require(
        norm_path == norm_prefix or norm_path.startswith(norm_prefix.rstrip("/") + "/"),
        "unsafe_next_page_url",
    )
    return resolved


def _split_link_params(rest):
    """Split RFC 8288 link parameters on ';' outside quoted strings (respecting backslash escapes)."""
    params = []
    buf = []
    in_quotes = False
    escaped = False
    for ch in rest:
        if escaped:
            buf.append(ch)
            escaped = False
        elif ch == "\\" and in_quotes:
            buf.append(ch)
            escaped = True
        elif ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif ch == ";" and not in_quotes:
            params.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        params.append("".join(buf).strip())
    return params


def parse_rfc8288_link_next(link_headers):
    """Extract RFC 8288 Link URI with rel token 'next'; refuse conflicting targets."""
    found = []
    for header in link_headers:
        items = []
        buf = []
        in_quotes = False
        in_angle = False
        escaped = False
        for ch in header:
            if escaped:
                buf.append(ch)
                escaped = False
            elif ch == "\\" and in_quotes:
                buf.append(ch)
                escaped = True
            elif ch == "<" and not in_quotes:
                in_angle = True
                buf.append(ch)
            elif ch == ">" and not in_quotes:
                in_angle = False
                buf.append(ch)
            elif ch == '"' and not in_angle:
                in_quotes = not in_quotes
                buf.append(ch)
            elif ch == "," and not in_quotes and not in_angle:
                items.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        if buf:
            items.append("".join(buf).strip())
        for item in items:
            if not item.startswith("<") or ">" not in item:
                continue
            uri, _, rest = item[1:].partition(">")
            for param in _split_link_params(rest):
                k, sep, v = param.partition("=")
                if not sep or k.strip().lower() != "rel":
                    continue
                val = v.strip()
                if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                    val = val[1:-1]
                tokens = [t.lower() for t in val.split()]
                if "next" in tokens:
                    found.append(uri)
    if not found:
        return None
    unique = list(dict.fromkeys(found))
    require(len(unique) == 1, "unsafe_next_page_url")
    return unique[0]


def resolve_json_pointer(doc, pointer):
    if pointer == "":
        return True, doc
    if not pointer.startswith("/"):
        return False, None
    cur = doc
    for raw_tok in pointer[1:].split("/"):
        tok = raw_tok.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and tok in cur:
            cur = cur[tok]
        elif (
            isinstance(cur, list)
            and _ARRAY_INDEX_RE.fullmatch(tok) is not None
            and int(tok) < len(cur)
        ):
            cur = cur[int(tok)]
        else:
            return False, None
    return True, cur


def strip_query_param(url, param_name):
    u = urlsplit(url)
    if not u.query:
        return url
    kept = []
    for part in u.query.split("&"):
        if not part:
            continue
        k, _, _ = part.partition("=")
        decoded_k = parse_qsl(k + "=", keep_blank_values=True)[0][0]
        if decoded_k == param_name or k == rfc3986_encode(param_name):
            continue
        kept.append(part)
    return urlunsplit((u.scheme, u.netloc, u.path, "&".join(kept), u.fragment))


MIN_RESOLVED_SECRET_BYTES = 8


def check_resolved_secret(secret):
    require(
        isinstance(secret, str)
        and len(secret.encode("utf-8")) >= MIN_RESOLVED_SECRET_BYTES
        and "\r" not in secret
        and "\n" not in secret
        and "\x00" not in secret,
        "credential_resolution_failed",
    )


def _secret_byte_regex(secret_bytes):
    """Build a non-backtracking regex matching each secret byte raw or as %XX (case-insensitive hex)."""
    parts = []
    for b in secret_bytes:
        raw_pat = re.escape(bytes([b]))
        hi = f"{b >> 4:x}"
        lo = f"{b & 0xF:x}"
        hi_pat = (
            f"[{hi}{hi.upper()}]".encode("ascii")
            if hi.isalpha()
            else hi.encode("ascii")
        )
        lo_pat = (
            f"[{lo}{lo.upper()}]".encode("ascii")
            if lo.isalpha()
            else lo.encode("ascii")
        )
        parts.append(b"(?:" + raw_pat + b"|%" + hi_pat + lo_pat + b")")
    return re.compile(b"".join(parts))


def _echoes_secret_bytes(data_bytes, secret):
    if secret is None:
        return False
    secret_bytes = secret.encode("utf-8")
    if secret_bytes in data_bytes:
        return True
    return _secret_byte_regex(secret_bytes).search(data_bytes) is not None


def _echoes_secret_str(text, secret):
    if secret is None or text is None:
        return False
    return _echoes_secret_bytes(text.encode("utf-8"), secret)


def _echoes_secret_json(obj, secret):
    if secret is None:
        return False
    if isinstance(obj, str):
        return _echoes_secret_str(obj, secret)
    if isinstance(obj, dict):
        return any(
            _echoes_secret_str(k, secret) or _echoes_secret_json(v, secret)
            for k, v in obj.items()
        )
    if isinstance(obj, list):
        return any(_echoes_secret_json(item, secret) for item in obj)
    return False


def prepare_request(endpoint_uri, canonical_query, placement, resolved_secret):
    """Build dispatch URL/headers, redacted URL, and credential-independent target identity."""
    base_url = endpoint_uri + ("?" + canonical_query if canonical_query else "")
    headers = {}
    redacted_headers = {}
    dispatch_url = base_url
    redacted_url = base_url
    if placement is not None:
        check_resolved_secret(resolved_secret)
        if placement["in"] == "header":
            hname = placement["header_name"]
            require(
                hname.lower() not in FORBIDDEN_CREDENTIAL_HEADERS,
                "unsafe_credential_placement",
            )
            scheme = placement.get("scheme")
            headers[hname] = (
                f"{scheme} {resolved_secret}" if scheme else resolved_secret
            )
            redacted_headers[hname] = f"{scheme} [REDACTED]" if scheme else "[REDACTED]"
        elif placement["in"] == "query":
            pname = placement["param_name"]
            require(not any(invisible(c) for c in pname), "unsafe_credential_placement")
            enc_name = rfc3986_encode(pname)
            enc_secret = rfc3986_encode(resolved_secret)
            sep = "&" if canonical_query else "?"
            dispatch_url = f"{base_url}{sep}{enc_name}={enc_secret}"
            redacted_url = f"{base_url}{sep}{enc_name}={rfc3986_encode('[REDACTED]')}"
    identity_source = (
        strip_query_param(dispatch_url, placement["param_name"])
        if placement is not None and placement["in"] == "query"
        else dispatch_url
    )
    return {
        "dispatch_url": dispatch_url,
        "dispatch_headers": headers,
        "redacted_url": redacted_url,
        "redacted_headers": redacted_headers,
        "target_request_identity": digest(identity_source.encode("utf-8")),
    }


def redact_public_evidence(raw_cursor=None, next_url=None, cred_query_param=None):
    public = {}
    private = {}
    if raw_cursor is not None:
        public["cursor_digest"] = digest(raw_cursor.encode("utf-8"))
        private["raw_cursor"] = raw_cursor
    if next_url is not None:
        stripped = (
            strip_query_param(next_url, cred_query_param)
            if cred_query_param
            else next_url
        )
        public["next_url_digest"] = digest(stripped.encode("utf-8"))
        private["next_url"] = stripped
    return public, private


def evaluate_paging_completion(
    pages_fetched, max_pages, has_more, budget_exhausted, aborted
):
    if aborted:
        return "aborted", None
    if not has_more:
        return "complete", None
    if budget_exhausted:
        return "truncated_budget", None
    if max_pages is not None and pages_fetched >= max_pages:
        return "truncated_max_pages", "paging_limit_exceeded"
    return "in_progress", None


def semantic(
    policy,
    plan,
    result,
    policy_bytes,
    plan_bytes,
    byte_basis=PROFILE["byte_basis"],
    parameter_profile=None,
    parameter_profile_bytes=None,
    runtime_probe=None,
):
    start = instant(plan["start_at"])
    created = instant(plan["created_at"])
    require(created <= start, "plan_time_order")
    terms = policy["access_terms"]
    require(terms["current_digest"] == terms["reviewed_digest"], "terms_changed")
    require(
        instant(terms["reviewed_at"]) <= start
        and instant(policy["meter_review"]["reviewed_at"]) <= start,
        "review_after_start",
    )
    meters = policy["meters"]
    require(
        set(policy["meter_review"]["unconfigured"])
        == {name for name in ("body_bytes", "errors") if name not in meters},
        "unreviewed_meter_absence",
    )
    for meter in meters.values():
        require(meter["limit"] > 0, "zero_meter")
        if "burst" in meter:
            require(0 < meter["burst"] <= meter["limit"], "burst_exceeds_window")
    # These controls select the response-body-only fixture profile. Transfer is
    # structurally valid, but is not qualified by this fixture consumer.
    require(
        meters.get("body_bytes", {}).get("basis", "response_body") in byte_basis,
        "unsupported_meter_basis",
    )
    require(policy["transport"]["concurrency_limit"] > 0, "zero_concurrency")
    cred_ref = policy["transport"]["credential_ref"]
    cred_placement = cred_ref.get("placement")
    cred_query_param = None
    if cred_placement is not None:
        if cred_placement["in"] == "header":
            require(
                cred_placement["header_name"].lower()
                not in FORBIDDEN_CREDENTIAL_HEADERS,
                "unsafe_credential_placement",
            )
        elif cred_placement["in"] == "query":
            cred_query_param = cred_placement["param_name"]
            require(
                not any(invisible(c) for c in cred_query_param),
                "unsafe_credential_placement",
            )
    dimensions = policy["target_set"]["dimensions"]
    require(
        len({d["name"] for d in dimensions}) == len(dimensions), "duplicate_dimension"
    )
    dimensions = {d["name"]: d for d in dimensions}
    targets = policy["target_set"]["targets"]
    require(len({t["id"] for t in targets}) == len(targets), "duplicate_target")
    for target in targets:
        raw_url = target["endpoint_uri"]
        # An empty query or fragment still carries its delimiter; refuse the
        # delimiter itself, and any invisible character.
        require(
            "?" not in raw_url
            and "#" not in raw_url
            and not any(invisible(c) for c in raw_url),
            "unsafe_target_url",
        )
        try:
            u = urlsplit(raw_url)
            _ = u.port
            normalized_host_port(u, reason="unsafe_target_url")
            require(
                u.scheme == "https"
                and u.hostname
                and not u.username
                and not u.password
                and not u.query
                and not u.fragment
                and "@" not in u.netloc,
                "unsafe_target_url",
            )
        except ValueError:
            raise Refusal("unsafe_target_url")
        for name, value in target["variants"].items():
            require(name in dimensions, "unknown_variant")
            dimension = dimensions[name]
            if dimension["kind"] == "enum":
                require(value in dimension["values"], "variant_outside_vocabulary")
            if dimension["kind"] == "timestamp":
                instant(value)
        require(set(target["variants"]) == set(dimensions), "missing_variant")
        paging = target.get("paging") or {}
        reserved_list = []
        if cred_query_param is not None:
            reserved_list.append(cred_query_param)
        for key in ("offset_param", "limit_param", "cursor_param"):
            if key in paging:
                pname = paging[key]
                require(
                    not any(
                        unsafe_param_char(c, allow_ascii_space=False) for c in pname
                    ),
                    "unsafe_parameter_value",
                )
                reserved_list.append(pname)
        require(
            len(reserved_list) == len(set(reserved_list)),
            "parameter_name_collision",
        )
        pp_pin = target.get("parameter_profile")
        if pp_pin is not None:
            require(
                parameter_profile is not None and parameter_profile_bytes is not None,
                "parameter_profile_pin_mismatch",
            )
            expected_pp = {
                "id": parameter_profile["profile_id"],
                "digest": digest(parameter_profile_bytes),
            }
            require(pp_pin == expected_pp, "parameter_profile_pin_mismatch")
            canonicalize_query(parameter_profile)
            pp_names = {entry["name"] for entry in parameter_profile["parameters"]}
            require(not (pp_names & set(reserved_list)), "parameter_name_collision")
    if runtime_probe is not None:
        pkind = runtime_probe["kind"]
        if pkind == "credential_resolution":
            if cred_ref["kind"] == "environment":
                require(
                    cred_ref["name"] in runtime_probe.get("available_env", []),
                    "credential_resolution_failed",
                )
            elif cred_ref["kind"] == "secret_store":
                require(
                    cred_ref["name"] in runtime_probe.get("available_secrets", []),
                    "credential_resolution_failed",
                )
            if cred_ref["kind"] != "none" and "resolved_secret" in runtime_probe:
                check_resolved_secret(runtime_probe["resolved_secret"])
        elif pkind == "next_page_url":
            t0 = targets[0]
            paging = t0.get("paging") or {}
            check_next_page_url(
                t0["endpoint_uri"],
                paging.get("allowed_path_prefix"),
                runtime_probe["next_url"],
                request_url=runtime_probe.get("request_url"),
            )
        elif pkind == "paging_completion":
            paging = targets[0].get("paging") or {}
            _, stop_reason = evaluate_paging_completion(
                runtime_probe["pages_fetched"],
                paging.get("max_pages"),
                runtime_probe["has_more"],
                runtime_probe["budget_exhausted"],
                runtime_probe["aborted"],
            )
            if stop_reason is not None:
                raise Refusal(stop_reason)
    expected_policy = {"id": policy["policy_id"], "digest": digest(policy_bytes)}
    require(plan["policy"] == expected_policy, "policy_pin_mismatch")
    require(
        plan["target_set_version"] == policy["target_set"]["version"],
        "target_set_version",
    )
    ids = {t["id"] for t in targets}
    for scope in (plan["original_scope"], plan["effective_scope"]):
        require(set(scope["target_ids"]) <= ids, "undeclared_target")
    original = plan["original_scope"]
    effective = plan["effective_scope"]
    cadence = plan.get("cadence_seconds")
    selected = plan.get("effective_cadence_seconds")
    changed = not same_scope(original, effective) or cadence != selected
    choice = plan.get("compromise")
    require(bool(choice) == changed, "compromise_required_or_spurious")
    if choice:
        require(instant(choice["chosen_at"]) <= created, "choice_after_plan")
        require(
            same_scope(choice["declared_scope_limit"], effective)
            and choice.get("effective_cadence_seconds") == selected,
            "scope_limit_mismatch",
        )
        kind = choice["kind"]
        if kind == "lower_frequency":
            require(
                plan["recurring"]
                and selected > cadence
                and same_scope(original, effective),
                "invalid_frequency_choice",
            )
        elif kind == "fewer_targets":
            require(
                set(effective["target_ids"]) < set(original["target_ids"])
                and effective["time_scope"] == original["time_scope"]
                and selected == cadence,
                "invalid_target_choice",
            )
        elif kind == "time_scope":
            require(
                set(effective["target_ids"]) == set(original["target_ids"])
                and effective["time_scope"] != original["time_scope"]
                and selected == cadence,
                "invalid_time_scope_choice",
            )
            # Actual time-scope narrowing is the work-manifest profile's job.
    if selected and "deletion_window_seconds" in policy:
        require(
            selected < policy["deletion_window_seconds"], "cadence_reaches_deletion"
        )
    headroom = policy.get("headroom_bps", 2000)
    if result:
        require(
            result["policy"] == expected_policy
            and result["entity"] == policy["entity"]
            and result["source"] == policy["source"],
            "registration_policy_binding",
        )
        require(
            result["plan"] == {"id": plan["plan_id"], "digest": digest(plan_bytes)},
            "registration_plan_binding",
        )
        require(instant(result["recorded_at"]) >= created, "registration_time_order")
        if result["outcome"] == "registered":
            a = result["allocation"]
            opens, closes = instant(a["opens_at"]), instant(a["closes_at"])
            require(closes > opens >= start, "invalid_allocation_window")
            require(a["requests"] > 0, "zero_allocation")
            require(
                all(name in a for name in ("body_bytes", "errors") if name in meters),
                "allocation_missing_meter",
            )
            require(
                all(name in meters for name in ("body_bytes", "errors") if name in a),
                "allocation_unconfigured_meter",
            )
            # One allocation alone must fit the parent ceiling. Allocation
            # sets are checked by ledger(); the authority checks its full record.
            require(
                all(
                    a[name] <= ceiling(meters[name], headroom, closes - opens)
                    for name in meters
                ),
                "allocation_exceeds_policy",
            )
    return {
        "headroom_bps": headroom,
        "byte_basis": meters.get("body_bytes", {}).get("basis", "response_body"),
    }


def ledger(policy, policy_bytes, plans, results):
    """Check an ordered record of registration results under one policy.

    plans maps a plan pin digest to (plan, plan_bytes). Each result must pass
    semantic() alone; the record must then agree on request identity and
    replay, and its distinct allocations must fit every span they occupy.
    """
    for r in results:
        found = plans.get(r["plan"]["digest"])
        require(
            found and found[0]["plan_id"] == r["plan"]["id"],
            "registration_plan_binding",
        )
        semantic(policy, found[0], r, policy_bytes, found[1])
    keys, requests = {}, {}
    for r in results:
        keys.setdefault(r["idempotency_key"], set()).add(r["request_id"])
        requests.setdefault(r["request_id"], set()).add(r["idempotency_key"])
    require(
        all(len(v) == 1 for v in keys.values())
        and all(len(v) == 1 for v in requests.values()),
        "request_identity_mismatch",
    )
    originals = {}
    for r in results:
        proposal = (r["request_id"], r["policy"], r["plan"])
        first = originals.setdefault(r["idempotency_key"], {"proposal": proposal})
        require(first["proposal"] == proposal, "replay_mismatch")
        # After a final result, every later entry for the key must be exactly
        # that result; a non-final outcome there is not a conforming replay.
        if "result" in first:
            require(r == first["result"], "replay_mismatch")
        elif r["outcome"] in ("rejected", "registered"):
            first["result"] = r
    registered = [
        o["result"]
        for o in originals.values()
        if o.get("result", {}).get("outcome") == "registered"
    ]
    ids = [r["allocation"]["id"] for r in registered]
    require(len(ids) == len(set(ids)), "duplicate_allocation")
    meters = policy["meters"]
    headroom = policy.get("headroom_bps", 2000)
    spans = [
        (instant(r["allocation"]["opens_at"]), instant(r["allocation"]["closes_at"]), r)
        for r in registered
    ]
    # Intervals are half-open. Allocations wholly inside a span share every
    # rolling window that covers it, so their sum must fit its ceiling.
    for start in {s for s, _, _ in spans}:
        for end in {e for _, e, _ in spans}:
            if end <= start:
                continue
            inside = [r["allocation"] for s, e, r in spans if s >= start and e <= end]
            for name in meters:
                require(
                    sum(a[name] for a in inside)
                    <= ceiling(meters[name], headroom, end - start),
                    "allocations_exceed_policy",
                )
    return len(registered)


def shape_file(kind, path):
    completed = subprocess.run(
        [
            "goneat",
            "validate",
            "data",
            "--schema-file",
            str(BASE / (kind + ".schema.json")),
            "--data",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.returncode == 0


def shape(kind, value):
    with tempfile.TemporaryDirectory(prefix="acquisition-control-") as tmp:
        path = pathlib.Path(tmp) / "instance.json"
        path.write_bytes(encoded(value))
        return shape_file(kind, path)


def check_case(paths):
    """Strict-load, shape-check and semantically check one case.

    Returns None on acceptance or the refusal reason. A shape failure is
    reported as "shape:<kind>" so a semantic vector cannot pass by accident.
    """
    raw = {kind: path.read_bytes() for kind, path in paths.items()}
    try:
        objects = {kind: strict_load(b) for kind, b in raw.items()}
    except Refusal as error:
        return str(error)
    for kind, path in paths.items():
        if kind == "runtime-probe":
            continue
        if not shape_file(kind, path):
            return "shape:" + kind
    try:
        semantic(
            objects["source-policy"],
            objects["acquisition-plan"],
            objects.get("registration-result"),
            raw["source-policy"],
            raw["acquisition-plan"],
            parameter_profile=objects.get("parameter-profile"),
            parameter_profile_bytes=raw.get("parameter-profile"),
            runtime_probe=objects.get("runtime-probe"),
        )
    except Refusal as error:
        return str(error)
    return None


def case_paths(directory):
    paths = dict(BASELINE)
    for kind in SCHEMA_KINDS + ("runtime-probe",):
        candidate = directory / (kind + ".json")
        if candidate.exists():
            paths[kind] = candidate
    return paths


def diff_paths(a, b, at=""):
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                out.append(at + "/" + key)
            else:
                out += diff_paths(a[key], b[key], at + "/" + key)
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += diff_paths(x, y, at + "/" + str(i))
        return out
    return [] if a == b else [at or "/"]


def standard_reasons():
    text = STANDARD.read_text()
    section = text.split("\n## Refusal reasons\n", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"^\| `([a-z_]+)` +\|", section, re.M))


def readme_rows(path):
    return set(re.findall(r"^\| `([a-z0-9_-]+)` +\|", path.read_text(), re.M))


def positive_controls():
    schemas = [json.loads((BASE / (k + ".schema.json")).read_text()) for k in KINDS]
    require(
        all(s["$defs"] == schemas[0]["$defs"] for s in schemas),
        "shared_definitions_drift",
    )
    policy_bytes = BASELINE["source-policy"].read_bytes()
    policy = strict_load(policy_bytes)
    plan_bytes = BASELINE["acquisition-plan"].read_bytes()
    plan = strict_load(plan_bytes)
    for name in ("acquisition-plan.json", "acquisition-plan-compromise.json"):
        paths = dict(BASELINE, **{"acquisition-plan": EXAMPLES / name})
        require(check_case(paths) is None, "baseline:" + name)
    for outcome in ("unavailable", "rejected", "indeterminate", "registered"):
        paths = dict(
            BASELINE,
            **{"registration-result": EXAMPLES / ("registration-" + outcome + ".json")},
        )
        require(check_case(paths) is None, "baseline:" + outcome)
    result = semantic(policy, plan, None, policy_bytes, plan_bytes)
    require(
        result == {"headroom_bps": 2000, "byte_basis": "response_body"},
        "default_projection",
    )
    require(
        plan["work_manifest"]["digest"]
        == digest((EXAMPLES / "work-manifest.json").read_bytes()),
        "work_pin_mismatch",
    )
    registered = strict_load((EXAMPLES / "registration-registered.json").read_bytes())
    require(
        registered["authority"]["profile"]["digest"]
        == digest((EXAMPLES / "authority-profile.json").read_bytes()),
        "authority_profile_pin",
    )
    # Ceiling boundary: 10 requests/s at 20% headroom admits 8/s, so a
    # 60-second allocation of exactly 480 fits; the reject vector asks for 481.
    boundary = copy.deepcopy(registered)
    boundary["allocation"]["requests"] = 480
    semantic(policy, plan, boundary, policy_bytes, plan_bytes)
    # An interval just over 60 windows spans 61, so 61 * 8 requests fit.
    boundary["allocation"]["closes_at"] = "2026-01-02T00:01:00.000001Z"
    boundary["allocation"]["requests"] = 488
    semantic(policy, plan, boundary, policy_bytes, plan_bytes)
    # Exact instants: equal creation and start, and a microsecond fraction
    # with zero padding beyond six digits, are both accepted.
    same = copy.deepcopy(plan)
    same["created_at"] = same["start_at"] = "2026-01-02T00:00:00.000001000Z"
    semantic(policy, same, None, policy_bytes, encoded(same))
    # The parser accepts a lowercase t separator; the precision guard must too.
    require(
        instant("2026-01-02t00:00:00.000001000Z") == instant(same["start_at"]),
        "lowercase_t_zero_padding",
    )
    # Percent-escaped delimiters are ordinary path content, and non-ASCII
    # letters are not invisible; both stay acceptable.
    escaped = copy.deepcopy(policy)
    escaped["target_set"]["targets"][0]["endpoint_uri"] = (
        "https://example.invalid/obs%3Fkey%23frag/caf\u00e9"
    )
    escaped_plan = copy.deepcopy(plan)
    escaped_plan["policy"]["digest"] = digest(encoded(escaped))
    require(shape("source-policy", escaped), "escaped_path_shape")
    semantic(escaped, escaped_plan, None, encoded(escaped), encoded(escaped_plan))
    # Target bounds: a policy catalog holds at most 4096 targets and one plan
    # scope selects at most 256; neither bound splits or widens the other.
    wide = copy.deepcopy(policy)
    template = wide["target_set"]["targets"][0]
    wide["target_set"]["targets"] = [
        dict(copy.deepcopy(template), id="t%04d" % i) for i in range(4096)
    ]
    require(shape("source-policy", wide), "policy_target_bound_accepted")
    wide_bytes = encoded(wide)
    selected = copy.deepcopy(plan)
    selected["policy"]["digest"] = digest(wide_bytes)
    ids = ["t%04d" % i for i in range(256)]
    selected["original_scope"]["target_ids"] = ids
    selected["effective_scope"]["target_ids"] = list(ids)
    require(shape("acquisition-plan", selected), "plan_target_bound_accepted")
    semantic(wide, selected, None, wide_bytes, encoded(selected))
    wide["target_set"]["targets"].append(dict(copy.deepcopy(template), id="t4096"))
    require(not shape("source-policy", wide), "policy_target_bound_exceeded")
    # A body-byte meter without basis projects the response_body default.
    default_policy = copy.deepcopy(policy)
    default_policy["meters"]["body_bytes"] = {
        "algorithm": "rolling_window",
        "limit": 1024,
        "window_seconds": 1,
    }
    default_policy["meter_review"]["unconfigured"] = ["errors"]
    default_plan = copy.deepcopy(plan)
    default_plan["policy"]["digest"] = digest(encoded(default_policy))
    require(shape("source-policy", default_policy), "default_meter_shape")
    require(
        semantic(default_policy, default_plan, None, encoded(default_policy), b"")
        == result,
        "explicit_meter_default_projection",
    )
    compromise_bytes = (EXAMPLES / "acquisition-plan-compromise.json").read_bytes()
    compromise_plan = strict_load(compromise_bytes)
    coverage_path = EXAMPLES / "coverage-planning-scope.json"
    coverage = strict_load(coverage_path.read_bytes())
    checked = subprocess.run(
        [
            "goneat",
            "validate",
            "data",
            "--schema-file",
            str(
                ROOT
                / "schemas/coverage-attestation/v0/coverage-attestation.schema.json"
            ),
            "--data",
            str(coverage_path),
        ],
        capture_output=True,
    )
    require(checked.returncode == 0, "coverage_shape")
    choice = compromise_plan["compromise"]
    partition = coverage["claims"][0]["scope"]["partition"]
    require(
        partition["plan_digest"] == digest(compromise_bytes), "coverage_plan_binding"
    )
    require(
        json.loads(partition["declared_scope_limit"]) == choice["declared_scope_limit"]
        and int(partition["effective_cadence_seconds"])
        == choice["effective_cadence_seconds"],
        "coverage_scope_flow",
    )
    actor = choice["chosen_by"]
    require(
        partition["chosen_by"]
        == actor["kind"] + ":" + actor["scope"] + "/" + actor["id"]
        and partition["chosen_at"] == choice["chosen_at"]
        and partition["reason"] == choice["reason"],
        "coverage_choice_flow",
    )
    require(
        coverage["coverage_state"] == "unknown"
        and coverage["protection"]["default_action"] == "block_export"
        and "volume" not in coverage["claims"][0]
        and coverage["gaps"][0]["note"] == choice["exclusions"][0],
        "coverage_overclaim",
    )
    # RFC 6901 array indices are ASCII digits only (no non-ASCII digits, no leading zeros, no trailing newline).
    require(
        resolve_json_pointer({"items": [10, 20]}, "/items/0") == (True, 10),
        "pointer_ascii_zero",
    )
    require(
        resolve_json_pointer({"items": [10, 20]}, "/items/01") == (False, None),
        "pointer_leading_zero",
    )
    require(
        resolve_json_pointer({"items": [10, 20]}, "/items/\u00b2") == (False, None),
        "pointer_non_ascii_digit",
    )
    require(
        resolve_json_pointer({"items": [[], []]}, "/items/0\n") == (False, None),
        "pointer_trailing_newline",
    )
    # Malformed body_raw (NaN, duplicate keys, oversized int, deep nesting, literal/escaped lone surrogates)
    # must abort cleanly with zero pages committed; valid surrogate pairs must succeed.
    for bad_raw in (
        '{"items":[NaN],"next":null}',
        '{"items":[1],"next":"a","next":null}',
        '{"items":[],"next":null,"big":' + ("9" * 5000) + "}",
        '{"next":null,"extra":' + ("[" * 10000) + ("]" * 10000) + "}",
        '{"items":["\ud800"],"next":null}',
        '{"items":["\\ud800"],"next":null}',
        '{"items":["\\udfff"],"next":null}',
        '{"\\ud800":1,"items":[],"next":null}',
        '{"items":[1],"next":"\\ud800"}',
        '{"items":[1],"next":"\\udfff"}',
    ):
        res_bad = walk_pages(
            {
                "endpoint_uri": "https://example.invalid/api/v1/series",
                "paging": {
                    "style": "cursor",
                    "completion_rule": "no_next_cursor",
                    "page_size_max": 10,
                    "cursor_param": "cursor",
                    "cursor_field": "/next",
                    "max_pages": 5,
                    "artifact_mode": "per_page",
                },
                "responses": [{"status": 200, "body_raw": bad_raw}],
            }
        )
        require(
            res_bad["completion_state"] == "aborted"
            and res_bad["pages_fetched"] == 0
            and res_bad["page_digests"] == [],
            "bad_body_raw_not_aborted",
        )
    res_pair = walk_pages(
        {
            "endpoint_uri": "https://example.invalid/api/v1/series",
            "paging": {
                "style": "cursor",
                "completion_rule": "no_next_cursor",
                "page_size_max": 10,
                "cursor_param": "cursor",
                "cursor_field": "/next",
                "max_pages": 5,
                "artifact_mode": "per_page",
            },
            "responses": [
                {"status": 200, "body_raw": '{"items":["\\ud83d\\ude00"],"next":null}'}
            ],
        }
    )
    require(
        res_pair["completion_state"] == "complete"
        and res_pair["pages_fetched"] == 1
        and len(res_pair["page_digests"]) == 1,
        "valid_surrogate_pair_rejected",
    )
    # secret_store credentials must resolve from trusted store, never from available_env.
    ss_policy = copy.deepcopy(policy)
    ss_policy["transport"]["credential_ref"] = {
        "kind": "secret_store",
        "name": "provider_api_key",
        "placement": {"in": "header", "header_name": "X-Api-Key"},
    }
    ss_plan = copy.deepcopy(plan)
    ss_policy_bytes = encoded(ss_policy)
    ss_plan["policy"]["digest"] = digest(ss_policy_bytes)
    ss_plan_bytes = encoded(ss_plan)
    try:
        semantic(
            ss_policy,
            ss_plan,
            None,
            ss_policy_bytes,
            ss_plan_bytes,
            runtime_probe={
                "kind": "credential_resolution",
                "available_env": ["provider_api_key"],
            },
        )
        raise Refusal("secret_store_consulted_env")
    except Refusal as err:
        require(
            str(err) == "credential_resolution_failed", "secret_store_wrong_refusal"
        )
    semantic(
        ss_policy,
        ss_plan,
        None,
        ss_policy_bytes,
        ss_plan_bytes,
        runtime_probe={
            "kind": "credential_resolution",
            "available_secrets": ["provider_api_key"],
            "resolved_secret": "trusted-store-secret",
        },
    )
    # Resolved secret minimum 8 UTF-8 bytes (empty, 7-byte ASCII, 6-byte multi-byte refused; 8-byte accepted).
    for short_secret in ("", "short7!", "\u00e9\u00e9\u00e9"):
        try:
            semantic(
                ss_policy,
                ss_plan,
                None,
                ss_policy_bytes,
                ss_plan_bytes,
                runtime_probe={
                    "kind": "credential_resolution",
                    "available_secrets": ["provider_api_key"],
                    "resolved_secret": short_secret,
                },
            )
            raise Refusal("short_secret_not_refused")
        except Refusal as err:
            require(
                str(err) == "credential_resolution_failed",
                "short_secret_wrong_refusal",
            )
    for ok_secret in ("exact008", "\u00e9\u00e9\u00e9\u00e9"):
        semantic(
            ss_policy,
            ss_plan,
            None,
            ss_policy_bytes,
            ss_plan_bytes,
            runtime_probe={
                "kind": "credential_resolution",
                "available_secrets": ["provider_api_key"],
                "resolved_secret": ok_secret,
            },
        )
    return result


def _contains_sensitive_token(obj, tokens):
    if isinstance(obj, str):
        return any(tok in obj for tok in tokens)
    if isinstance(obj, dict):
        return any(
            _contains_sensitive_token(k, tokens) or _contains_sensitive_token(v, tokens)
            for k, v in obj.items()
        )
    if isinstance(obj, list):
        return any(_contains_sensitive_token(item, tokens) for item in obj)
    return False


def walk_pages(inp):
    """Scripted multi-page walk simulating request rendering, confinement, and completion."""
    endpoint_uri = inp["endpoint_uri"]
    profile = inp.get("parameter_profile")
    base_query = canonicalize_query(profile) if profile is not None else ""
    placement = inp.get("placement")
    secret = inp.get("resolved_secret")
    paging = inp["paging"]
    style = paging["style"]
    rule = paging["completion_rule"]
    max_pages = paging["max_pages"]
    page_size_max = paging["page_size_max"]
    budget_requests = inp.get("budget_requests")
    resume = inp.get("resume_from") or {}
    cred_qparam = (
        placement["param_name"]
        if placement is not None and placement["in"] == "query"
        else None
    )

    pages_fetched = resume.get("pages_fetched", 0)
    offset = resume.get("offset", paging.get("initial_offset", 0))
    cursor = resume.get("raw_cursor")
    next_link_url = resume.get("next_url")
    seen_cursors = {cursor} if cursor is not None else set()
    seen_urls = {next_link_url} if next_link_url is not None else set()
    expected_total = None
    requests_sent = 0
    redacted_requests = []
    redacted_headers_seq = []
    page_digests = []
    private_journal = []
    public_positions = []
    completion_state = "in_progress"
    stop_reason = None

    for resp in inp["responses"]:
        if budget_requests is not None and requests_sent >= budget_requests:
            completion_state, stop_reason = evaluate_paging_completion(
                pages_fetched, max_pages, True, True, False
            )
            break
        if style == "link_next" and next_link_url is not None:
            # Followed Link URLs are used as given (parameter_profile NOT re-applied)
            u = urlsplit(next_link_url)
            req = prepare_request(
                urlunsplit((u.scheme, u.netloc, u.path, "", "")),
                u.query,
                placement,
                secret,
            )
        else:
            extra = []
            if style == "offset_limit":
                extra.append(f"{rfc3986_encode(paging['offset_param'])}={offset}")
                extra.append(f"{rfc3986_encode(paging['limit_param'])}={page_size_max}")
            elif style == "cursor" and cursor is not None:
                extra.append(
                    f"{rfc3986_encode(paging['cursor_param'])}={rfc3986_encode(cursor)}"
                )
            q = "&".join(p for p in ([base_query] + extra) if p)
            req = prepare_request(endpoint_uri, q, placement, secret)

        current_req_uncred = (
            strip_query_param(req["dispatch_url"], cred_qparam)
            if cred_qparam
            else req["dispatch_url"]
        )
        seen_urls.add(current_req_uncred)

        requests_sent += 1
        redacted_url = req["redacted_url"]
        if style == "cursor" and cursor is not None:
            enc_cp = rfc3986_encode(paging["cursor_param"])
            enc_cv = rfc3986_encode(cursor)
            redacted_url = redacted_url.replace(
                f"{enc_cp}={enc_cv}",
                f"{enc_cp}={rfc3986_encode('[REDACTED]')}",
            )
        elif style == "link_next" and next_link_url is not None:
            ru = urlsplit(redacted_url)
            if ru.query:
                redacted_url = urlunsplit(
                    (ru.scheme, ru.netloc, ru.path, rfc3986_encode("[REDACTED]"), "")
                )
        redacted_requests.append(redacted_url)
        redacted_headers_seq.append(req["redacted_headers"])
        status = resp.get("status", 200)
        if status == 429 or status >= 500:
            # Transient rate-limit or server error: retry same page index; request remains charged
            continue
        if not (200 <= status < 300):
            # 1xx, 3xx (redirect refused), 401/403, and other 4xx never commit a page
            completion_state, stop_reason = evaluate_paging_completion(
                pages_fetched, max_pages, True, False, True
            )
            break

        if "body_raw" in resp:
            raw_text = resp["body_raw"]
            if not isinstance(raw_text, str):
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            try:
                body_bytes = raw_text.encode("utf-8")
                body = strict_load(body_bytes)
            except (UnicodeEncodeError, ValueError, Refusal, RecursionError):
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
        else:
            body = resp.get("body", {})
            if not isinstance(body, (dict, list)):
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            body_bytes = json.dumps(body, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        if not isinstance(body, (dict, list)):
            completion_state, stop_reason = evaluate_paging_completion(
                pages_fetched, max_pages, True, False, True
            )
            break

        # Refuse page before keeping/committing if raw or percent-encoded secret appears in raw body or decoded JSON keys/values.
        if _echoes_secret_bytes(body_bytes, secret) or _echoes_secret_json(
            body, secret
        ):
            completion_state, stop_reason = evaluate_paging_completion(
                pages_fetched, max_pages, True, False, True
            )
            break

        items = None
        if "items_pointer" in paging:
            found, items = resolve_json_pointer(body, paging["items_pointer"])
            if not found or not isinstance(items, list) or len(items) > page_size_max:
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break

        has_more = False
        if style == "offset_limit":
            next_offset = offset + len(items)
            if rule == "empty_page":
                has_more = len(items) > 0
            elif rule == "total_count":
                found_t, total = resolve_json_pointer(body, paging["total_field"])
                if (
                    not found_t
                    or not isinstance(total, int)
                    or isinstance(total, bool)
                    or total < 0
                    or total > MAX_IJSON_SAFE_INT
                    or (expected_total is not None and total != expected_total)
                ):
                    completion_state, stop_reason = evaluate_paging_completion(
                        pages_fetched, max_pages, True, False, True
                    )
                    break
                expected_total = total
                if len(items) == 0 and next_offset < total:
                    completion_state, stop_reason = evaluate_paging_completion(
                        pages_fetched, max_pages, True, False, True
                    )
                    break
                has_more = next_offset < total
            offset = next_offset
            pages_fetched += 1
            page_digests.append(digest(body_bytes))
            private_journal.append({"pages_fetched": pages_fetched, "offset": offset})
            public_positions.append({"pages_fetched": pages_fetched, "offset": offset})
        elif style == "cursor":
            found_c, next_cur = resolve_json_pointer(body, paging["cursor_field"])
            if found_c and next_cur is not None and not isinstance(next_cur, str):
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            cursor = (
                next_cur
                if (found_c and isinstance(next_cur, str) and next_cur != "")
                else None
            )
            if cursor is not None and _echoes_secret_str(cursor, secret):
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            if cursor is not None and cursor in seen_cursors:
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            if rule == "empty_page" and len(items) > 0 and cursor is None:
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            if cursor is not None:
                seen_cursors.add(cursor)
            if rule == "no_next_cursor":
                has_more = cursor is not None
            elif rule == "empty_page":
                has_more = len(items) > 0
            pages_fetched += 1
            page_digests.append(digest(body_bytes))
            pub, priv = redact_public_evidence(raw_cursor=cursor)
            private_journal.append({"pages_fetched": pages_fetched, **priv})
            public_positions.append({"pages_fetched": pages_fetched, **pub})
        elif style == "link_next":
            link_headers = resp.get("headers", {}).get("Link", [])
            if isinstance(link_headers, str):
                link_headers = [link_headers]
            raw_next = parse_rfc8288_link_next(link_headers)
            if raw_next is not None:
                resolved_next = check_next_page_url(
                    endpoint_uri,
                    paging.get("allowed_path_prefix"),
                    raw_next,
                    request_url=current_req_uncred,
                )
                # Strip echoed query credential before journaling and before next dispatch;
                # header placement strips nothing.
                next_link_url = (
                    strip_query_param(resolved_next, cred_qparam)
                    if cred_qparam
                    else resolved_next
                )
                if _echoes_secret_str(next_link_url, secret):
                    completion_state, stop_reason = evaluate_paging_completion(
                        pages_fetched, max_pages, True, False, True
                    )
                    break
                if next_link_url in seen_urls:
                    completion_state, stop_reason = evaluate_paging_completion(
                        pages_fetched, max_pages, True, False, True
                    )
                    break
            else:
                next_link_url = None
            if rule == "empty_page" and len(items) > 0 and next_link_url is None:
                completion_state, stop_reason = evaluate_paging_completion(
                    pages_fetched, max_pages, True, False, True
                )
                break
            if rule == "no_next_link":
                has_more = next_link_url is not None
            elif rule == "empty_page":
                has_more = len(items) > 0
            pages_fetched += 1
            page_digests.append(digest(body_bytes))
            pub, priv = redact_public_evidence(
                next_url=next_link_url, cred_query_param=cred_qparam
            )
            private_journal.append({"pages_fetched": pages_fetched, **priv})
            public_positions.append({"pages_fetched": pages_fetched, **pub})

        budget_out = budget_requests is not None and requests_sent >= budget_requests
        completion_state, stop_reason = evaluate_paging_completion(
            pages_fetched, max_pages, has_more, budget_out, False
        )
        if completion_state != "in_progress":
            break

    public_surfaces = {
        "redacted_requests": redacted_requests,
        "redacted_headers": redacted_headers_seq,
        "public_positions": public_positions,
    }
    sensitive_tokens = []
    if secret is not None:
        sensitive_tokens.extend([secret, rfc3986_encode(secret)])
    for cval in seen_cursors:
        if cval:
            sensitive_tokens.extend([cval, rfc3986_encode(cval)])
    cred_tokens = [secret, rfc3986_encode(secret)] if secret is not None else []
    secret_leaked = (
        _contains_sensitive_token(public_surfaces, sensitive_tokens)
        or (secret is not None and _echoes_secret_json(public_surfaces, secret))
        or (
            bool(cred_tokens)
            and (
                _contains_sensitive_token(private_journal, cred_tokens)
                or _echoes_secret_json(private_journal, secret)
            )
        )
    )

    return {
        "completion_state": completion_state,
        "stop_reason": stop_reason,
        "pages_fetched": pages_fetched,
        "requests_sent": requests_sent,
        "redacted_requests": redacted_requests,
        "redacted_headers": redacted_headers_seq,
        "private_journal_last": private_journal[-1] if private_journal else None,
        "public_positions_count": len(public_positions),
        "page_digests": page_digests,
        "secret_leaked": secret_leaked,
    }


def run_query_auth_paging_vectors():
    suite = strict_load((EXAMPLES / "query-auth-paging-vectors.json").read_bytes())
    count = 0
    for vec in suite["vectors"]:
        count += 1
        op = vec["operation"]
        inp = vec["input"]
        exp = vec["expected"]
        if op == "canonicalize_query":
            try:
                got = {"ok": True, "canonical_query": canonicalize_query(inp)}
            except Refusal as err:
                got = {"ok": False, "reason": str(err)}
        elif op == "target_request_identity":
            req_a = prepare_request(
                inp["endpoint_uri"],
                inp["canonical_query"],
                inp["placement"],
                inp["credential_a"],
            )
            req_b = prepare_request(
                inp["endpoint_uri"],
                inp["canonical_query"],
                inp["placement"],
                inp["credential_b"],
            )
            req_diff = prepare_request(
                inp["endpoint_uri"],
                inp["different_canonical_query"],
                inp["placement"],
                inp["credential_a"],
            )
            got = {
                "same_identity_across_credentials": (
                    req_a["target_request_identity"] == req_b["target_request_identity"]
                ),
                "different_identity_across_query": (
                    req_a["target_request_identity"]
                    != req_diff["target_request_identity"]
                ),
                "target_request_identity": req_a["target_request_identity"],
                "secret_leaked_in_redacted_url": (
                    inp["credential_a"] in req_a["redacted_url"]
                    or inp["credential_b"] in req_b["redacted_url"]
                ),
                "redacted_url": req_a["redacted_url"],
            }
        elif op == "redact_cursor":
            pub, priv = redact_public_evidence(
                raw_cursor=inp.get("raw_cursor"),
                next_url=inp.get("next_url"),
                cred_query_param=inp.get("cred_query_param"),
            )
            rendered_pub = json.dumps(pub)
            got = {
                "raw_cursor_present_in_public": (
                    inp["raw_cursor"] in rendered_pub if "raw_cursor" in inp else False
                ),
                "public_keys": sorted(pub.keys()),
                "private_journal_has_resume_token": bool(priv),
                "cred_stripped_from_private_next_url": (
                    inp["cred_query_param"] not in priv.get("next_url", "")
                    if "cred_query_param" in inp
                    else True
                ),
            }
        elif op == "check_next_page_url":
            try:
                resolved = check_next_page_url(
                    inp["endpoint_uri"],
                    inp.get("allowed_path_prefix"),
                    inp["next_url"],
                    request_url=inp.get("request_url"),
                )
                got = {"ok": True, "resolved_url": resolved}
            except Refusal as err:
                got = {"ok": False, "reason": str(err)}
        elif op == "parse_link_next":
            try:
                got = {
                    "ok": True,
                    "next_url": parse_rfc8288_link_next(inp["link_headers"]),
                }
            except Refusal as err:
                got = {"ok": False, "reason": str(err)}
        elif op == "evaluate_paging_completion":
            state, reason = evaluate_paging_completion(
                inp["pages_fetched"],
                inp.get("max_pages"),
                inp["has_more"],
                inp["budget_exhausted"],
                inp["aborted"],
            )
            got = {"completion_state": state, "reason": reason}
        elif op == "walk_pages":
            try:
                got = walk_pages(inp)
                if "page_digests" not in exp:
                    got.pop("page_digests", None)
            except Refusal as err:
                got = {"ok": False, "reason": str(err)}
        else:
            raise Refusal("unknown_vector_op:" + op)
        require(got == exp, "vector_mismatch:" + vec["id"])
    return count


def schema_rejects():
    examples = {
        "source-policy": sorted(EXAMPLES.glob("source-policy*.json")),
        "acquisition-plan": sorted(EXAMPLES.glob("acquisition-plan*.json")),
        "registration-result": sorted(EXAMPLES.glob("registration-*.json")),
        "parameter-profile": [EXAMPLES / "parameter-profile.json"],
    }
    names = []
    for path in sorted((REJECTS / "schema").glob("reject-*.json")):
        kind, _, name = path.stem[len("reject-") :].partition("--")
        require(kind in SCHEMA_KINDS and name, "schema_reject_name:" + path.name)
        value = strict_load(path.read_bytes())
        require(not shape_file(kind, path), "schema_reject_accepted:" + path.name)
        require(
            any(
                len(diff_paths(strict_load(e.read_bytes()), value)) == 1
                for e in examples[kind]
            ),
            "schema_reject_not_single_change:" + path.name,
        )
        names.append(path.stem[len("reject-") :])
    return names


def profile_label(directory, reason, documented):
    """Validate checker-profile.json; required exactly for profile reasons."""
    label = directory / "checker-profile.json"
    require(
        label.exists() == (reason in PROFILE_REASONS),
        "checker_profile_label:" + directory.name,
    )
    if not label.exists():
        return
    value = strict_load(label.read_bytes())
    require(
        set(value) == {"checker_profile", "reason_outside_profile"}
        and value["checker_profile"]
        == {PROFILE_REASONS[reason]: PROFILE[PROFILE_REASONS[reason]]}
        and (
            value["reason_outside_profile"] is None
            or value["reason_outside_profile"] in documented
        ),
        "checker_profile_label:" + directory.name,
    )
    if reason == "unsupported_meter_basis":
        # Verifiable here: a consumer qualifying both bases gives the label's outcome.
        paths = case_paths(directory)
        raw = {k: p.read_bytes() for k, p in paths.items()}
        objects = {k: strict_load(b) for k, b in raw.items()}
        try:
            semantic(
                objects["source-policy"],
                objects["acquisition-plan"],
                objects.get("registration-result"),
                raw["source-policy"],
                raw["acquisition-plan"],
                byte_basis=("response_body", "transfer"),
            )
            got = None
        except Refusal as error:
            got = str(error)
        require(
            got == value["reason_outside_profile"],
            "checker_profile_outcome:" + directory.name,
        )


def semantic_rejects(documented):
    names, reasons = [], set()
    for directory in sorted((REJECTS / "semantic").glob("reject-*")):
        reason, _, name = directory.name[len("reject-") :].partition("--")
        require(reason and name, "semantic_reject_name:" + directory.name)
        present = [
            k
            for k in SCHEMA_KINDS + ("runtime-probe",)
            if (directory / (k + ".json")).exists()
        ]
        extra = ["checker-profile.json"] if reason in PROFILE_REASONS else []
        require(
            present
            and sorted(p.name for p in directory.iterdir())
            == sorted([k + ".json" for k in present] + extra),
            "semantic_reject_contents:" + directory.name,
        )
        profile_label(directory, reason, documented)
        got = check_case(case_paths(directory))
        require(got == reason, "wrong_refusal:" + directory.name + ":" + str(got))
        names.append(directory.name[len("reject-") :])
        reasons.add(reason)
    return names, reasons


def load_plans():
    plans = {}
    for path in PLANS:
        raw = path.read_bytes()
        plans[digest(raw)] = (strict_load(raw), raw)
    return plans


def check_ledger(path):
    policy_bytes = BASELINE["source-policy"].read_bytes()
    try:
        results = strict_load(path.read_bytes())
        require(isinstance(results, list) and results, "ledger_shape")
        for r in results:
            if not shape("registration-result", r):
                return "shape:registration-result"
        ledger(strict_load(policy_bytes), policy_bytes, load_plans(), results)
    except Refusal as error:
        return str(error)
    return None


def ledger_rejects():
    names, reasons = [], set()
    for directory in sorted((REJECTS / "ledger").glob("reject-*")):
        reason, _, name = directory.name[len("reject-") :].partition("--")
        require(reason and name, "ledger_reject_name:" + directory.name)
        require(
            [p.name for p in directory.iterdir()] == ["ledger.json"],
            "ledger_reject_contents:" + directory.name,
        )
        got = check_ledger(directory / "ledger.json")
        require(got == reason, "wrong_refusal:" + directory.name + ":" + str(got))
        names.append(directory.name[len("reject-") :])
        reasons.add(reason)
    return names, reasons


def multiple_fault_rejects(documented):
    """Inputs breaking several rules: any listed applicable reason is accepted."""
    names = []
    for directory in sorted((REJECTS / "multiple").glob("reject-*")):
        expect = directory / "applicable-reasons.json"
        allowed = strict_load(expect.read_bytes())
        require(
            len(allowed) >= 2 and set(allowed) <= documented,
            "multiple_reject_reasons:" + directory.name,
        )
        present = [k for k in KINDS if (directory / (k + ".json")).exists()]
        require(
            present
            and sorted(p.name for p in directory.iterdir())
            == sorted([k + ".json" for k in present] + [expect.name]),
            "multiple_reject_contents:" + directory.name,
        )
        got = check_case(case_paths(directory))
        require(got in allowed, "wrong_refusal:" + directory.name + ":" + str(got))
        names.append(directory.name[len("reject-") :])
    return names


def main():
    defaults = positive_controls()
    require(
        shape_file("parameter-profile", EXAMPLES / "parameter-profile.json"),
        "baseline:parameter-profile",
    )
    require(
        shape_file("source-policy", EXAMPLES / "source-policy-keyed-paged.json"),
        "baseline:source-policy-keyed-paged",
    )
    kp_policy_bytes = (EXAMPLES / "source-policy-keyed-paged.json").read_bytes()
    kp_policy = strict_load(kp_policy_bytes)
    kp_plan = copy.deepcopy(strict_load(BASELINE["acquisition-plan"].read_bytes()))
    kp_plan["policy"] = {
        "id": kp_policy["policy_id"],
        "digest": digest(kp_policy_bytes),
    }
    pp_bytes = (EXAMPLES / "parameter-profile.json").read_bytes()
    semantic(
        kp_policy,
        kp_plan,
        None,
        kp_policy_bytes,
        encoded(kp_plan),
        parameter_profile=strict_load(pp_bytes),
        parameter_profile_bytes=pp_bytes,
    )
    qap_vectors = run_query_auth_paging_vectors()
    require(
        check_ledger(EXAMPLES / "allocation-ledger.json") is None, "baseline:ledger"
    )
    schema = schema_rejects()
    documented = standard_reasons()
    semantic_names, reasons = semantic_rejects(documented)
    ledger_names, ledger_reasons = ledger_rejects()
    reasons |= ledger_reasons
    require(
        reasons == documented,
        "reason_table_drift:undocumented="
        + ",".join(sorted(reasons - documented))
        + ":unexercised="
        + ",".join(sorted(documented - reasons)),
    )
    multiple = multiple_fault_rejects(documented)
    listed = readme_rows(REJECTS / "README.md")
    vectors = set(schema) | set(semantic_names) | set(multiple) | set(ledger_names)
    require(
        listed == vectors,
        "rejects_readme_drift:" + ",".join(sorted(listed ^ vectors)),
    )
    print(
        json.dumps(
            {
                "positive_objects": 11,
                "query_auth_paging_vectors": qap_vectors,
                "schema_rejects": len(schema),
                "semantic_rejects": len(semantic_names),
                "multiple_fault_rejects": len(multiple),
                "ledger_rejects": len(ledger_names),
                "refusal_reasons": len(reasons),
                "defaults": defaults,
                "coverage_scope_flow": "checked",
                "runtime_qualification": "none",
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Refusal as error:
        print("[!!] data-acquisition controls: " + str(error), file=sys.stderr)
        sys.exit(1)

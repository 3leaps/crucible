#!/usr/bin/env python3
"""Independent schema-entry, manifest, strict-JSON/subset, and non-circular
profile-bound qualification controls for contract: inference-invocation/v0."""

import copy
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE = Path("schemas/inference-invocation/v0")
REGISTERED_WITNESS_TRANSPORTS = {"http-1.1", "synthetic-local/v0"}
SYNTHETIC_LOCAL_TRANSPORT_PREIMAGE = b"synthetic-local/v0:design-witness:1"
FORBIDDEN_FACT_POINTER_SEGMENTS = {
    "message",
    "messages",
    "msg",
    "detail",
    "details",
    "description",
    "url",
    "uri",
    "href",
    "location",
    "cookie",
    "authorization",
    "bearer",
    "credential",
    "password",
    "secret",
    "api_key",
    "apikey",
}
FORBIDDEN_HEADER_RE = re.compile(
    r"(^|-)(location|uri|refresh|cookie|set-cookie2?|auth[a-z]*|authenticate|bearer|"
    r"key|apikey|token|secret|cred[a-z]*|session|pass(wd|word)?|sig(nature)?)(-|$)"
)
JSON_WS = " \t\n\r"
JSON_WS_RE = re.compile(r"[ \t\n\r]*")
JSON_NUMBER_TOKEN_RE = re.compile(
    r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?([0-9]+))?"
)


class StrictJSONError(ValueError):
    """Raised when a JSON document violates the strict JSON profile."""


def _check_strict_number_tokens(raw_text: str) -> None:
    # Scan outside string literals for JSON number tokens and check token length
    # (<= 1024) and significant exponent digits (<= 4, ignoring leading zeros).
    idx = 0
    n = len(raw_text)
    while idx < n:
        ch = raw_text[idx]
        if ch == '"':
            idx += 1
            while idx < n:
                c = raw_text[idx]
                if c == "\\":
                    idx += 2
                    continue
                if c == '"':
                    idx += 1
                    break
                idx += 1
            continue
        if ch == "-" or ("0" <= ch <= "9"):
            m = JSON_NUMBER_TOKEN_RE.match(raw_text, idx)
            if m:
                token = m.group(0)
                if len(token) > 1024:
                    raise StrictJSONError("number token exceeds 1024 characters")
                exp_digits = m.group(1)
                if exp_digits is not None:
                    sig_exp = exp_digits.lstrip("0")
                    if len(sig_exp) > 4:
                        raise StrictJSONError(
                            "number exponent exceeds 4 significant digits"
                        )
                idx = m.end()
                continue
        idx += 1


def _check_surrogates_and_depth(value, container_depth: int = 0) -> None:
    if isinstance(value, str):
        for ch in value:
            if 0xD800 <= ord(ch) <= 0xDFFF:
                raise StrictJSONError("unpaired UTF-16 surrogate in JSON string")
    elif isinstance(value, list):
        next_depth = container_depth + 1
        if next_depth > 128:
            raise StrictJSONError("JSON nesting depth exceeds 128")
        for item in value:
            _check_surrogates_and_depth(item, next_depth)
    elif isinstance(value, dict):
        next_depth = container_depth + 1
        if next_depth > 128:
            raise StrictJSONError("JSON nesting depth exceeds 128")
        for k, v in value.items():
            _check_surrogates_and_depth(k, next_depth)
            _check_surrogates_and_depth(v, next_depth)


def _make_strict_decoder() -> json.JSONDecoder:
    def no_duplicate_pairs(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise StrictJSONError(f"duplicate JSON object member: {key!r}")
            obj[key] = value
        return obj

    def reject_non_finite(token: str):
        raise StrictJSONError(f"non-finite JSON constant rejected: {token!r}")

    def parse_decimal(token: str) -> Decimal:
        try:
            return Decimal(token)
        except InvalidOperation as exc:
            raise StrictJSONError(f"invalid decimal token: {token!r}") from exc

    return json.JSONDecoder(
        object_pairs_hook=no_duplicate_pairs,
        parse_float=parse_decimal,
        parse_int=parse_decimal,
        parse_constant=reject_non_finite,
    )


def parse_strict_json(raw_text: str, use_decimal: bool = False):
    try:
        raw_text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise StrictJSONError("invalid UTF-8 / unpaired surrogate in input") from exc

    start = JSON_WS_RE.match(raw_text, 0).end()
    if start >= len(raw_text):
        raise StrictJSONError("empty JSON document")

    _check_strict_number_tokens(raw_text)
    decoder = _make_strict_decoder()
    try:
        val, end = decoder.raw_decode(raw_text, start)
    except json.JSONDecodeError as exc:
        raise StrictJSONError(str(exc)) from exc

    trailing = JSON_WS_RE.match(raw_text, end).end()
    if trailing != len(raw_text):
        raise StrictJSONError("trailing non-RFC-8259-whitespace bytes after JSON value")

    _check_surrogates_and_depth(val, 0)
    if use_decimal:
        return val
    return _decimal_to_native(val)


def _decimal_to_native(val):
    if isinstance(val, Decimal):
        if val == val.to_integral_value():
            return int(val)
        return float(val)
    if isinstance(val, list):
        return [_decimal_to_native(x) for x in val]
    if isinstance(val, dict):
        return {k: _decimal_to_native(v) for k, v in val.items()}
    return val


def _preserve_exact_numbers(val):
    """Preserve exact mathematical values: integral numbers without fractional
    mismatch normalize to Python int, while non-integral numbers remain exact Decimal."""
    if isinstance(val, Decimal):
        if val == val.to_integral_value():
            return int(val)
        return val
    if isinstance(val, list):
        return [_preserve_exact_numbers(x) for x in val]
    if isinstance(val, dict):
        return {k: _preserve_exact_numbers(v) for k, v in val.items()}
    return val


def classify_output_text_values(raw_text: str) -> tuple[str, object]:
    """Classify output text under semantic-validation.md section 6 (DEC-17)."""
    pos = JSON_WS_RE.match(raw_text, 0).end()
    if pos == len(raw_text):
        return ("empty", None)

    try:
        raw_text.encode("utf-8")
        _check_strict_number_tokens(raw_text)
    except (UnicodeEncodeError, StrictJSONError):
        return ("not_json", None)

    decoder = _make_strict_decoder()
    values = []
    while pos < len(raw_text):
        try:
            val, end = decoder.raw_decode(raw_text, pos)
            _check_surrogates_and_depth(val, 0)
        except (json.JSONDecodeError, StrictJSONError):
            return ("not_json", None)
        values.append(val)
        ws_end = JSON_WS_RE.match(raw_text, end).end()
        if ws_end < len(raw_text) and ws_end == end:
            # Adjacent tokens without RFC 8259 JSON whitespace between them
            # (or non-RFC-8259 whitespace such as U+00A0) are not separated
            # only by JSON whitespace.
            return ("not_json", None)
        pos = ws_end

    if len(values) > 1:
        return ("multiple_values", None)
    return ("single_value", values[0])


def _to_exact_decimal(v) -> Decimal | None:
    if type(v) is bool:
        return None
    if isinstance(v, Decimal):
        return v
    if type(v) is int:
        return Decimal(v)
    if type(v) is float:
        return Decimal(str(v))
    return None


def _subset_values_equal(a, b) -> bool:
    da = _to_exact_decimal(a)
    db = _to_exact_decimal(b)
    if da is not None and db is not None:
        return da == db
    if type(a) is not type(b):
        return False
    return a == b


def _matches_subset_type(val, expected_type: str) -> bool:
    if expected_type == "null":
        return val is None
    if expected_type == "boolean":
        return type(val) is bool
    if expected_type == "string":
        return type(val) is str
    if expected_type == "number":
        return _to_exact_decimal(val) is not None
    if expected_type == "integer":
        dec = _to_exact_decimal(val)
        return dec is not None and dec == dec.to_integral_value()
    if expected_type == "object":
        return isinstance(val, dict)
    if expected_type == "array":
        return isinstance(val, list)
    raise ValueError(f"unsupported output-schema subset type: {expected_type!r}")


def validate_output_against_subset(instance, schema: dict) -> bool:
    """Validate a strict-JSON Decimal-preserving value against output-schema-subset.md."""
    expected_type = schema["type"]
    if not _matches_subset_type(instance, expected_type):
        return False

    if "enum" in schema:
        if not any(
            _subset_values_equal(instance, candidate) for candidate in schema["enum"]
        ):
            return False

    if "const" in schema:
        if not _subset_values_equal(instance, schema["const"]):
            return False

    if expected_type == "object":
        required_names = schema.get("required", [])
        properties = schema.get("properties", {})
        for req_name in required_names:
            if req_name not in instance:
                return False
        for key in sorted(instance.keys()):
            if key not in properties:
                return False
            if not validate_output_against_subset(instance[key], properties[key]):
                return False
    elif expected_type == "array":
        item_schema = schema["items"]
        for elem in instance:
            if not validate_output_against_subset(elem, item_schema):
                return False

    return True


def sha256_prefixed(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_pointer(doc, pointer: str):
    if not pointer.startswith("/"):
        raise KeyError(f"invalid RFC 6901 pointer: {pointer!r}")
    cur = doc
    for raw_token in pointer.split("/")[1:]:
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, dict) and token in cur:
            cur = cur[token]
        else:
            return None
    return cur


def require_explicit_bool(mapping: dict, key: str) -> bool:
    val = mapping.get(key)
    if type(val) is not bool:
        raise ValueError(f"missing or non-boolean independent observation {key!r}")
    return val


def require_explicit_int(mapping: dict, key: str) -> int:
    val = mapping.get(key)
    if type(val) is not int:
        raise ValueError(f"missing or non-integer independent observation {key!r}")
    return val


def goneat_validate(goneat_bin: str, schema_file: Path, data_file: Path) -> bool:
    proc = subprocess.run(
        [
            goneat_bin,
            "schema",
            "validate-data",
            "--format",
            "json",
            "--schema-file",
            str(schema_file),
            "--ref-dir",
            str(BASE),
            "--schema-resolution",
            "id-strict",
            "--data",
            str(data_file),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode == 0:
        return True
    combined = (proc.stdout + "\n" + proc.stderr).lstrip()
    try:
        report, _ = json.JSONDecoder().raw_decode(combined)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"goneat failed without JSON validation report on {data_file}: "
            f"{proc.stdout}\n{proc.stderr}"
        ) from exc
    if report.get("valid") is not False or not report.get("errors"):
        raise RuntimeError(f"unexpected goneat report for {data_file}: {report}")
    return False


def validate_dialect_semantics(
    manifest: dict,
    expected_core_digest: str,
    expected_invocation_digest: str,
    expected_outcome_digest: str,
    expected_dialect_schema_digest: str,
    expected_transport_digests: dict[str, str],
) -> None:
    pins = manifest["contract_pins"]
    if pins["core_semantics_digest"] != expected_core_digest:
        raise ValueError("core_semantics_digest mismatch")
    if pins["invocation_schema_digest"] != expected_invocation_digest:
        raise ValueError("invocation_schema_digest mismatch")
    if pins["outcome_schema_digest"] != expected_outcome_digest:
        raise ValueError("outcome_schema_digest mismatch")
    if pins["dialect_profile_schema_digest"] != expected_dialect_schema_digest:
        raise ValueError("dialect_profile_schema_digest mismatch")

    transport = manifest["transport"]
    if transport not in expected_transport_digests:
        raise ValueError(f"unregistered witness transport in manifest: {transport!r}")
    if pins["transport_profile_digest"] != expected_transport_digests[transport]:
        raise ValueError(f"{transport} transport_profile_digest mismatch")

    finish_values = manifest["finish_mappings"]["values"]
    if "normal" not in finish_values.values():
        raise ValueError("finish_mappings.values must cover at least one normal finish")

    item_types = manifest["content_mappings"]["item_types"]
    if "output_text" not in item_types.values():
        raise ValueError(
            "content_mappings.item_types must cover at least one output_text item"
        )

    fact_sources = manifest["provider_fact_sources"]
    native_finish = fact_sources.get("native_finish_reason")
    if (
        native_finish is not None
        and native_finish["pointer"] != manifest["finish_mappings"]["source_field"]
    ):
        raise ValueError(
            "provider_fact_sources.native_finish_reason must match "
            "finish_mappings.source_field"
        )

    seen_locations = set()
    for fact_name, descriptor in fact_sources.items():
        header = descriptor.get("header")
        pointer = descriptor.get("pointer")
        if header is not None and FORBIDDEN_HEADER_RE.search(header.lower()):
            raise ValueError(
                f"provider fact {fact_name} binds forbidden credential/URL header: {header!r}"
            )
        if pointer is not None:
            for raw_seg in pointer.split("/")[1:]:
                seg = raw_seg.replace("~1", "/").replace("~0", "~").lower()
                if seg in FORBIDDEN_FACT_POINTER_SEGMENTS:
                    raise ValueError(
                        f"provider fact {fact_name} pointer {pointer!r} contains "
                        f"forbidden message/URL/secret segment {seg!r}"
                    )
        loc = (descriptor["source"], header or pointer)
        if loc in seen_locations:
            raise ValueError(
                f"duplicate provider fact source location on {fact_name}: {loc}"
            )
        seen_locations.add(loc)


def evaluate_envelope_under_profile(
    envelope_raw: str,
    output_schema: dict,
    dialect: dict,
    projector=None,
) -> tuple[str, str, dict | None]:
    try:
        envelope = parse_strict_json(envelope_raw)
    except StrictJSONError:
        return ("unexpected_response", "malformed_envelope", None)
    if not isinstance(envelope, dict):
        return ("unexpected_response", "malformed_envelope", None)

    proj_cfg = dialect.get("envelope_projection", {"kind": "identity"})
    if proj_cfg["kind"] == "dialect_defined":
        if projector is None:
            raise ValueError(
                f"dialect_defined projection {proj_cfg['projection_id']!r} requires a projector"
            )
        envelope = projector(envelope)
        if not isinstance(envelope, dict):
            return ("unexpected_response", "malformed_envelope", None)

    finish_cfg = dialect["finish_mappings"]
    content_cfg = dialect["content_mappings"]

    native_finish = resolve_pointer(envelope, finish_cfg["source_field"])
    items = resolve_pointer(envelope, content_cfg["container_field"])
    if not isinstance(native_finish, str) or not isinstance(items, list):
        return ("unexpected_response", "malformed_envelope", None)

    refusal_seen = False
    refusal_field = finish_cfg.get("refusal_field")
    if refusal_field is not None:
        refusal_val = resolve_pointer(envelope, refusal_field)
        if isinstance(refusal_val, str) and refusal_val:
            refusal_seen = True

    output_texts = []
    tool_call_seen = False
    unexpected_item_seen = False

    for item in items:
        if not isinstance(item, dict):
            return ("unexpected_response", "malformed_envelope", None)
        item_kind = resolve_pointer(item, content_cfg["discriminator_field"])
        if not isinstance(item_kind, str):
            return ("unexpected_response", "malformed_envelope", None)
        item_class = content_cfg["item_types"].get(
            item_kind, content_cfg["unmapped_item_class"]
        )
        if item_class == "output_text":
            txt = resolve_pointer(item, content_cfg["output_text_field"])
            if not isinstance(txt, str):
                return ("unexpected_response", "malformed_envelope", None)
            output_texts.append(txt)
        elif item_class == "refusal":
            refusal_seen = True
        elif item_class == "tool_call":
            tool_call_seen = True
        elif item_class == "ignored":
            continue
        else:
            unexpected_item_seen = True

    finish_class = finish_cfg["values"].get(
        native_finish, finish_cfg["unmapped_finish_class"]
    )
    if refusal_seen and finish_cfg["content_refusal_overrides_finish"]:
        finish_class = "refusal"

    # DEC-13
    if finish_class == "refusal":
        return ("refused", "refusal", None)
    if finish_class == "content_filter":
        return ("refused", "content_filter", None)

    # DEC-14
    if finish_class == "length_limit":
        return ("incomplete", "max_output_tokens", None)
    if finish_class == "context_limit":
        return ("incomplete", "context_window", None)

    # DEC-15 (tool_call overrides normal, pause, and unknown after DEC-13/14)
    if tool_call_seen or finish_class == "tool_request":
        return ("unexpected_response", "tool_request", None)
    if finish_class == "pause":
        return ("unexpected_response", "pause", None)
    if finish_class == "unknown":
        return ("unexpected_response", "unknown_finish_reason", None)

    # DEC-16
    if unexpected_item_seen or len(output_texts) > content_cfg["max_output_text_items"]:
        return ("unexpected_response", "unexpected_content", None)

    # DEC-17 / DEC-18
    if not output_texts:
        return ("invalid_output", "empty", None)

    text_class, decimal_value = classify_output_text_values(output_texts[0])
    if text_class == "empty":
        return ("invalid_output", "empty", None)
    if text_class == "multiple_values":
        return ("invalid_output", "multiple_values", None)
    if text_class == "not_json":
        return ("invalid_output", "not_json", None)

    if not validate_output_against_subset(decimal_value, output_schema):
        return ("invalid_output", "schema_violation", None)

    return ("completed", "completed", _preserve_exact_numbers(decimal_value))


def qualify_outcome_against_profile(
    outcome: dict,
    selected_profile: dict,
    host_observation: dict,
    goneat_bin: str,
    tmpdir: Path,
) -> None:
    if not isinstance(host_observation, dict):
        raise ValueError("host_observation must be a dict of independent observations")

    # 1. Reject unknown transport profiles (never fall through to a generic else).
    transport = selected_profile["transport"]
    if transport not in REGISTERED_WITNESS_TRANSPORTS:
        raise ValueError(f"unrecognized transport profile: {transport!r}")

    # 2. Structural outcome validation against outcome.schema.json.
    probe = tmpdir / "probe.outcome.json"
    probe.write_text(json.dumps(outcome), encoding="utf-8")
    if not goneat_validate(goneat_bin, BASE / "outcome.schema.json", probe):
        raise ValueError("outcome failed structural outcome.schema.json validation")

    # 3. Profile binding check against pre-selected dialect profile.
    expected_binding = {
        "transport": selected_profile["transport"],
        "dialect_id": selected_profile["dialect_id"],
        "revision": selected_profile["revision"],
    }
    pre_selection_statuses = {"invalid_request", "unsupported", "cancelled"}
    recorded_profile = outcome.get("profile")
    if recorded_profile is None:
        if outcome["attempts"] != 0 or outcome["status"] not in pre_selection_statuses:
            raise ValueError("missing outcome.profile on post-selection outcome")
    elif recorded_profile != expected_binding:
        raise ValueError(
            f"outcome.profile {recorded_profile} mismatches pre-selected {expected_binding}"
        )

    # 4. Require affirmative independent host observations (never default to True
    # and never derive handoff, response receipt, or HTTP status from outcome).
    handoff_occurred = require_explicit_bool(host_observation, "handoff_occurred")
    if not handoff_occurred:
        if outcome["attempts"] != 0 or outcome["dispatch"] != "not_sent":
            raise ValueError(
                "pre-handoff observation requires attempts=0 and dispatch=not_sent"
            )
    else:
        if outcome["attempts"] != 1 or outcome["dispatch"] == "not_sent":
            raise ValueError(
                "post-handoff observation requires attempts=1 and forbids dispatch=not_sent"
            )

    if transport == "http-1.1":
        final_head_received = require_explicit_bool(
            host_observation, "final_head_received"
        )
        if not handoff_occurred and final_head_received:
            raise ValueError(
                "final_head_received cannot be True when handoff_occurred is False"
            )
        if final_head_received:
            observed_http_status = require_explicit_int(host_observation, "http_status")
            if outcome["dispatch"] != "response_received":
                raise ValueError(
                    "observed HTTP final head requires dispatch=response_received"
                )
            reported_http_status = outcome["provider"]["http_status"]
            if reported_http_status != observed_http_status:
                raise ValueError(
                    f"reported provider.http_status {reported_http_status} mismatches "
                    f"observed final head status {observed_http_status}"
                )
            overload_set = {503} | set(
                selected_profile.get("http_overload_statuses", [])
            )
            if outcome["status"] == "provider_failure":
                if (
                    outcome["reason"] == "overloaded"
                    and observed_http_status not in overload_set
                ):
                    raise ValueError(
                        f"HTTP {observed_http_status} is not in profile overload set "
                        f"{sorted(overload_set)}"
                    )
                if (
                    outcome["reason"] == "server_error"
                    and observed_http_status in overload_set
                ):
                    raise ValueError(
                        f"HTTP {observed_http_status} is mapped to overloaded by profile, "
                        "not server_error"
                    )
        else:
            if "http_status" in host_observation:
                raise ValueError(
                    "http_status observation forbidden when final_head_received is False"
                )
            if outcome["dispatch"] == "response_received":
                raise ValueError(
                    "HTTP response_received requires affirmative final_head_received=True"
                )
    elif transport == "synthetic-local/v0":
        for guarantee in (
            "single_attempt_enforced",
            "tool_free_enforced",
            "state_isolated",
        ):
            if require_explicit_bool(host_observation, guarantee) is not True:
                raise ValueError(f"wrapper failed isolation guarantee: {guarantee}")

        if "provider" in outcome and "exit_code" in outcome["provider"]:
            raise ValueError("exit_code forbidden in outcome.provider")

        response_verified = require_explicit_bool(host_observation, "response_verified")
        if not handoff_occurred and response_verified:
            raise ValueError(
                "response_verified cannot be True when handoff_occurred is False"
            )
        if response_verified:
            if outcome["dispatch"] != "response_received":
                raise ValueError(
                    "verified non-HTTP response requires dispatch=response_received"
                )
        else:
            if outcome["dispatch"] == "response_received":
                raise ValueError(
                    "non-HTTP response_received requires affirmative response_verified=True "
                    "(exit code or partial stdout alone is insufficient)"
                )
            if handoff_occurred and outcome["status"] not in {
                "completion_unknown",
                "cancelled",
            }:
                raise ValueError(
                    "unanswered post-handoff non-HTTP run must be completion_unknown or cancelled"
                )


def assert_raises(exc_type, fn, label: str) -> None:
    try:
        fn()
    except exc_type:
        return
    raise AssertionError(f"negative control unexpectedly passed: {label}")


def http_obs(handoff: bool, final_head: bool, status: int | None = None) -> dict:
    obs: dict = {
        "handoff_occurred": handoff,
        "final_head_received": final_head,
    }
    if status is not None:
        obs["http_status"] = status
    return obs


def local_obs(
    handoff: bool,
    response_verified: bool,
    exit_code: int | None = None,
    single_attempt: bool = True,
    tool_free: bool = True,
    isolated: bool = True,
) -> dict:
    obs: dict = {
        "single_attempt_enforced": single_attempt,
        "tool_free_enforced": tool_free,
        "state_isolated": isolated,
        "handoff_occurred": handoff,
        "response_verified": response_verified,
    }
    if exit_code is not None:
        obs["exit_code"] = exit_code
    return obs


def project_scalar_answer_v1(raw: dict) -> dict | None:
    finish_val = raw.get("finish")
    if not isinstance(finish_val, str):
        return None
    finish_map = {
        "ok": "completed",
        "declined": "declined",
        "token_cap": "token_cap",
        "window_exceeded": "window_exceeded",
        "call_tool": "call_tool",
        "paused": "paused",
    }
    projected_finish = finish_map.get(finish_val, finish_val)
    items = []

    refusal = raw.get("refusal")
    if refusal is not None:
        if not isinstance(refusal, str):
            return None
        if refusal:
            items.append({"kind": "safety_refusal"})

    tool_calls = raw.get("tool_calls")
    if tool_calls is not None:
        if not isinstance(tool_calls, list):
            return None
        for tc in tool_calls:
            if not isinstance(tc, dict):
                return None
            items.append({"kind": "function_call"})

    answer = raw.get("answer")
    if answer is not None:
        if not isinstance(answer, str):
            return None
        items.append({"kind": "output_text", "body": answer})

    extra_answers = raw.get("extra_answers")
    if extra_answers is not None:
        if not isinstance(extra_answers, list):
            return None
        for ans in extra_answers:
            if not isinstance(ans, str):
                return None
            items.append({"kind": "output_text", "body": ans})

    extra_items = raw.get("extra_items")
    if extra_items is not None:
        if not isinstance(extra_items, list):
            return None
        for elem in extra_items:
            if not isinstance(elem, str):
                return None
            items.append({"kind": elem})

    return {"finish_status": projected_finish, "items": items}


def verify_projection_candidate(
    projector_fn, vectors: list[dict], dialect: dict, sample_schema: dict
) -> None:
    for vec in vectors:
        got = projector_fn(vec["raw"])
        if got != vec["projected"]:
            raise ValueError(
                f"projection mismatch on {vec['raw']}: got {got}, expected {vec['projected']}"
            )

    if evaluate_envelope_under_profile(
        json.dumps({"finish": "ok", "refusal": "Policy decline", "answer": "{}"}),
        sample_schema,
        dialect,
        projector=projector_fn,
    )[0:2] != ("refused", "refusal"):
        raise ValueError("projection erased refusal signal")

    if evaluate_envelope_under_profile(
        json.dumps(
            {
                "finish": "ok",
                "tool_calls": [{"name": "lookup"}],
                "answer": '{"terminal":"East Pier","time":"09:00"}',
            }
        ),
        sample_schema,
        dialect,
        projector=projector_fn,
    )[0:2] != ("unexpected_response", "tool_request"):
        raise ValueError("projection erased tool_call signal")

    if evaluate_envelope_under_profile(
        json.dumps(
            {
                "finish": "ok",
                "answer": '{"terminal":"East Pier","time":"09:00"}',
                "extra_answers": ['{"terminal":"West Pier","time":"10:00"}'],
            }
        ),
        sample_schema,
        dialect,
        projector=projector_fn,
    )[0:2] != ("unexpected_response", "unexpected_content"):
        raise ValueError("projection collapsed extra output items")

    if evaluate_envelope_under_profile(
        json.dumps(
            {
                "finish": "ok",
                "answer": '{"terminal":"East Pier","time":"09:00"}',
                "extra_items": ["unrecognized_widget"],
            }
        ),
        sample_schema,
        dialect,
        projector=projector_fn,
    )[0:2] != ("unexpected_response", "unexpected_content"):
        raise ValueError("projection erased unmapped item")


def verify_scalar_projection_witness(http_alt: dict, sample_schema: dict) -> None:
    proj = http_alt["envelope_projection"]
    if (
        proj["kind"] != "dialect_defined"
        or proj["projection_id"] != "synthetic.scalar-answer/v1"
    ):
        raise AssertionError(f"unexpected projection metadata: {proj}")

    spec_bytes = (
        b"synthetic.scalar-answer/v1:spec:"
        b"raw{finish,answer?,extra_answers?,refusal?,tool_calls?,extra_items?}->"
        b"logical{finish_status,items}"
    )
    vectors = [
        {
            "raw": {
                "finish": "ok",
                "answer": '{"terminal":"East Pier","time":"09:00"}',
            },
            "projected": {
                "finish_status": "completed",
                "items": [
                    {
                        "kind": "output_text",
                        "body": '{"terminal":"East Pier","time":"09:00"}',
                    }
                ],
            },
        },
        {
            "raw": {"finish": "ok", "refusal": "Policy decline", "answer": "{}"},
            "projected": {
                "finish_status": "completed",
                "items": [
                    {"kind": "safety_refusal"},
                    {"kind": "output_text", "body": "{}"},
                ],
            },
        },
        {
            "raw": {
                "finish": "ok",
                "tool_calls": [{"name": "lookup"}],
                "answer": "{}",
            },
            "projected": {
                "finish_status": "completed",
                "items": [
                    {"kind": "function_call"},
                    {"kind": "output_text", "body": "{}"},
                ],
            },
        },
        {
            "raw": {
                "finish": "ok",
                "answer": '{"terminal":"East Pier","time":"09:00"}',
                "extra_answers": ['{"terminal":"West Pier","time":"10:00"}'],
            },
            "projected": {
                "finish_status": "completed",
                "items": [
                    {
                        "kind": "output_text",
                        "body": '{"terminal":"East Pier","time":"09:00"}',
                    },
                    {
                        "kind": "output_text",
                        "body": '{"terminal":"West Pier","time":"10:00"}',
                    },
                ],
            },
        },
    ]
    expected_spec_digest = "sha256:" + hashlib.sha256(spec_bytes).hexdigest()
    expected_vec_digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(vectors, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).hexdigest()
    )
    if proj["spec_digest"] != expected_spec_digest:
        raise AssertionError("projection spec_digest mismatch")
    if proj["vectors_digest"] != expected_vec_digest:
        raise AssertionError("projection vectors_digest mismatch")

    verify_projection_candidate(
        project_scalar_answer_v1, vectors, http_alt, sample_schema
    )

    assert_raises(
        ValueError,
        lambda: verify_projection_candidate(
            lambda raw: project_scalar_answer_v1(
                {k: v for k, v in raw.items() if k != "refusal"}
            ),
            vectors,
            http_alt,
            sample_schema,
        ),
        "lossy projection erasing refusal",
    )
    assert_raises(
        ValueError,
        lambda: verify_projection_candidate(
            lambda raw: project_scalar_answer_v1(
                {k: v for k, v in raw.items() if k != "tool_calls"}
            ),
            vectors,
            http_alt,
            sample_schema,
        ),
        "lossy projection erasing tool_calls",
    )
    assert_raises(
        ValueError,
        lambda: verify_projection_candidate(
            lambda raw: project_scalar_answer_v1(
                {k: v for k, v in raw.items() if k != "extra_answers"}
            ),
            vectors,
            http_alt,
            sample_schema,
        ),
        "lossy projection collapsing extra outputs",
    )
    assert_raises(
        ValueError,
        lambda: verify_projection_candidate(
            lambda raw: project_scalar_answer_v1(
                {k: v for k, v in raw.items() if k != "extra_items"}
            ),
            vectors,
            http_alt,
            sample_schema,
        ),
        "lossy projection dropping unmapped items",
    )


def main() -> int:
    goneat_bin = shutil.which("goneat")
    if not goneat_bin:
        print("    [!!] goneat not found in PATH", file=sys.stderr)
        return 1

    contract = parse_strict_json((BASE / "contract.json").read_text(encoding="utf-8"))
    object_schemas = contract["object_schemas"]
    if set(object_schemas.keys()) != {"invocation", "outcome", "dialect_profile"}:
        raise AssertionError(f"unexpected object_schemas keys: {object_schemas}")

    expected_core_digest = sha256_prefixed(BASE / "semantic-validation.md")
    expected_invocation_digest = sha256_prefixed(BASE / "invocation.schema.json")
    expected_outcome_digest = sha256_prefixed(BASE / "outcome.schema.json")
    expected_dialect_schema_digest = sha256_prefixed(
        BASE / "dialect-profile.schema.json"
    )
    expected_transport_digests = {
        "http-1.1": sha256_prefixed(BASE / "transports" / "http-1.1.md"),
        "synthetic-local/v0": "sha256:"
        + hashlib.sha256(SYNTHETIC_LOCAL_TRANSPORT_PREIMAGE).hexdigest(),
    }

    # 1. Structural-only fixture checks (independent object schemas; separate from qualification).
    kind_counts = {"invocation": 0, "outcome": 0, "dialect_profile": 0}
    dialects = {}
    for fixture in sorted((BASE / "examples").glob("*.json")):
        doc = parse_strict_json(fixture.read_text(encoding="utf-8"))
        kind = doc["kind"]
        schema_path = BASE / object_schemas[kind]
        if not goneat_validate(goneat_bin, schema_path, fixture):
            raise AssertionError(
                f"example failed direct object schema {schema_path.name}: {fixture}"
            )
        kind_counts[kind] += 1
        if kind == "dialect_profile":
            validate_dialect_semantics(
                doc,
                expected_core_digest,
                expected_invocation_digest,
                expected_outcome_digest,
                expected_dialect_schema_digest,
                expected_transport_digests,
            )
            dialects[doc["dialect_id"]] = doc

    if kind_counts["dialect_profile"] != 3:
        raise AssertionError(f"expected 3 dialect_profile examples, got {kind_counts}")

    http_default = dialects["synthetic.http/v0"]
    http_alt = dialects["synthetic.http-alt/v0"]
    local_witness = dialects["synthetic.local/v0"]

    # 2. Strict JSON profile (including outcome duplicate-member smuggling) and
    # dialect semantic negative controls.
    assert_raises(
        StrictJSONError,
        lambda: parse_strict_json('{"a": 1, "a": 2}'),
        "duplicate JSON member names",
    )
    assert_raises(
        StrictJSONError,
        lambda: parse_strict_json(
            '{"kind":"outcome","capabilities":["contract: inference-invocation/v0"],'
            '"status":"completed","reason":"completed","dispatch":"response_received",'
            '"attempts":1,'
            '"profile":{"transport":"http-1.1","dialect_id":"synthetic.http/v0","revision":1},'
            '"profile":{"transport":"synthetic-local/v0","dialect_id":"synthetic.local/v0","revision":1},'
            '"result":{"terminal":"East Pier","time":"09:00"}}'
        ),
        "outcome record with duplicate profile members",
    )
    assert_raises(
        StrictJSONError,
        lambda: parse_strict_json('{"a": NaN}'),
        "NaN non-finite JSON constant",
    )
    assert_raises(
        StrictJSONError,
        lambda: parse_strict_json('{"a": "\\ud800"}'),
        "unpaired surrogate escape",
    )
    # Depth 128 containers holding a scalar leaf passes; depth 129 fails.
    assert parse_strict_json(("[" * 128) + "0" + ("]" * 128)) is not None
    assert_raises(
        StrictJSONError,
        lambda: parse_strict_json(("[" * 129) + "0" + ("]" * 129)),
        "JSON nesting depth 129 with scalar leaf",
    )
    assert_raises(
        StrictJSONError,
        lambda: parse_strict_json('{"a": 1e10000}'),
        "number exponent > 4 significant digits",
    )

    bad_http_digest = copy.deepcopy(http_default)
    bad_http_digest["contract_pins"]["transport_profile_digest"] = "sha256:" + (
        "0" * 64
    )
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            bad_http_digest,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "mismatched http-1.1 transport_profile_digest",
    )

    for pin_key in ("invocation_schema_digest", "dialect_profile_schema_digest"):
        bad_pin = copy.deepcopy(http_default)
        bad_pin["contract_pins"][pin_key] = "sha256:" + ("0" * 64)
        assert_raises(
            ValueError,
            lambda bp=bad_pin: validate_dialect_semantics(
                bp,
                expected_core_digest,
                expected_invocation_digest,
                expected_outcome_digest,
                expected_dialect_schema_digest,
                expected_transport_digests,
            ),
            f"mismatched {pin_key}",
        )

    bad_local_digest = copy.deepcopy(local_witness)
    bad_local_digest["contract_pins"]["transport_profile_digest"] = "sha256:" + (
        "0" * 64
    )
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            bad_local_digest,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "mismatched synthetic-local/v0 transport_profile_digest",
    )

    no_normal = copy.deepcopy(http_default)
    no_normal["finish_mappings"]["values"] = {"output_cap": "length_limit"}
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            no_normal,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "dialect without normal finish coverage",
    )

    no_output_text = copy.deepcopy(http_default)
    no_output_text["content_mappings"]["item_types"] = {"scratch": "ignored"}
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            no_output_text,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "dialect without output_text content coverage",
    )

    mismatched_finish_ptr = copy.deepcopy(http_default)
    mismatched_finish_ptr["provider_fact_sources"]["native_finish_reason"][
        "pointer"
    ] = "/different_field"
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            mismatched_finish_ptr,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "native_finish_reason pointer diverging from finish_mappings.source_field",
    )

    nested_error_msg = copy.deepcopy(http_default)
    nested_error_msg["provider_fact_sources"]["native_error_type"]["pointer"] = (
        "/error/message/code"
    )
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            nested_error_msg,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "nested error message segment on native_error_type",
    )

    request_id_msg = copy.deepcopy(http_default)
    request_id_msg["provider_fact_sources"]["request_id"] = {
        "source": "error_envelope",
        "pointer": "/error/message",
    }
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            request_id_msg,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "error message segment on request_id",
    )

    api_key_header = copy.deepcopy(http_default)
    api_key_header["provider_fact_sources"]["request_id"] = {
        "source": "response_header",
        "header": "api-key",
    }
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            api_key_header,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "api-key header on request_id",
    )

    duplicate_fact_source = copy.deepcopy(http_default)
    duplicate_fact_source["provider_fact_sources"]["reported_model"] = {
        "source": "response_envelope",
        "pointer": "/termination",
    }
    assert_raises(
        ValueError,
        lambda: validate_dialect_semantics(
            duplicate_fact_source,
            expected_core_digest,
            expected_invocation_digest,
            expected_outcome_digest,
            expected_dialect_schema_digest,
            expected_transport_digests,
        ),
        "two provider facts bound to identical source location",
    )

    # 3. Non-circular profile-bound qualification controls and single-field reject repairs.
    independent_example_expectations = {
        "cancelled-before-send.outcome.json": (
            http_default,
            http_obs(False, False),
        ),
        "cancelled-during-body.outcome.json": (
            http_default,
            http_obs(True, True, 200),
        ),
        "cancelled-in-flight.outcome.json": (
            http_default,
            http_obs(True, False),
        ),
        "completed.outcome.json": (
            http_default,
            http_obs(True, True, 200),
        ),
        "completion-unknown.outcome.json": (
            http_default,
            http_obs(True, False),
        ),
        "incomplete-max-tokens.outcome.json": (
            http_default,
            http_obs(True, True, 200),
        ),
        "rate-limited.outcome.json": (
            http_default,
            http_obs(True, True, 429),
        ),
        "schema-violation-escaped-pointer.outcome.json": (
            http_default,
            http_obs(True, True, 200),
        ),
        "schema-violation-required.outcome.json": (
            http_default,
            http_obs(True, True, 200),
        ),
        "schema-violation.outcome.json": (
            http_default,
            http_obs(True, True, 200),
        ),
        "synthetic-local-completed.outcome.json": (
            local_witness,
            local_obs(True, True, exit_code=0),
        ),
        "synthetic-local-launch-failed.outcome.json": (
            local_witness,
            local_obs(False, False),
        ),
        "synthetic-local-no-response.outcome.json": (
            local_witness,
            local_obs(True, False, exit_code=0),
        ),
        "unexpected-empty-204.outcome.json": (
            http_default,
            http_obs(True, True, 204),
        ),
        "unexpected-status-101.outcome.json": (
            http_default,
            http_obs(True, True, 101),
        ),
        "unsupported-keyword.outcome.json": (
            http_default,
            http_obs(False, False),
        ),
    }

    actual_outcome_examples = {
        p.name for p in sorted((BASE / "examples").glob("*.outcome.json"))
    }
    if set(independent_example_expectations.keys()) != actual_outcome_examples:
        raise AssertionError(
            "independent_example_expectations out of sync with examples/*.outcome.json"
        )

    with tempfile.TemporaryDirectory(prefix="crucible-infer-inv-") as tmp:
        tmpdir = Path(tmp)

        # Single-field repairability check on attempt-count rejects.
        for reject_name in (
            "possibly-sent-zero-attempts.json",
            "response-received-zero-attempts.json",
            "two-attempts.json",
            "cancelled-possibly-sent-zero-attempts.json",
        ):
            repaired = parse_strict_json(
                (BASE / "rejects" / reject_name).read_text(encoding="utf-8")
            )
            repaired["attempts"] = 1
            repaired_file = tmpdir / f"repaired-{reject_name}"
            repaired_file.write_text(json.dumps(repaired), encoding="utf-8")
            if not goneat_validate(
                goneat_bin, BASE / "outcome.schema.json", repaired_file
            ):
                raise AssertionError(
                    f"single-field attempts=1 repair failed on {reject_name}"
                )

        for filename, (expected_prof, obs) in sorted(
            independent_example_expectations.items()
        ):
            doc = parse_strict_json(
                (BASE / "examples" / filename).read_text(encoding="utf-8")
            )
            qualify_outcome_against_profile(doc, expected_prof, obs, goneat_bin, tmpdir)

        http_completed = parse_strict_json(
            (BASE / "examples" / "completed.outcome.json").read_text(encoding="utf-8")
        )
        local_completed = parse_strict_json(
            (BASE / "examples" / "synthetic-local-completed.outcome.json").read_text(
                encoding="utf-8"
            )
        )

        # Negative controls for missing independent observations and exit-only evidence.
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed, local_witness, {}, goneat_bin, tmpdir
            ),
            "empty host_observation {} on synthetic-local completed outcome",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed, local_witness, {"exit_code": 0}, goneat_bin, tmpdir
            ),
            "exit-only host_observation {'exit_code': 0} without response_verified",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_completed, http_default, {}, goneat_bin, tmpdir
            ),
            "empty host_observation {} on HTTP completed outcome",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_completed,
                http_default,
                {"http_status": 404},
                goneat_bin,
                tmpdir,
            ),
            "partial HTTP observation {'http_status': 404} missing handoff/head booleans",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_completed,
                http_default,
                http_obs(True, True, 404),
                goneat_bin,
                tmpdir,
            ),
            "completed HTTP 200 outcome against observed HTTP 404 final head",
        )

        # Case A: Same completed JSON result without http_status passes verified
        # synthetic-local/v0, fails structural HTTP validation when labeled http-1.1,
        # AND fails qualification when relabeled synthetic-local/v0 against a
        # pre-selected HTTP profile (anti-downgrade + anti-relabel).
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed,
                http_default,
                http_obs(True, True, 200),
                goneat_bin,
                tmpdir,
            ),
            "HTTP outcome stripped of http_status and relabeled as synthetic-local/v0",
        )
        http_stripped = copy.deepcopy(local_completed)
        http_stripped["profile"] = {
            "transport": "http-1.1",
            "dialect_id": "synthetic.http/v0",
            "revision": 1,
        }
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_stripped,
                http_default,
                http_obs(True, True, 200),
                goneat_bin,
                tmpdir,
            ),
            "HTTP completed outcome missing http_status",
        )

        # Case B: Paired HTTP 598 evidence across default vs override dialect profiles,
        # plus same-reason-class wrong-status controls (503 vs 598, 500 vs 598).
        http_598_server_error = {
            "kind": "outcome",
            "capabilities": ["contract: inference-invocation/v0"],
            "status": "provider_failure",
            "reason": "server_error",
            "dispatch": "response_received",
            "attempts": 1,
            "profile": {
                "transport": "http-1.1",
                "dialect_id": "synthetic.http/v0",
                "revision": 1,
            },
            "provider": {"http_status": 598},
        }
        http_598_overloaded_default = {
            **copy.deepcopy(http_598_server_error),
            "reason": "overloaded",
        }
        qualify_outcome_against_profile(
            http_598_server_error,
            http_default,
            http_obs(True, True, 598),
            goneat_bin,
            tmpdir,
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_598_overloaded_default,
                http_default,
                http_obs(True, True, 598),
                goneat_bin,
                tmpdir,
            ),
            "598 classified as overloaded without dialect override",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_598_server_error,
                http_default,
                http_obs(True, True, 500),
                goneat_bin,
                tmpdir,
            ),
            "same server_error class with mismatched observed status 500 vs reported 598",
        )

        alt_binding = {
            "transport": "http-1.1",
            "dialect_id": "synthetic.http-alt/v0",
            "revision": 1,
        }
        http_598_overloaded_alt = {
            **copy.deepcopy(http_598_server_error),
            "reason": "overloaded",
            "profile": alt_binding,
        }
        http_598_server_error_alt = {
            **copy.deepcopy(http_598_server_error),
            "reason": "server_error",
            "profile": alt_binding,
        }
        qualify_outcome_against_profile(
            http_598_overloaded_alt,
            http_alt,
            http_obs(True, True, 598),
            goneat_bin,
            tmpdir,
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_598_server_error_alt,
                http_alt,
                http_obs(True, True, 598),
                goneat_bin,
                tmpdir,
            ),
            "598 classified as server_error when dialect overrides 598 to overloaded",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                http_598_overloaded_alt,
                http_alt,
                http_obs(True, True, 503),
                goneat_bin,
                tmpdir,
            ),
            "same overloaded class with mismatched observed status 503 vs reported 598",
        )

        # Case C: Non-HTTP unanswered exit 0 vs valid answer followed by nonzero exit.
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed,
                local_witness,
                local_obs(True, False, exit_code=0),
                goneat_bin,
                tmpdir,
            ),
            "exit 0 without verified response claiming completed",
        )
        qualify_outcome_against_profile(
            local_completed,
            local_witness,
            local_obs(True, True, exit_code=1),
            goneat_bin,
            tmpdir,
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed,
                local_witness,
                local_obs(True, False, exit_code=1),
                goneat_bin,
                tmpdir,
            ),
            "partial stdout and nonzero exit claiming completed",
        )

        # Cancellation before vs after handoff on non-HTTP profile.
        cancelled_pre = parse_strict_json(
            (BASE / "examples" / "cancelled-before-send.outcome.json").read_text(
                encoding="utf-8"
            )
        )
        qualify_outcome_against_profile(
            cancelled_pre,
            local_witness,
            local_obs(False, False),
            goneat_bin,
            tmpdir,
        )
        cancelled_post = {
            "kind": "outcome",
            "capabilities": ["contract: inference-invocation/v0"],
            "status": "cancelled",
            "reason": "deadline",
            "dispatch": "possibly_sent",
            "attempts": 1,
            "profile": {
                "transport": "synthetic-local/v0",
                "dialect_id": "synthetic.local/v0",
                "revision": 1,
            },
        }
        qualify_outcome_against_profile(
            cancelled_post,
            local_witness,
            local_obs(True, False),
            goneat_bin,
            tmpdir,
        )

        # Unknown transport profile and wrapper lacking isolation guarantees fail closed.
        unknown_profile = {
            **copy.deepcopy(local_witness),
            "transport": "unqualified-cli/v0",
        }
        unknown_outcome = {
            **copy.deepcopy(local_completed),
            "profile": {
                "transport": "unqualified-cli/v0",
                "dialect_id": "synthetic.local/v0",
                "revision": 1,
            },
        }
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                unknown_outcome,
                unknown_profile,
                local_obs(True, True, exit_code=0),
                goneat_bin,
                tmpdir,
            ),
            "unrecognized transport token",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed,
                local_witness,
                local_obs(True, True, exit_code=0, single_attempt=False),
                goneat_bin,
                tmpdir,
            ),
            "wrapper missing single_attempt_enforced",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed,
                local_witness,
                local_obs(True, True, exit_code=0, tool_free=False),
                goneat_bin,
                tmpdir,
            ),
            "wrapper missing tool_free_enforced",
        )
        assert_raises(
            ValueError,
            lambda: qualify_outcome_against_profile(
                local_completed,
                local_witness,
                local_obs(True, True, exit_code=0, isolated=False),
                goneat_bin,
                tmpdir,
            ),
            "wrapper missing state_isolated",
        )

    # 4. Envelope precedence, strict-JSON, content-classification, and full subset
    # controls across both HTTP dialects with no core changes.
    sample_schema = {
        "type": "object",
        "additionalProperties": false_val(),
        "required": ["terminal", "time"],
        "properties": {
            "terminal": {"type": "string"},
            "time": {"type": "string"},
        },
    }
    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [
                    {"segment_kind": "scratch", "summary": "ignored"},
                    {
                        "segment_kind": "answer_json",
                        "payload": '{"terminal":"East Pier","time":"09:00"}',
                    },
                ],
            }
        ),
        sample_schema,
        http_default,
    ) == ("completed", "completed", {"terminal": "East Pier", "time": "09:00"})

    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "finish": "ok",
                "answer": '{"terminal":"East Pier","time":"09:00"}',
            }
        ),
        sample_schema,
        http_alt,
        projector=project_scalar_answer_v1,
    ) == ("completed", "completed", {"terminal": "East Pier", "time": "09:00"})

    verify_scalar_projection_witness(http_alt, sample_schema)

    # Strict JSON envelope rejection (NaN inside otherwise valid envelope -> malformed_envelope).
    assert evaluate_envelope_under_profile(
        '{"termination":"complete","unused":NaN,"segments":[{"segment_kind":"answer_json","payload":"{\\"terminal\\":\\"East Pier\\",\\"time\\":\\"09:00\\"}"}]}',
        sample_schema,
        http_default,
    ) == ("unexpected_response", "malformed_envelope", None)

    # Section 6 output-text classification controls:
    # - RFC 8259 whitespace only -> empty
    # - U+00A0 non-breaking space -> not_json (NOT empty)
    # - "{} {}" -> multiple_values (NOT not_json)
    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [{"segment_kind": "answer_json", "payload": " \t\r\n "}],
            }
        ),
        sample_schema,
        http_default,
    ) == ("invalid_output", "empty", None)

    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [{"segment_kind": "answer_json", "payload": "\u00a0"}],
            }
        ),
        sample_schema,
        http_default,
    ) == ("invalid_output", "not_json", None)

    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [{"segment_kind": "answer_json", "payload": "{} {}"}],
            }
        ),
        sample_schema,
        http_default,
    ) == ("invalid_output", "multiple_values", None)

    # Full output-schema-subset validation controls (integer, enum, const, boolean, array).
    int_enum_schema = {
        "type": "object",
        "additionalProperties": false_val(),
        "required": ["n", "tags"],
        "properties": {
            "n": {"type": "integer", "enum": [1]},
            "tags": {"type": "array", "items": {"type": "string", "const": "ok"}},
        },
    }
    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [
                    {
                        "segment_kind": "answer_json",
                        "payload": '{"n":1.0,"tags":["ok"]}',
                    }
                ],
            }
        ),
        int_enum_schema,
        http_default,
    ) == ("completed", "completed", {"n": 1, "tags": ["ok"]})

    for bad_output in (
        '{"n":"wrong type","tags":["ok"]}',
        '{"n":2,"tags":["ok"]}',
        '{"n":true,"tags":["ok"]}',
        '{"n":1,"tags":["wrong"]}',
    ):
        assert evaluate_envelope_under_profile(
            json.dumps(
                {
                    "termination": "complete",
                    "segments": [
                        {"segment_kind": "answer_json", "payload": bad_output}
                    ],
                }
            ),
            int_enum_schema,
            http_default,
        ) == ("invalid_output", "schema_violation", None)

    # Exact high-precision Decimal result preservation (no binary float rounding)
    # and depth-128 envelope container acceptance with scalar leaf.
    exact_dec = Decimal("0.1000000000000000000000000001")
    exact_num_schema = {
        "type": "object",
        "additionalProperties": false_val(),
        "required": ["n"],
        "properties": {
            "n": {"type": "number", "const": exact_dec},
        },
    }
    status_dec, reason_dec, result_dec = evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [
                    {
                        "segment_kind": "answer_json",
                        "payload": '{"n":0.1000000000000000000000000001}',
                    }
                ],
            }
        ),
        exact_num_schema,
        http_default,
    )
    assert (status_dec, reason_dec, result_dec) == (
        "completed",
        "completed",
        {"n": exact_dec},
    )
    assert validate_output_against_subset(result_dec, exact_num_schema)

    env_depth_128 = (
        '{"termination":"complete","extra":'
        + (("[" * 127) + "0" + ("]" * 127))
        + ',"segments":[{"segment_kind":"answer_json","payload":"{\\"terminal\\":\\"East Pier\\",\\"time\\":\\"09:00\\"}"}]}'
    )
    assert evaluate_envelope_under_profile(
        env_depth_128,
        sample_schema,
        http_default,
    ) == ("completed", "completed", {"terminal": "East Pier", "time": "09:00"})

    env_depth_129 = (
        '{"termination":"complete","extra":'
        + (("[" * 128) + "0" + ("]" * 128))
        + ',"segments":[{"segment_kind":"answer_json","payload":"{\\"terminal\\":\\"East Pier\\",\\"time\\":\\"09:00\\"}"}]}'
    )
    assert evaluate_envelope_under_profile(
        env_depth_129,
        sample_schema,
        http_default,
    ) == ("unexpected_response", "malformed_envelope", None)

    # Unknown finish token falls back deterministically to unknown_finish_reason.
    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "unlisted_signal",
                "segments": [
                    {
                        "segment_kind": "answer_json",
                        "payload": '{"terminal":"East Pier","time":"09:00"}',
                    }
                ],
            }
        ),
        sample_schema,
        http_default,
    ) == ("unexpected_response", "unknown_finish_reason", None)

    # Content-carried refusal overrides normal finish token.
    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "decline_note": "Policy decline",
                "segments": [],
            }
        ),
        sample_schema,
        http_default,
    ) == ("refused", "refusal", None)

    # length_limit (DEC-14) precedes tool_call item (DEC-15), whereas tool_call
    # overrides normal finish (DEC-15).
    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "output_cap",
                "segments": [{"segment_kind": "invoke_action", "name": "noop"}],
            }
        ),
        sample_schema,
        http_default,
    ) == ("incomplete", "max_output_tokens", None)

    assert evaluate_envelope_under_profile(
        json.dumps(
            {
                "termination": "complete",
                "segments": [{"segment_kind": "invoke_action", "name": "noop"}],
            }
        ),
        sample_schema,
        http_default,
    ) == ("unexpected_response", "tool_request", None)

    print(
        "    [ok] inference-invocation profile, manifest, strict-JSON/subset, "
        "and non-circular qualification controls passed"
    )
    return 0


def false_val() -> bool:
    return False


if __name__ == "__main__":
    sys.exit(main())

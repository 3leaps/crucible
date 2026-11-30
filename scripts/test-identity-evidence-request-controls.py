#!/usr/bin/env python3
"""Controls for identity-evidence-request/v0 contract, schema, vectors, and EPR-0002 mutations."""

from __future__ import annotations

import base64
import concurrent.futures
import copy
import datetime
import hashlib
import importlib.util
import json
import math
import pathlib
import re
import shutil
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
IER_DIR = ROOT / "schemas/identity-evidence-request/v0"
IE_SCHEMA = ROOT / "schemas/identity-evidence/v0/report.schema.json"

BASE64URL_FV_RE = re.compile(r"^[A-Za-z0-9_-]{22,256}$")
SAFE_PROFILE_ID_RE = re.compile(r"^[\x21-\x7E]{1,512}$")
UTC_INSTANT_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")

REQUIRED_MUTATION_GATES = {
    "outer-request-schema",
    "inner-report-schema",
    "inner-report-semantics",
    "evidence-digest",
    "evidence-report-id",
    "observation-only-evaluator",
    "observation-only-assessments",
    "evidence-method",
    "evidence-method-resolved",
    "fresh-value-present",
    "fresh-value-canonical-b64",
    "fresh-value-known",
    "fresh-value-issuer",
    "fresh-value-issued-audience",
    "fresh-value-expiry",
    "fresh-value-window-max",
    "fresh-value-window-positive",
    "fresh-value-skew",
    "replay-fresh-value",
    "replay-request-id",
    "replay-store-availability",
    "audience",
    "bindings",
    "bindings-declaration",
    "crypto-status-not-selected",
    "accepted-suite",
    "accepted-key-rep",
    "verifier-available",
    "key-digest",
    "proof-sig-digest",
    "proof-transcript-digest",
    "proof-verify",
    "closed-schema-tool",
}

NORMATIVE_LIMITS = {
    "outer_request_bytes": 327680,
    "outer_json_nesting_depth": 18,
    "inner_report_bytes": 262144,
    "inner_json_nesting_depth": 16,
    "inner_provenance_depth": 4,
    "inner_provenance_max_retrievals": 32,
}
NORMATIVE_MAX_FRESH_VALUE_SECONDS = 300
NORMATIVE_MAX_FUTURE_SKEW_SECONDS = 5


def _load_jcs_dumps():
    spec = importlib.util.spec_from_file_location(
        "rfc8785_canonicalize", ROOT / "scripts/rfc8785-canonicalize.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load scripts/rfc8785-canonicalize.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.jcs_dumps


def _load_ie_controls():
    spec = importlib.util.spec_from_file_location(
        "test_identity_evidence_controls",
        ROOT / "scripts/test-identity-evidence-controls.py",
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load scripts/test-identity-evidence-controls.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.shape_suite, mod.necessary_conditions, mod.json_equal


jcs_dumps = _load_jcs_dumps()
shape_suite, necessary_conditions, json_equal = _load_ie_controls()


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def sha256_prefixed(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def file_sha256(path: pathlib.Path) -> str:
    return sha256_prefixed(path.read_bytes())


def safe_jcs_bytes(obj: object) -> bytes:
    """Serialize obj to RFC 8785 canonical UTF-8 bytes; normalize JCS-domain errors to request-wire-invalid."""
    try:
        return jcs_dumps(obj).encode("utf-8")
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("request-wire-invalid") from exc


def jcs_digest(obj: object) -> str:
    return sha256_prefixed(safe_jcs_bytes(obj))


def parse_utc(raw: str) -> datetime.datetime:
    if not isinstance(raw, str) or not UTC_INSTANT_RE.fullmatch(raw):
        raise ValueError(f"invalid UTC instant: {raw!r}")
    return datetime.datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc
    )


def is_valid_unpadded_base64url_128bit(
    value: object, *, check_canonical: bool = True
) -> bool:
    """Validate canonical unpadded Base64url encoding of >= 16 bytes (128 bits)."""
    if not isinstance(value, str) or not BASE64URL_FV_RE.fullmatch(value):
        return False
    if len(value) % 4 == 1:
        return False
    padded = value + "=" * ((-len(value)) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return False
    if len(decoded) < 16:
        return False
    if check_canonical:
        canonical = base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii")
        if canonical != value:
            return False
    return True


def json_nesting_depth(obj: object) -> int:
    """Iterative JSON nesting-depth measure (safe for arbitrarily deep structures)."""
    max_depth = 0
    stack: list[tuple[object, int]] = [(obj, 0)]
    while stack:
        node, cur = stack.pop()
        if isinstance(node, dict):
            nxt = cur + 1
            if nxt > max_depth:
                max_depth = nxt
            for v in node.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, nxt))
        elif isinstance(node, list):
            nxt = cur + 1
            if nxt > max_depth:
                max_depth = nxt
            for item in node:
                if isinstance(item, (dict, list)):
                    stack.append((item, nxt))
    return max_depth


def scan_json_depth_iterative(text: str, max_depth: int) -> None:
    """Iterative nesting-depth pre-check so deep payloads never trigger RecursionError."""
    depth = 0
    in_str = False
    escaped = False
    for ch in text:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in "{[":
                depth += 1
                if depth > max_depth:
                    raise ValueError("request-wire-invalid")
            elif ch in "}]":
                depth -= 1
                if depth < 0:
                    raise ValueError("request-wire-invalid")


def extract_received_inner_report_bytes(raw_bytes: bytes) -> int | None:
    """Measure the exact received byte span of top-level evidence.report in UTF-8 JSON."""
    text = raw_bytes.decode("utf-8")
    n = len(text)

    def skip_ws(i: int) -> int:
        while i < n and text[i] in " \t\r\n":
            i += 1
        return i

    def scan_string(i: int) -> tuple[str, int]:
        # text[i] == '"'
        end = i + 1
        while end < n:
            ch = text[end]
            if ch == "\\":
                end += 2
                continue
            if ch == '"':
                return json.loads(text[i : end + 1]), end + 1
            end += 1
        raise ValueError("request-wire-invalid")

    def skip_value(i: int) -> int:
        i = skip_ws(i)
        if i >= n:
            raise ValueError("request-wire-invalid")
        ch = text[i]
        if ch == '"':
            _, nxt = scan_string(i)
            return nxt
        if ch in "{[":
            depth = 0
            in_s = False
            esc = False
            j = i
            while j < n:
                c = text[j]
                if in_s:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_s = False
                else:
                    if c == '"':
                        in_s = True
                    elif c in "{[":
                        depth += 1
                    elif c in "}]":
                        depth -= 1
                        if depth == 0:
                            return j + 1
                j += 1
            raise ValueError("request-wire-invalid")
        j = i
        while j < n and text[j] not in " \t\r\n,}]":
            j += 1
        return j

    def find_member_span(
        obj_start: int, obj_end: int, target_key: str
    ) -> tuple[int, int] | None:
        i = skip_ws(obj_start + 1)
        if i < obj_end and text[i] == "}":
            return None
        while i < obj_end:
            i = skip_ws(i)
            if i >= obj_end or text[i] != '"':
                return None
            key, i = scan_string(i)
            i = skip_ws(i)
            if i >= obj_end or text[i] != ":":
                return None
            val_start = skip_ws(i + 1)
            val_end = skip_value(val_start)
            if key == target_key:
                return val_start, val_end
            i = skip_ws(val_end)
            if i < obj_end and text[i] == ",":
                i += 1
            else:
                break
        return None

    root_start = skip_ws(0)
    if root_start >= n or text[root_start] != "{":
        return None
    root_end = skip_value(root_start)
    ev_span = find_member_span(root_start, root_end, "evidence")
    if ev_span is None or text[ev_span[0]] != "{":
        return None
    rep_span = find_member_span(ev_span[0], ev_span[1], "report")
    if rep_span is None:
        return None
    return len(text[rep_span[0] : rep_span[1]].encode("utf-8"))


def parse_wire_json(
    raw_bytes: bytes,
    *,
    max_bytes: int,
    max_depth: int,
    max_inner_report_bytes: int | None = None,
    max_inner_report_depth: int | None = None,
    check_canonical_bytes: bool = True,
) -> dict:
    """Strict wire parser: byte cap, UTF-8, iterative depth cap, no NaN/Infinity,
    no lone surrogates, no duplicate keys, JCS domain check, and canonical/received caps."""
    if len(raw_bytes) > max_bytes:
        raise ValueError("request-wire-invalid")
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("request-wire-invalid") from exc

    scan_json_depth_iterative(text, max_depth)

    def no_dupes(pairs: list[tuple[str, object]]) -> dict:
        out: dict = {}
        for k, v in pairs:
            if k in out:
                raise ValueError("request-wire-invalid")
            out[k] = v
        return out

    def reject_constant(_raw: str) -> object:
        raise ValueError("request-wire-invalid")

    def check_finite_float(raw: str) -> float:
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError("request-wire-invalid")
        return val

    try:
        parsed = json.loads(
            text,
            object_pairs_hook=no_dupes,
            parse_constant=reject_constant,
            parse_float=check_finite_float,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError("request-wire-invalid") from exc

    # Reject lone surrogates produced by \uD800..\uDFFF escapes in JSON strings.
    def check_surrogates(node: object) -> None:
        if isinstance(node, str):
            for ch in node:
                if 0xD800 <= ord(ch) <= 0xDFFF:
                    raise ValueError("request-wire-invalid")
        elif isinstance(node, dict):
            for k, v in node.items():
                check_surrogates(k)
                check_surrogates(v)
        elif isinstance(node, list):
            for item in node:
                check_surrogates(item)

    check_surrogates(parsed)
    if not isinstance(parsed, dict):
        raise ValueError("request-wire-invalid")
    if json_nesting_depth(parsed) > max_depth:
        raise ValueError("request-wire-invalid")

    # Validate complete JCS domain (rejects integers > 2^53-1 and noncharacters like U+FFFF)
    # and enforce outer canonical byte limit independently of received bytes.
    outer_canon = safe_jcs_bytes(parsed)
    if check_canonical_bytes and len(outer_canon) > max_bytes:
        raise ValueError("request-wire-invalid")

    if max_inner_report_bytes is not None:
        recv_inner = extract_received_inner_report_bytes(raw_bytes)
        if recv_inner is not None and recv_inner > max_inner_report_bytes:
            raise ValueError("request-wire-invalid")

    ev = parsed.get("evidence")
    if isinstance(ev, dict) and isinstance(ev.get("report"), dict):
        if max_inner_report_bytes is not None:
            canon_inner = safe_jcs_bytes(ev["report"])
            if check_canonical_bytes and len(canon_inner) > max_inner_report_bytes:
                raise ValueError("request-wire-invalid")
        if max_inner_report_depth is not None:
            if json_nesting_depth(ev["report"]) > max_inner_report_depth:
                raise ValueError("request-wire-invalid")

    return parsed


def compute_public_key_digest(rep_id: str, pubkey_bytes: bytes) -> str:
    if not isinstance(rep_id, str) or not SAFE_PROFILE_ID_RE.fullmatch(rep_id):
        raise ValueError("request-shape-invalid")
    preimage = (
        b"3leaps-public-key-digest-v0\x00"
        + rep_id.encode("ascii")
        + b"\x00"
        + pubkey_bytes
    )
    return sha256_prefixed(preimage)


def unsigned_request_core(req: dict) -> dict:
    core = copy.deepcopy(req)
    core.pop("proof", None)
    return core


def build_transcript(req: dict) -> dict:
    return {
        "audience": req["audience"],
        "contract": req["contract"],
        "domain": "3leaps.identity-evidence-request.possession-proof.v0",
        "fresh_value": req["fresh_value"],
        "proof_suite": req["proof"]["suite"],
        "request_digest": jcs_digest(unsigned_request_core(req)),
        "session_key": req["session_key"],
    }


def _pin_matches(descriptor: object, accepted_list: list[dict]) -> bool:
    if not isinstance(descriptor, dict):
        return False
    desc_id = descriptor.get("id")
    desc_rev = descriptor.get("revision")
    if not isinstance(desc_id, str) or not isinstance(desc_rev, str):
        return False
    for entry in accepted_list:
        if entry.get("id") == desc_id and entry.get("revision") == desc_rev:
            return True
    return False


def _decode_hex_field(ctx: dict, key: str) -> bytes | None:
    raw = ctx.get(key)
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return bytes.fromhex(raw)
    except ValueError:
        return None


def validate_inner_report_dag(
    report: dict,
    input_reports_map: object,
    limits: dict,
    *,
    input_schema_valid: dict[str, bool] | None = None,
    strict_input_wire: bool = True,
) -> None:
    """Validate inner identity-evidence/v0 necessary conditions and recursive input_reports DAG.

    Uses full RFC 8785 digests (jcs_digest), requires affirmative source schema intake
    verdicts (input_schema_valid[rid] is True) for every resolved source (whether pre-parsed
    dict or raw UTF-8 JSON bytes verified via parse_wire_json), and enforces parent
    report-admission provenance depth (<= 4), shared retrieval budget (<= 32), cycle
    detection, and inner wire caps on every resolved input report. No network retrieval.
    """
    resolved_map = input_reports_map if isinstance(input_reports_map, dict) else {}
    schema_verdicts = input_schema_valid if isinstance(input_schema_valid, dict) else {}
    max_depth = limits["inner_provenance_depth"]
    max_retrievals = limits["inner_provenance_max_retrievals"]
    max_inner_bytes = limits["inner_report_bytes"]
    max_inner_depth = limits["inner_json_nesting_depth"]
    retrieval_attempts = [0]

    def _walk(rep: dict, depth: int, active_ids: set[str]) -> None:
        if not isinstance(rep, dict):
            raise ValueError("invalid-input-report")
        if depth > 0:
            if json_nesting_depth(rep) > max_inner_depth:
                raise ValueError("input-report-depth-exceeded")
            if len(safe_jcs_bytes(rep)) > max_inner_bytes:
                raise ValueError("input-report-too-large")

        # Validate unique IDs on input_reports before stripping them for local checks.
        inputs = rep.get("input_reports")
        if not isinstance(inputs, list):
            raise ValueError("missing-input-reports")
        if len({r["id"] for r in inputs}) != len(inputs):
            raise ValueError("duplicate-reference")
        if len({r["report_id"] for r in inputs}) != len(inputs):
            raise ValueError("duplicate-reference")

        # Run identity-evidence/v0 necessary_conditions on local collections & timestamps.
        local_rep = copy.deepcopy(rep)
        local_rep["input_reports"] = []
        for coll in ("evidence", "capabilities"):
            for item in local_rep.get(coll, []):
                if isinstance(item, dict):
                    item.pop("origin", None)
        necessary_conditions(local_rep)

        indexes = {
            coll: {r["id"]: r for r in rep[coll]}
            for coll in ("subjects", "identifiers", "keys", "claims")
        }
        created = parse_utc(rep["created_at"])

        resolved: dict[str, dict] = {}
        for source in inputs:
            retrieval_attempts[0] += 1
            if retrieval_attempts[0] > max_retrievals:
                raise ValueError("provenance-retrieval-budget-exceeded")
            src_rid = source["report_id"]
            if src_rid in active_ids:
                raise ValueError("provenance-cycle")
            if depth + 1 > max_depth:
                raise ValueError("provenance-depth-exceeded")
            if schema_verdicts.get(src_rid) is not True:
                raise ValueError("input-report-schema-invalid")
            raw_or_obj = resolved_map.get(src_rid)
            if isinstance(raw_or_obj, (bytes, bytearray)):
                if strict_input_wire:
                    original = parse_wire_json(
                        bytes(raw_or_obj),
                        max_bytes=max_inner_bytes,
                        max_depth=max_inner_depth,
                    )
                else:
                    original = json.loads(bytes(raw_or_obj).decode("utf-8"))
            else:
                original = raw_or_obj
            if not isinstance(original, dict):
                raise ValueError("input-report-unavailable")
            if original.get("report_id") != src_rid:
                raise ValueError("input-report-id-mismatch")
            if jcs_digest(original) != source["digest"]:
                raise ValueError("input-report-digest-mismatch")
            if (
                src_rid == rep["report_id"]
                or parse_utc(original["created_at"]) > created
            ):
                raise ValueError("invalid-input-report")
            _walk(original, depth + 1, active_ids | {src_rid})
            resolved[source["id"]] = original

        for coll in ("evidence", "capabilities"):
            for r in rep[coll]:
                if "origin" not in r:
                    continue
                origin = r["origin"]
                source = resolved.get(origin["input_ref"])
                if source is None:
                    raise ValueError("unknown-input-report")
                old = next(
                    (x for x in source[coll] if x["id"] == origin["record_ref"]), None
                )
                stripped = {k: v for k, v in r.items() if k != "origin"}
                old_stripped = {k: v for k, v in (old or {}).items() if k != "origin"}
                if old is None or not json_equal(stripped, old_stripped):
                    raise ValueError("input-observation-changed")
                references = [("subjects", r["subject_ref"])]
                references += [
                    (c_name, r[field])
                    for field, c_name in (
                        ("identifier_ref", "identifiers"),
                        ("key_ref", "keys"),
                    )
                    if field in r
                ]
                references += [("claims", x) for x in r.get("claim_refs", [])]
                references += [
                    ("subjects", x)
                    for x in r.get("boundary", {}).get("comparison_subject_refs", [])
                ]
                for c_name, rid in references:
                    old_item = next((x for x in source[c_name] if x["id"] == rid), None)
                    if old_item is None or not json_equal(
                        old_item, indexes[c_name].get(rid)
                    ):
                        raise ValueError("input-reference-changed")

    root_id = report.get("report_id")
    if not isinstance(root_id, str) or not root_id:
        raise ValueError("missing-report-id")
    _walk(report, 0, {root_id})


class InMemoryReplayStore:
    """Thread-safe atomic single-use replay store for (issuer, fresh_value) and (issuer, request_id)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._claimed_fvs: set[tuple[tuple[str, str], str]] = set()
        self._claimed_req_ids: set[tuple[tuple[str, str], str]] = set()

    def atomic_claim(
        self,
        issuer: dict,
        fv_value: str,
        request_id: str,
        expires_at: datetime.datetime,
        now: datetime.datetime,
    ) -> str:
        issuer_key = (issuer["namespace"], issuer["value"])
        fv_key = (issuer_key, fv_value)
        req_key = (issuer_key, request_id)
        with self._lock:
            if now >= expires_at:
                return "request-fresh-value-expired"
            if fv_key in self._claimed_fvs:
                return "request-fresh-value-replayed"
            if req_key in self._claimed_req_ids:
                return "request-id-replayed"
            self._claimed_fvs.add(fv_key)
            self._claimed_req_ids.add(req_key)
            return "claimed"


def admit_request(
    req: dict,
    ctx: dict,
    profile: dict,
    *,
    outer_schema_valid: bool = True,
    inner_schema_valid: bool = True,
    input_schema_valid: dict[str, bool] | None = None,
    replay_store: InMemoryReplayStore | None = None,
    commit_now: str | None = None,
    disable_gate: str | None = None,
) -> str:
    """Reference admission evaluator for identity-evidence-request/v0 vectors.

    Executes all side-effect-free checks before the atomic replay commit point.
    Returns 'admit' or one of the exact refusal codes in profile['refusal_codes'].
    Supports disable_gate for EPR-0002 mutation witnesses.
    """
    limits = profile["limits"]

    # 1. Wire limits & JCS-domain validity on outer request and inner evidence.report
    if disable_gate != "wire-limits":
        if json_nesting_depth(req) > limits["outer_json_nesting_depth"]:
            return "request-wire-invalid"
        ev = req.get("evidence")
        if isinstance(ev, dict) and isinstance(ev.get("report"), dict):
            if json_nesting_depth(ev["report"]) > limits["inner_json_nesting_depth"]:
                return "request-wire-invalid"
        try:
            outer_bytes = len(safe_jcs_bytes(req))
        except ValueError:
            return "request-wire-invalid"
        if outer_bytes > limits["outer_request_bytes"]:
            return "request-wire-invalid"
        if isinstance(ev, dict) and isinstance(ev.get("report"), dict):
            try:
                inner_bytes = len(safe_jcs_bytes(ev["report"]))
            except ValueError:
                return "request-wire-invalid"
            if (
                disable_gate != "inner-byte-cap"
                and inner_bytes > limits["inner_report_bytes"]
            ):
                return "request-wire-invalid"

    # 2. Closed tool shape (no release signature field)
    if disable_gate != "closed-schema-tool":
        tool = req.get("tool")
        if not isinstance(tool, dict) or set(tool.keys()) != {"name", "version"}:
            return "request-shape-invalid"

    # 3. Fresh value presence & canonical unpadded Base64url (>= 128 bits)
    fv = req.get("fresh_value")
    if disable_gate != "fresh-value-present":
        if not isinstance(fv, dict) or not is_valid_unpadded_base64url_128bit(
            fv.get("value"),
            check_canonical=(disable_gate != "fresh-value-canonical-b64"),
        ):
            return "request-fresh-value-missing"

    # 4. Bindings structural check (preserves bindings-mismatch precedence over generic schema refusal)
    bindings = req.get("bindings")
    if not isinstance(bindings, dict):
        return "request-shape-invalid"
    sk_mode = bindings.get("session_key")
    has_key = "session_key" in req
    has_proof = "proof" in req
    if disable_gate != "bindings":
        if bindings.get("fresh_value") != "issuer-supplied":
            return "request-bindings-mismatch"
        if sk_mode == "present" and not (has_key and has_proof):
            return "request-bindings-mismatch"
        if sk_mode in ("deferred", "not-possible") and (has_key or has_proof):
            return "request-bindings-mismatch"

    # 5. Outer request.schema.json gate (wrong contract, unknown top-level property, etc.)
    if disable_gate != "outer-request-schema" and not outer_schema_valid:
        return "request-shape-invalid"

    # 6. Audience match
    if disable_gate != "audience":
        if req.get("audience") != ctx["expected_audience"]:
            return "request-audience-mismatch"

    # 7. Issuer/audience-bound fresh_value issuance check
    if disable_gate != "fresh-value-issuer":
        if fv.get("issuer") != ctx.get("expected_issuer"):
            return "request-fresh-value-unknown"
    if disable_gate != "fresh-value-known":
        issued_entries = ctx.get("issued_fresh_values", [])
        if disable_gate == "fresh-value-issued-audience":
            matched_issued = any(
                isinstance(e, dict) and e.get("fresh_value") == fv
                for e in issued_entries
            )
        else:
            matched_issued = {
                "fresh_value": fv,
                "audience": req.get("audience"),
            } in issued_entries
        if not matched_issued:
            return "request-fresh-value-unknown"

    # 8. Fresh value time window, skew, and strictly-before expiry
    now = parse_utc(ctx["now"])
    issued_at = parse_utc(fv["issued_at"])
    expires_at = parse_utc(fv["expires_at"])
    delta = (expires_at - issued_at).total_seconds()
    if disable_gate != "fresh-value-window-positive" and delta <= 0:
        return "request-fresh-value-expired"
    if (
        disable_gate != "fresh-value-window-max"
        and delta > profile["max_fresh_value_seconds"]
    ):
        return "request-fresh-value-expired"
    if disable_gate != "fresh-value-skew":
        if (issued_at - now).total_seconds() > profile["max_future_skew_seconds"]:
            return "request-fresh-value-not-yet-valid"
    if disable_gate != "fresh-value-expiry":
        if now >= expires_at:
            return "request-fresh-value-expired"

    # 9. Evidence binding, digest, observation-only (isolated checks), inner schema,
    #    inner semantic admission (necessary_conditions), and (id, revision) method match
    ev = req["evidence"]
    report = ev["report"]
    if disable_gate != "evidence-report-id":
        if ev["report_id"] != report.get("report_id"):
            return "request-evidence-digest-mismatch"
    if disable_gate != "evidence-digest":
        if ev["report_digest"] != jcs_digest(report):
            return "request-evidence-digest-mismatch"

    if disable_gate != "observation-only-evaluator" and "evaluator" in report:
        return "request-evidence-not-observation-only"
    if (
        disable_gate != "observation-only-assessments"
        and isinstance(report.get("assessments"), list)
        and len(report["assessments"]) > 0
    ):
        return "request-evidence-not-observation-only"

    if disable_gate != "inner-report-schema" and not inner_schema_valid:
        return "request-shape-invalid"

    if disable_gate not in ("inner-report-semantics", "inner-report-schema"):
        try:
            validate_inner_report_dag(
                report,
                ctx.get("input_reports"),
                limits,
                input_schema_valid=input_schema_valid,
                strict_input_wire=(disable_gate != "input-wire-strict"),
            )
        except (ValueError, KeyError, TypeError):
            return "request-evidence-invalid"

    profile_methods = ctx.get("profile_methods")
    if not isinstance(profile_methods, dict):
        profile_methods = {}
    methods_seen: set[str] = set()
    for item in report.get("evidence", []):
        method = item.get("method")
        if isinstance(method, str):
            methods_seen.add(method)
        fp = item.get("format_profile")
        fp_id = fp.get("id") if isinstance(fp, dict) else None
        fp_rev = fp.get("revision") if isinstance(fp, dict) else None
        pin_key = (
            f"{fp_id}@{fp_rev}"
            if isinstance(fp_id, str) and isinstance(fp_rev, str)
            else None
        )
        if pin_key is None or pin_key not in profile_methods:
            if disable_gate != "evidence-method-resolved":
                return "request-evidence-method-mismatch"
        elif disable_gate != "evidence-method" and method != profile_methods[pin_key]:
            return "request-evidence-method-mismatch"

    # 10. Declaration binding constraint (applies to declaration-only and mixed-method reports)
    if disable_gate != "bindings-declaration":
        if "declaration" in methods_seen and sk_mode != "not-possible":
            return "request-bindings-mismatch"

    # 11. Session key & possession proof verification (authoritative profile crypto_profile_status)
    if sk_mode == "present":
        if (
            disable_gate != "crypto-status-not-selected"
            and profile.get("crypto_profile_status") == "not-selected"
        ):
            return "request-session-key-unsupported"

        suite_desc = req["proof"]["suite"]
        rep_desc = req["session_key"]["representation_profile"]
        if disable_gate != "accepted-suite" and not _pin_matches(
            suite_desc, ctx.get("accepted_suites", [])
        ):
            return "unsupported-crypto-suite"
        if disable_gate != "accepted-key-rep" and not _pin_matches(
            rep_desc, ctx.get("accepted_key_representations", [])
        ):
            return "unsupported-key-representation"

        v_state = ctx.get("verifier_state")
        if v_state not in ("ok", "invalid"):
            if disable_gate != "verifier-available":
                return "proof-verifier-unavailable"

        pubkey_bytes = _decode_hex_field(ctx, "supplied_pubkey_hex")
        if disable_gate != "key-digest":
            if pubkey_bytes is None:
                return "request-key-digest-mismatch"
            expected_pk_digest = compute_public_key_digest(rep_desc["id"], pubkey_bytes)
            if req["session_key"]["public_key_digest"] != expected_pk_digest:
                return "request-key-digest-mismatch"

        sig_bytes = _decode_hex_field(ctx, "supplied_sig_hex")
        if disable_gate != "proof-sig-digest":
            if sig_bytes is None:
                return "request-proof-malformed"
            if req["proof"]["signature_digest"] != sha256_prefixed(sig_bytes):
                return "request-proof-malformed"

        expected_transcript_digest = jcs_digest(build_transcript(req))
        if (
            disable_gate != "proof-transcript-digest"
            and req["proof"]["transcript_digest"] != expected_transcript_digest
        ):
            return "request-proof-malformed"

        if disable_gate != "proof-verify" and v_state == "invalid":
            return "request-proof-invalid"

    # 12. Atomic replay commit point (only AFTER all side-effect-free checks pass)
    if replay_store is not None:
        claim_time = parse_utc(commit_now or ctx["now"])
        claim_res = replay_store.atomic_claim(
            fv["issuer"],
            fv["value"],
            req["request_id"],
            expires_at,
            claim_time,
        )
        if claim_res != "claimed":
            return claim_res
    else:
        replay = ctx.get("replay_status")
        if replay == "duplicate_fresh_value":
            if disable_gate != "replay-fresh-value":
                return "request-fresh-value-replayed"
        elif replay == "duplicate_request_id":
            if disable_gate != "replay-request-id":
                return "request-id-replayed"
        elif replay != "claimed":
            if disable_gate != "replay-store-availability":
                return "request-replay-store-unavailable"

    return "admit"


def run_goneat_suite(items: list[tuple[str, pathlib.Path, str]]) -> dict[str, bool]:
    """Run batched goneat validate suite via shared shape_suite helper."""
    goneat_bin = shutil.which("goneat")
    require(goneat_bin is not None, "goneat is required")
    return shape_suite(items, goneat_bin)


def check_wire_boundaries(profile: dict, base_req: dict) -> None:
    limits = profile["limits"]
    outer_max = limits["outer_request_bytes"]
    outer_depth = limits["outer_json_nesting_depth"]
    inner_max = limits["inner_report_bytes"]
    inner_depth = limits["inner_json_nesting_depth"]

    def expect_wire_invalid(raw: bytes, label: str) -> None:
        try:
            parse_wire_json(
                raw,
                max_bytes=outer_max,
                max_depth=outer_depth,
                max_inner_report_bytes=inner_max,
                max_inner_report_depth=inner_depth,
            )
        except ValueError as exc:
            require(
                str(exc) == "request-wire-invalid",
                f"[{label}] unexpected error: {exc}",
            )
            return
        raise AssertionError(f"[{label}] expected request-wire-invalid")

    # 1. Valid outer request passes strict wire parser
    valid_bytes = jcs_dumps(base_req).encode("utf-8")
    parse_wire_json(
        valid_bytes,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )

    # 2. Exact inclusive outer byte limit (327,680 valid vs 327,681 refused)
    exact_outer_prefix = b'{"x":"'
    exact_outer_suffix = b'"}'
    pad_exact = outer_max - len(exact_outer_prefix) - len(exact_outer_suffix)
    exact_outer_bytes = exact_outer_prefix + (b"a" * pad_exact) + exact_outer_suffix
    require(len(exact_outer_bytes) == outer_max, "exact outer length construction")
    parse_wire_json(
        exact_outer_bytes,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )
    expect_wire_invalid(
        exact_outer_prefix + (b"a" * (pad_exact + 1)) + exact_outer_suffix,
        "outer-bytes-limit-plus-one",
    )

    # 3. Exact inclusive inner canonical byte limit (262,144 valid vs 262,145 refused)
    inner_exact_prefix = b'{"evidence":{"report":{"p":"'
    inner_exact_suffix = b'"}}}'
    inner_overhead = len(b'{"p":""}')
    inner_pad = inner_max - inner_overhead
    exact_inner_canon = inner_exact_prefix + (b"b" * inner_pad) + inner_exact_suffix
    require(len(exact_inner_canon) <= outer_max, "exact inner fits in outer")
    parse_wire_json(
        exact_inner_canon,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )
    expect_wire_invalid(
        inner_exact_prefix + (b"b" * (inner_pad + 1)) + inner_exact_suffix,
        "inner-canonical-bytes-limit-plus-one",
    )

    # 4. Exact inclusive inner received-span byte limit with whitespace padding
    #    (outer stays <= 327,680; inner canonical is tiny; received inner span is 262,144 vs 262,145)
    ws_overhead = len(b'{"k":1}')
    ws_exact = inner_max - ws_overhead
    recv_inner_exact = b'{"evidence":{"report":{' + (b" " * ws_exact) + b'"k":1}}}'
    require(len(recv_inner_exact) <= outer_max, "received inner exact fits in outer")
    parse_wire_json(
        recv_inner_exact,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )
    recv_inner_over = b'{"evidence":{"report":{' + (b" " * (ws_exact + 1)) + b'"k":1}}}'
    require(
        len(recv_inner_over) <= outer_max, "received inner over still fits in outer"
    )
    expect_wire_invalid(recv_inner_over, "inner-received-span-limit-plus-one")

    # 5. Outer depth 18 valid vs depth 19 refused; deep 2,000-level nesting refuses cleanly (no RecursionError)
    def make_nested(depth: int) -> dict:
        node: dict = {}
        cur = node
        for _ in range(depth - 1):
            nxt: dict = {}
            cur["a"] = nxt
            cur = nxt
        return node

    parse_wire_json(
        json.dumps(make_nested(outer_depth)).encode("utf-8"),
        max_bytes=outer_max,
        max_depth=outer_depth,
    )
    expect_wire_invalid(
        json.dumps(make_nested(outer_depth + 1)).encode("utf-8"), "outer-depth-19"
    )
    expect_wire_invalid((b"[" * 2000) + (b"]" * 2000), "deep-nesting-2000")

    # 6. Inner report depth 16 valid (outer depth 18) vs inner depth 17 refused
    wrapped_d16 = {"evidence": {"report": make_nested(inner_depth)}}
    require(
        json_nesting_depth(wrapped_d16) == outer_depth,
        "wrapped inner depth 16 must equal outer depth 18",
    )
    parse_wire_json(
        json.dumps(wrapped_d16).encode("utf-8"),
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )
    expect_wire_invalid(
        json.dumps({"evidence": {"report": make_nested(inner_depth + 1)}}).encode(
            "utf-8"
        ),
        "inner-depth-17",
    )

    # 7. Duplicate JSON keys, lone surrogates, NaN, Infinity, -Infinity, overflowing float 1e999,
    #    and JCS-domain failures (int > 2^53-1 and noncharacter U+FFFF in inner and outer objects)
    for label, payload in (
        ("duplicate-keys", b'{"a":1,"a":2}'),
        ("lone-surrogate", b'{"a":"\\uD800"}'),
        ("nan-constant", b'{"a":NaN}'),
        ("infinity-constant", b'{"a":Infinity}'),
        ("neg-infinity-constant", b'{"a":-Infinity}'),
        ("float-overflow", b'{"a":1e999}'),
        ("jcs-int-gt-2p53-inner", b'{"evidence":{"report":{"n":9007199254740993}}}'),
        ("jcs-nonchar-ffff-inner", b'{"evidence":{"report":{"s":"\\uFFFF"}}}'),
        ("jcs-nonchar-ffff-outer", b'{"tool":{"name":"\\uFFFF","version":"0.1.0"}}'),
    ):
        expect_wire_invalid(payload, label)

    # Also prove admit_request normalizes JCS-domain failures to request-wire-invalid.
    bad_outer_jcs = copy.deepcopy(base_req)
    bad_outer_jcs["tool"]["name"] = "\uffff"
    require(
        admit_request(bad_outer_jcs, {}, profile) == "request-wire-invalid",
        "admit_request must normalize outer U+FFFF JCS error to request-wire-invalid",
    )
    bad_inner_int = copy.deepcopy(base_req)
    bad_inner_int["evidence"]["report"]["n"] = 9007199254740993
    require(
        admit_request(bad_inner_int, {}, profile) == "request-wire-invalid",
        "admit_request must normalize inner >2^53-1 JCS error to request-wire-invalid",
    )

    # 8. Independent canonical-vs-received byte witnesses using 1e20 float expansion
    #    (received '1e20' is 4 bytes, JCS canonical '100000000000000000000' is 21 bytes).
    #    Inner report: received << 262,144, canonical == 262,144 (valid) vs 262,145 (refused).
    def build_expanded_array_obj(target_canon: int) -> bytes:
        # Format: {"a":[1e20,1e20,...],"p":"..."}
        # Each 1e20 adds 22 canonical bytes (21 + comma), first adds 21.
        # Reserve ~40 bytes for ,"p":"..." padding to hit exact target_canon.
        base_overhead = len('{"a":[],"p":""}')
        count = (target_canon - base_overhead - 30) // 22
        arr_raw = ",".join(["1e20"] * count)
        canon_arr_len = count * 22 - 1
        pad_len = target_canon - base_overhead - canon_arr_len
        require(pad_len >= 0, f"pad_len negative: {pad_len}")
        raw = f'{{"a":[{arr_raw}],"p":"{"x" * pad_len}"}}'.encode("utf-8")
        return raw

    inner_exp_exact_raw = (
        b'{"evidence":{"report":' + build_expanded_array_obj(inner_max) + b"}}"
    )
    inner_exp_over_raw = (
        b'{"evidence":{"report":' + build_expanded_array_obj(inner_max + 1) + b"}}"
    )
    require(
        len(inner_exp_over_raw) < inner_max,
        "expanded inner witness must stay strictly below received inner byte cap",
    )
    parsed_inner_exact = parse_wire_json(
        inner_exp_exact_raw,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )
    require(
        len(safe_jcs_bytes(parsed_inner_exact["evidence"]["report"])) == inner_max,
        "inner expanded exact canonical length mismatch",
    )
    expect_wire_invalid(inner_exp_over_raw, "inner-canonical-expanded-limit-plus-one")
    # Prove disabling canonical byte check flips inner_exp_over_raw to accepted:
    parse_wire_json(
        inner_exp_over_raw,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
        check_canonical_bytes=False,
    )

    outer_exp_exact_raw = build_expanded_array_obj(outer_max)
    outer_exp_over_raw = build_expanded_array_obj(outer_max + 1)
    require(
        len(outer_exp_over_raw) < outer_max,
        "expanded outer witness must stay strictly below received outer byte cap",
    )
    parsed_outer_exact = parse_wire_json(
        outer_exp_exact_raw,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
    )
    require(
        len(safe_jcs_bytes(parsed_outer_exact)) == outer_max,
        "outer expanded exact canonical length mismatch",
    )
    expect_wire_invalid(outer_exp_over_raw, "outer-canonical-expanded-limit-plus-one")
    # Prove disabling canonical byte check flips outer_exp_over_raw to accepted:
    parsed_outer_over = parse_wire_json(
        outer_exp_over_raw,
        max_bytes=outer_max,
        max_depth=outer_depth,
        max_inner_report_bytes=inner_max,
        max_inner_report_depth=inner_depth,
        check_canonical_bytes=False,
    )
    # And prove admit_request enforces outer canonical byte cap independently too:
    require(
        admit_request(parsed_outer_over, {}, profile) == "request-wire-invalid",
        "admit_request must reject outer canonical bytes > 327680",
    )

    # 9. Direct admit_request inner-byte boundary control (outer < 327,680; inner == 262,144 vs 262,145)
    #    using schema-conforming capabilities (each string <= 512 chars, <= 256 items) validated by goneat,
    #    plus direct admit_request deep-nesting controls (1,100 levels, no RecursionError).
    def build_valid_inner_sized_req(target_inner_bytes: int) -> dict:
        req = copy.deepcopy(base_req)
        caps: list[dict] = []
        req["evidence"]["report"]["capabilities"] = caps
        idx = 0
        # Each full capability entry adds ~1,650 bytes with 3 x 500-char fields.
        while (
            len(safe_jcs_bytes(req["evidence"]["report"])) + 2000 < target_inner_bytes
        ):
            caps.append(
                {
                    "id": f"cap-{idx:03d}",
                    "subject_ref": "host-1",
                    "provider": "p" * 500,
                    "capability": "c" * 500,
                    "status": "not-probed",
                    "reason": "r" * 500,
                    "observed_at": "2026-11-30T12:00:00Z",
                }
            )
            idx += 1
        # Add final capability and adjust provider/capability/reason (each 1..512 chars) to exact target.
        final_cap = {
            "id": f"cap-{idx:03d}",
            "subject_ref": "host-1",
            "provider": "p",
            "capability": "c",
            "status": "not-probed",
            "reason": "r",
            "observed_at": "2026-11-30T12:00:00Z",
        }
        caps.append(final_cap)
        rem = target_inner_bytes - len(safe_jcs_bytes(req["evidence"]["report"]))
        require(rem >= 0, f"target_inner_bytes overshot: {rem}")
        for field, ch in (("provider", "p"), ("capability", "c"), ("reason", "r")):
            add = min(rem, 511)
            final_cap[field] = ch * (1 + add)
            rem -= add
        if rem > 0:
            extra_cap = {
                "id": f"cap-{idx + 1:03d}",
                "subject_ref": "host-1",
                "provider": "p",
                "capability": "c",
                "status": "not-probed",
                "reason": "r",
                "observed_at": "2026-11-30T12:00:00Z",
            }
            caps.append(extra_cap)
            rem = target_inner_bytes - len(safe_jcs_bytes(req["evidence"]["report"]))
            require(rem >= 0, f"target_inner_bytes overshot on extra_cap: {rem}")
            for field, ch in (("provider", "p"), ("capability", "c"), ("reason", "r")):
                add = min(rem, 511)
                extra_cap[field] = ch * (1 + add)
                rem -= add
        require(rem == 0, f"unable to hit exact target_inner_bytes (rem={rem})")
        require(len(caps) <= 256, f"too many capabilities: {len(caps)}")
        require(
            len(safe_jcs_bytes(req["evidence"]["report"])) == target_inner_bytes,
            "direct inner byte fixture length mismatch",
        )
        req["evidence"]["report_digest"] = jcs_digest(req["evidence"]["report"])
        return req

    base_valid_ctx = {
        "now": "2026-11-30T12:01:00Z",
        "expected_audience": base_req["audience"],
        "expected_issuer": base_req["fresh_value"]["issuer"],
        "issued_fresh_values": [
            {
                "fresh_value": base_req["fresh_value"],
                "audience": base_req["audience"],
            }
        ],
        "replay_status": "claimed",
        "accepted_suites": [],
        "accepted_key_representations": [],
        "verifier_state": "none",
        "profile_methods": {
            f"{base_req['evidence']['report']['evidence'][0]['format_profile']['id']}@"
            f"{base_req['evidence']['report']['evidence'][0]['format_profile']['revision']}": "os-observation",
        },
    }
    direct_inner_exact = build_valid_inner_sized_req(inner_max)
    direct_inner_over = build_valid_inner_sized_req(inner_max + 1)
    require(
        len(safe_jcs_bytes(direct_inner_over)) <= outer_max,
        "direct inner_over fixture must stay within outer 320 KiB cap",
    )
    # Validate both generated fixtures against BOTH request.schema.json and report.schema.json via goneat.
    boundary_schema_verdicts = run_goneat_suite(
        [
            (
                "direct-exact-outer",
                IER_DIR / "request.schema.json",
                json.dumps(direct_inner_exact),
            ),
            (
                "direct-exact-inner",
                IE_SCHEMA,
                json.dumps(direct_inner_exact["evidence"]["report"]),
            ),
            (
                "direct-over-outer",
                IER_DIR / "request.schema.json",
                json.dumps(direct_inner_over),
            ),
            (
                "direct-over-inner",
                IE_SCHEMA,
                json.dumps(direct_inner_over["evidence"]["report"]),
            ),
        ]
    )
    for bkey, bval in boundary_schema_verdicts.items():
        require(bval is True, f"generated boundary fixture {bkey} failed schema check")

    require(
        admit_request(
            direct_inner_exact,
            base_valid_ctx,
            profile,
            outer_schema_valid=boundary_schema_verdicts["direct-exact-outer"],
            inner_schema_valid=boundary_schema_verdicts["direct-exact-inner"],
        )
        == "admit",
        "direct admit_request must admit exact 262,144-byte schema-valid inner report",
    )
    require(
        admit_request(
            direct_inner_over,
            base_valid_ctx,
            profile,
            outer_schema_valid=boundary_schema_verdicts["direct-over-outer"],
            inner_schema_valid=boundary_schema_verdicts["direct-over-inner"],
        )
        == "request-wire-invalid",
        "direct admit_request must reject 262,145-byte inner report even when outer <= 327,680",
    )
    require(
        admit_request(
            direct_inner_over,
            base_valid_ctx,
            profile,
            outer_schema_valid=boundary_schema_verdicts["direct-over-outer"],
            inner_schema_valid=boundary_schema_verdicts["direct-over-inner"],
            disable_gate="inner-byte-cap",
        )
        == "admit",
        "disabling inner-byte-cap must flip direct_inner_over from request-wire-invalid to admit",
    )

    deep_1100: dict = {}
    cur_deep = deep_1100
    for _ in range(1100):
        nxt_deep: dict = {}
        cur_deep["d"] = nxt_deep
        cur_deep = nxt_deep
    deep_inner_req = copy.deepcopy(base_req)
    deep_inner_req["evidence"]["report"] = deep_1100
    require(
        admit_request(
            deep_inner_req,
            base_valid_ctx,
            profile,
            outer_schema_valid=False,
            inner_schema_valid=False,
        )
        == "request-wire-invalid",
        "direct admit_request must return request-wire-invalid (no RecursionError) on 1,100-level inner nesting",
    )
    deep_outer_req = copy.deepcopy(base_req)
    deep_outer_req["extra_deep"] = deep_1100
    require(
        admit_request(
            deep_outer_req,
            base_valid_ctx,
            profile,
            outer_schema_valid=False,
            inner_schema_valid=True,
        )
        == "request-wire-invalid",
        "direct admit_request must return request-wire-invalid (no RecursionError) on 1,100-level outer nesting",
    )


def check_profile_id_grammar_controls() -> None:
    """Verify NUL and non-ASCII profile IDs are refused in public_key_digest framing."""
    for bad_id in ("a\x00b", "urn:example:café:v0", "urn:example:with space:v0", ""):
        try:
            compute_public_key_digest(bad_id, b"\x01" * 32)
        except ValueError as exc:
            require(
                str(exc) == "request-shape-invalid",
                f"unexpected error for bad profile id {bad_id!r}: {exc}",
            )
            continue
        raise AssertionError(f"expected bad profile id {bad_id!r} to be refused")


def check_stateful_replay_commit(profile: dict, base_req: dict) -> None:
    """Verify atomic replay commit point: invalid attempts do not burn challenges,
    expiry is re-checked at commit, duplicate request_id does not burn fresh_value,
    and concurrent duplicate submissions admit at most once."""
    base_ctx = {
        "now": "2026-11-30T12:01:00Z",
        "expected_audience": base_req["audience"],
        "expected_issuer": base_req["fresh_value"]["issuer"],
        "issued_fresh_values": [
            {
                "fresh_value": base_req["fresh_value"],
                "audience": base_req["audience"],
            }
        ],
        "accepted_suites": [],
        "accepted_key_representations": [],
        "verifier_state": "none",
        "profile_methods": {
            f"{base_req['evidence']['report']['evidence'][0]['format_profile']['id']}@"
            f"{base_req['evidence']['report']['evidence'][0]['format_profile']['revision']}": "os-observation",
        },
    }

    # 1. Rejected-then-corrected submission: invalid attempt must NOT spend challenge or request_id.
    store = InMemoryReplayStore()
    bad_req = copy.deepcopy(base_req)
    bad_req["evidence"]["report_digest"] = "sha256:" + "0" * 64
    require(
        admit_request(bad_req, base_ctx, profile, replay_store=store)
        == "request-evidence-digest-mismatch",
        "invalid attempt must be refused",
    )
    require(
        admit_request(base_req, base_ctx, profile, replay_store=store) == "admit",
        "corrected submission after rejected attempt must still be admitted",
    )
    require(
        admit_request(base_req, base_ctx, profile, replay_store=store)
        == "request-fresh-value-replayed",
        "second submission after admission must be refused as replayed",
    )

    # 2. Expiry re-check at atomic commit time: elapsed challenge refuses without burning keys.
    exp_store = InMemoryReplayStore()
    exp_ctx = copy.deepcopy(base_ctx)
    exp_ctx["now"] = "2026-11-30T12:04:59Z"
    require(
        admit_request(
            base_req,
            exp_ctx,
            profile,
            replay_store=exp_store,
            commit_now="2026-11-30T12:05:00Z",
        )
        == "request-fresh-value-expired",
        "commit-time expiry boundary must refuse as request-fresh-value-expired",
    )
    require(
        admit_request(
            base_req,
            exp_ctx,
            profile,
            replay_store=exp_store,
            commit_now="2026-11-30T12:04:59Z",
        )
        == "admit",
        "commit-time expiry refusal must not consume challenge or request_id",
    )

    # 3. Atomic commit rollback: colliding request_id must NOT consume a fresh nonce.
    atom_store = InMemoryReplayStore()
    req_a = copy.deepcopy(base_req)
    req_b = copy.deepcopy(base_req)
    req_b["fresh_value"]["value"] = (
        base64.urlsafe_b64encode(b"\x02" * 16).decode("ascii").rstrip("=")
    )
    atom_ctx = copy.deepcopy(base_ctx)
    atom_ctx["issued_fresh_values"].append(
        {"fresh_value": req_b["fresh_value"], "audience": req_b["audience"]}
    )
    require(
        admit_request(req_a, atom_ctx, profile, replay_store=atom_store) == "admit",
        "req_a must admit",
    )
    require(
        admit_request(req_b, atom_ctx, profile, replay_store=atom_store)
        == "request-id-replayed",
        "req_b sharing request_id with req_a must refuse as request-id-replayed",
    )
    req_b_new_id = copy.deepcopy(req_b)
    req_b_new_id["request_id"] = "req-obs-fresh-id-2"
    require(
        admit_request(req_b_new_id, atom_ctx, profile, replay_store=atom_store)
        == "admit",
        "failed request-id-replayed commit must not have consumed req_b fresh_value",
    )

    # 4. Concurrent duplicate submission: N=16 simultaneous threads -> exactly 1 admit.
    conc_store = InMemoryReplayStore()
    workers = 16
    barrier = threading.Barrier(workers)

    def _submit(_idx: int) -> str:
        barrier.wait()
        return admit_request(base_req, base_ctx, profile, replay_store=conc_store)

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        verdicts = list(pool.map(_submit, range(workers)))
    require(
        verdicts.count("admit") == 1
        and verdicts.count("request-fresh-value-replayed") == workers - 1,
        f"concurrent duplicate submission must admit exactly once, got {verdicts!r}",
    )


def check_provenance_dag_controls(profile: dict, base_req: dict) -> None:
    """Verify provenance DAG cycle detection and shared 32-retrieval budget."""
    base_ctx = {
        "now": "2026-11-30T12:01:00Z",
        "expected_audience": base_req["audience"],
        "expected_issuer": base_req["fresh_value"]["issuer"],
        "issued_fresh_values": [
            {
                "fresh_value": base_req["fresh_value"],
                "audience": base_req["audience"],
            }
        ],
        "replay_status": "claimed",
        "accepted_suites": [],
        "accepted_key_representations": [],
        "verifier_state": "none",
        "profile_methods": {
            f"{base_req['evidence']['report']['evidence'][0]['format_profile']['id']}@"
            f"{base_req['evidence']['report']['evidence'][0]['format_profile']['revision']}": "os-observation",
        },
    }

    # 1. Self-referential / cycle refusal (independent of depth budget).
    cyc_req = copy.deepcopy(base_req)
    cyc_rep = cyc_req["evidence"]["report"]
    cyc_rep["report_id"] = "rep-cycle-root"
    cyc_rep["input_reports"] = [
        {"id": "in-cyc", "report_id": "rep-cycle-root", "digest": "sha256:" + "0" * 64}
    ]
    cyc_req["evidence"]["report_id"] = "rep-cycle-root"
    cyc_req["evidence"]["report_digest"] = jcs_digest(cyc_rep)
    cyc_ctx = copy.deepcopy(base_ctx)
    cyc_ctx["input_reports"] = {"rep-cycle-root": cyc_rep}
    require(
        admit_request(cyc_req, cyc_ctx, profile) == "request-evidence-invalid",
        "provenance cycle must be refused as request-evidence-invalid",
    )

    # 2. Shared retrieval budget: 32 distinct valid inputs admit, 33 refuse.
    def _build_fanout(count: int) -> tuple[dict, dict]:
        req = copy.deepcopy(base_req)
        rep = req["evidence"]["report"]
        rep["report_id"] = f"rep-fanout-root-{count}"
        rep["input_reports"] = []
        imap: dict[str, dict] = {}
        for i in range(count):
            leaf = copy.deepcopy(base_req["evidence"]["report"])
            leaf["report_id"] = f"rep-leaf-{i:02d}"
            leaf["created_at"] = "2026-11-30T11:59:00Z"
            leaf["evidence"][0]["collected_at"] = "2026-11-30T11:58:00Z"
            imap[leaf["report_id"]] = leaf
            rep["input_reports"].append(
                {
                    "id": f"in-{i:02d}",
                    "report_id": leaf["report_id"],
                    "digest": jcs_digest(leaf),
                }
            )
        req["evidence"]["report_id"] = rep["report_id"]
        req["evidence"]["report_digest"] = jcs_digest(rep)
        ctx = copy.deepcopy(base_ctx)
        ctx["input_reports"] = imap
        return req, ctx

    req_32, ctx_32 = _build_fanout(32)
    valid_32 = {rid: True for rid in ctx_32["input_reports"]}
    require(
        admit_request(req_32, ctx_32, profile, input_schema_valid=valid_32) == "admit",
        "exact 32-retrieval provenance fanout must admit",
    )
    req_33, ctx_33 = _build_fanout(33)
    valid_33 = {rid: True for rid in ctx_33["input_reports"]}
    require(
        admit_request(req_33, ctx_33, profile, input_schema_valid=valid_33)
        == "request-evidence-invalid",
        "33-retrieval provenance fanout (> max 32) must refuse as request-evidence-invalid",
    )

    # 3. Source wire/schema intake failure propagation BEFORE replay commit (fail-closed).
    intake_store = InMemoryReplayStore()
    req_1, ctx_1 = _build_fanout(1)
    # 3a. Missing input_schema_valid map (omitted verdicts) MUST fail closed before replay commit.
    require(
        admit_request(req_1, ctx_1, profile, replay_store=intake_store)
        == "request-evidence-invalid",
        "omitted input_schema_valid map must fail closed as request-evidence-invalid",
    )
    # 3b. Partial input_schema_valid map (1 of 2 sources verified) MUST fail closed before replay commit.
    req_2, ctx_2 = _build_fanout(2)
    require(
        admit_request(
            req_2,
            ctx_2,
            profile,
            input_schema_valid={"rep-leaf-00": True},
            replay_store=intake_store,
        )
        == "request-evidence-invalid",
        "partial input_schema_valid map missing second source must fail closed as request-evidence-invalid",
    )
    # 3c. Explicit False source schema verdict -> request-evidence-invalid without consuming replay keys.
    require(
        admit_request(
            req_1,
            ctx_1,
            profile,
            input_schema_valid={"rep-leaf-00": False},
            replay_store=intake_store,
        )
        == "request-evidence-invalid",
        "schema-invalid source input_report must propagate to request-evidence-invalid",
    )
    # 3d. Complete, schema-admitted, digest-matching raw source with ONE duplicate member:
    #     strict parser rejects without burning replay keys; permissive json.loads flips to admit.
    leaf_obj = ctx_1["input_reports"]["rep-leaf-00"]
    leaf_jcs = jcs_dumps(leaf_obj)
    require(leaf_jcs.startswith("{"), "expected JSON object")
    dup_leaf_bytes = ('{"report_id":"rep-leaf-00",' + leaf_jcs[1:]).encode("utf-8")
    ctx_dup = copy.deepcopy(ctx_1)
    ctx_dup["input_reports"] = {"rep-leaf-00": dup_leaf_bytes}
    require(
        admit_request(
            req_1,
            ctx_dup,
            profile,
            input_schema_valid={"rep-leaf-00": True},
            replay_store=intake_store,
        )
        == "request-evidence-invalid",
        "wire-invalid raw source input_report (duplicate key) must propagate to request-evidence-invalid",
    )
    # Mutation proof: disabling strict duplicate-key detection flips the exact same fixture to admit.
    require(
        admit_request(
            req_1,
            ctx_dup,
            profile,
            input_schema_valid={"rep-leaf-00": True},
            replay_store=InMemoryReplayStore(),
            disable_gate="input-wire-strict",
        )
        == "admit",
        "mutation check failed: disabling strict input wire parser did not flip duplicate-key source to admit",
    )
    # 3e. Valid source intake afterwards still admits (proving none of 3a-3d burned replay keys).
    require(
        admit_request(
            req_1,
            ctx_1,
            profile,
            input_schema_valid={"rep-leaf-00": True},
            replay_store=intake_store,
        )
        == "admit",
        "failed source intake must not consume fresh_value or request_id before replay commit",
    )


def main() -> int:
    profile_path = IER_DIR / "profile.json"
    schema_path = IER_DIR / "request.schema.json"
    readme_path = IER_DIR / "README.md"
    standard_path = ROOT / "docs/standards/identity-evidence-request-contract.md"
    vectors_path = IER_DIR / "vectors.json"

    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    synthetic_selected_profile = copy.deepcopy(profile)
    synthetic_selected_profile["crypto_profile_status"] = "selected"
    vectors = json.loads(vectors_path.read_text(encoding="utf-8"))

    # 1. Verify pinned sha256 digests in profile.json (normative standard + directory README + schema)
    spec_target = (IER_DIR / profile["specification"]["path"]).resolve()
    require(
        spec_target == standard_path.resolve(),
        f"profile.json specification.path must resolve to {standard_path}, got {spec_target}",
    )
    require(
        profile["specification"]["revision"] == file_sha256(standard_path),
        "profile.json specification.revision does not match docs/standards/identity-evidence-request-contract.md sha256",
    )
    readme_target = (IER_DIR / profile["directory_readme"]["path"]).resolve()
    require(
        readme_target == readme_path.resolve(),
        f"profile.json directory_readme.path must resolve to {readme_path}, got {readme_target}",
    )
    require(
        profile["directory_readme"]["revision"] == file_sha256(readme_path),
        "profile.json directory_readme.revision does not match README.md sha256",
    )
    require(
        profile["request_schema"]["revision"] == file_sha256(schema_path),
        "profile.json request_schema.revision does not match request.schema.json sha256",
    )
    require(
        profile["crypto_profile_status"] == "not-selected",
        "expected profile.json crypto_profile_status == 'not-selected'",
    )
    require(
        profile["limits"] == NORMATIVE_LIMITS,
        f"profile.json limits drift: got {profile['limits']!r}, want {NORMATIVE_LIMITS!r}",
    )
    require(
        profile["max_fresh_value_seconds"] == NORMATIVE_MAX_FRESH_VALUE_SECONDS
        and profile["max_future_skew_seconds"] == NORMATIVE_MAX_FUTURE_SKEW_SECONDS,
        "profile.json freshness/skew constants drifted from normative contract values",
    )

    # 2. Verify derivation vectors & profile-id grammar controls
    dv = vectors["derivation_vectors"]
    pk_vec = dv["public_key_digest"]
    got_pk = compute_public_key_digest(
        pk_vec["representation_profile_id"],
        bytes.fromhex(pk_vec["canonical_pubkey_hex"]),
    )
    require(got_pk == pk_vec["expected_digest"], "public_key_digest vector mismatch")
    require(
        got_pk != pk_vec["forbidden_bare_sha256"],
        "domain-separated public_key_digest must differ from bare sha256(pubkey)",
    )
    check_profile_id_grammar_controls()

    tr_vec = dv["present_request_transcript"]
    present_ex = json.loads(
        (IER_DIR / tr_vec["request_example"]).read_text(encoding="utf-8")
    )
    require(
        jcs_digest(unsigned_request_core(present_ex))
        == tr_vec["expected_request_digest"],
        "present request_digest mismatch",
    )
    got_tr_jcs = jcs_dumps(build_transcript(present_ex))
    require(got_tr_jcs == tr_vec["expected_transcript_jcs"], "transcript JCS mismatch")
    require(
        sha256_prefixed(got_tr_jcs.encode("utf-8"))
        == tr_vec["expected_transcript_digest"],
        "transcript_digest mismatch",
    )

    # 3. Validate request.schema.json AND inner report.schema.json for ALL examples AND ALL vectors via goneat
    suite_items: list[tuple[str, pathlib.Path, str]] = []
    expected_valid: dict[str, bool] = {}

    for ex_path in sorted((IER_DIR / "examples").glob("*.json")):
        raw_ex = ex_path.read_text(encoding="utf-8")
        ex_id = f"ex:{ex_path.name}"
        suite_items.append((ex_id, schema_path, raw_ex))
        expected_valid[ex_id] = True

        ex_doc = json.loads(raw_ex)
        rep_id = f"ex-report:{ex_path.name}"
        suite_items.append(
            (rep_id, IE_SCHEMA, json.dumps(ex_doc["evidence"]["report"]))
        )
        expected_valid[rep_id] = True

    for vec in vectors["admission_vectors"]:
        vid = f"vec:{vec['id']}"
        suite_items.append((vid, schema_path, json.dumps(vec["request"])))
        expected_valid[vid] = bool(vec["schema_valid"])

        vrep_id = f"vec-report:{vec['id']}"
        suite_items.append(
            (vrep_id, IE_SCHEMA, json.dumps(vec["request"]["evidence"]["report"]))
        )
        expected_valid[vrep_id] = bool(vec["inner_schema_valid"])

        in_expected = vec.get("input_schema_valid", {})
        for in_rid, in_rep in sorted(vec["context"].get("input_reports", {}).items()):
            in_id = f"vec-input:{vec['id']}:{in_rid}"
            suite_items.append((in_id, IE_SCHEMA, json.dumps(in_rep)))
            expected_valid[in_id] = bool(in_expected.get(in_rid, True))

    got_valid = run_goneat_suite(suite_items)
    for entry_id, want in expected_valid.items():
        require(
            got_valid[entry_id] is want,
            f"schema validation mismatch for {entry_id}: want {want}, got {got_valid[entry_id]}",
        )

    # 4. Run all admission vectors + strict EPR-0002 reject-to-admit mutation witnesses
    known_codes = set(profile["refusal_codes"])
    tested_gates: set[str] = set()
    for vec in vectors["admission_vectors"]:
        want = vec["expected"]
        if want != "admit":
            require(
                want in known_codes,
                f"undeclared refusal code {want!r} in {vec['id']}",
            )
        active_profile = (
            synthetic_selected_profile
            if vec.get("use_synthetic_selected_profile")
            else profile
        )
        outer_ok = got_valid[f"vec:{vec['id']}"]
        inner_ok = got_valid[f"vec-report:{vec['id']}"]
        vec_input_ok = {
            in_rid: got_valid[f"vec-input:{vec['id']}:{in_rid}"]
            for in_rid in vec["context"].get("input_reports", {})
        }
        got = admit_request(
            vec["request"],
            vec["context"],
            active_profile,
            outer_schema_valid=outer_ok,
            inner_schema_valid=inner_ok,
            input_schema_valid=vec_input_ok,
        )
        require(
            got == want,
            f"vector {vec['id']}: want {want!r}, got {got!r}",
        )
        if vec.get("mutation_expect_admit"):
            require(
                want != "admit",
                f"mutation witness {vec['id']} must have a non-admit baseline refusal",
            )
            # Isolate semantic observation-only subguards from report.schema.json's
            # evaluator/assessments co-occurrence rule, and isolate schema-invalid
            # semantic gates (fresh-value-present, bindings, closed-schema-tool) from
            # the outer-request-schema gate during mutation testing.
            mut_inner_ok = (
                True
                if vec["gate"]
                in ("observation-only-evaluator", "observation-only-assessments")
                else inner_ok
            )
            mut_outer_ok = (
                True
                if vec["gate"]
                in ("fresh-value-present", "bindings", "closed-schema-tool")
                else outer_ok
            )
            mutated = admit_request(
                vec["request"],
                vec["context"],
                active_profile,
                outer_schema_valid=mut_outer_ok,
                inner_schema_valid=mut_inner_ok,
                disable_gate=vec["gate"],
            )
            require(
                mutated == "admit",
                f"EPR-0002 mutation witness failed for {vec['id']} (gate={vec['gate']}): "
                f"expected 'admit' when gate disabled, got {mutated!r}",
            )
            tested_gates.add(vec["gate"])

    require(
        tested_gates == REQUIRED_MUTATION_GATES,
        f"EPR-0002 required gate inventory mismatch: "
        f"missing={sorted(REQUIRED_MUTATION_GATES - tested_gates)}, "
        f"extra={sorted(tested_gates - REQUIRED_MUTATION_GATES)}",
    )

    # 5. Wire boundary & stateful atomic replay-commit controls
    ex_obs = json.loads(
        (IER_DIR / "examples/observed-host-deferred-key.json").read_text(
            encoding="utf-8"
        )
    )
    check_wire_boundaries(profile, ex_obs)
    check_stateful_replay_commit(profile, ex_obs)
    check_provenance_dag_controls(profile, ex_obs)

    print(
        f"[ok] identity-evidence-request/v0 controls passed "
        f"(3 examples, {len(vectors['admission_vectors'])} admission vectors, "
        f"{len(tested_gates)} strict EPR-0002 reject->admit mutation gates, "
        f"stateful atomic replay commit, provenance DAG, wire & grammar boundaries verified)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

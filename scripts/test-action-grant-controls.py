#!/usr/bin/env python3
"""Offline schema, RFC 8785 canonical-digest, and semantic controls for approval-decision/v0 and action-grant/v0.

Invocation set (PDR-0006): Python 3 stdlib and goneat JSON Schema validation.
No network requests or instance-selected executable/schema paths are used.
"""

import base64
import copy
import datetime as dt
import hashlib
import json
import math
import pathlib
import re
import subprocess
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
AD_BASE = ROOT / "schemas/approval-decision/v0"
AG_BASE = ROOT / "schemas/action-grant/v0"
SIGNER_REGISTRY_PATH = ROOT / "config/approval-decision/signer-profiles.json"
AD_STANDARD = ROOT / "docs/standards/approval-decision-contract.md"
AG_STANDARD = ROOT / "docs/standards/action-grant-contract.md"

DEFAULT_EXCEPTION_MAX_LIFETIME_SECONDS = (
    30 * 86400
)  # 2592000s (draft ceiling pending secrev)
MAX_POLICY_GRANT_LIFETIME_SECONDS = 365 * 86400
MAX_IJSON_SAFE_INT = (1 << 53) - 1
_UTC_RE = re.compile(
    r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z\Z"
)

DESTRUCTIVE_DEFAULT_PAIRS = frozenset(
    {
        ("single_use", "pre_authorized"),
        ("single_use", "confirm_each"),
        ("expires", "confirm_each"),
    }
)
DESTRUCTIVE_FLOOR_TUPLES = [
    {
        "key_custody": "hardware-backed",
        "user_presence": "verified",
        "user_verification": "unestablished",
    },
    {
        "key_custody": "hardware-backed",
        "user_presence": "verified",
        "user_verification": "verified",
    },
]


class Refusal(Exception):
    pass


def require(cond, reason):
    if not cond:
        raise Refusal(reason)


def _check_decoded_json(obj, max_depth=256):
    stack = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        require(depth <= max_depth, "non_canonical_payload")
        if isinstance(cur, str):
            for ch in cur:
                require(not (0xD800 <= ord(ch) <= 0xDFFF), "non_canonical_payload")
        elif isinstance(cur, bool):
            continue
        elif isinstance(cur, int):
            require(
                -MAX_IJSON_SAFE_INT <= cur <= MAX_IJSON_SAFE_INT,
                "non_canonical_payload",
            )
        elif isinstance(cur, float):
            require(
                math.isfinite(cur) and not (cur == 0.0 and math.copysign(1.0, cur) < 0),
                "non_canonical_payload",
            )
            require(False, "non_canonical_payload")
        elif isinstance(cur, dict):
            for k, v in cur.items():
                stack.append((k, depth + 1))
                stack.append((v, depth + 1))
        elif isinstance(cur, list):
            for item in cur:
                stack.append((item, depth + 1))


def strict_load(raw: bytes):
    def pairs(items):
        keys = [k for k, _ in items]
        require(len(keys) == len(set(keys)), "non_canonical_payload")
        return dict(items)

    def reject_const(_val):
        raise Refusal("non_canonical_payload")

    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=reject_const,
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refusal("non_canonical_payload")
    _check_decoded_json(parsed)
    return parsed


def jcs_canonical(obj) -> bytes:
    """RFC 8785 JCS canonical serializer (UTF-16 code-unit key order, strict integers/strings)."""
    _check_decoded_json(obj)
    if obj is None:
        return b"null"
    if isinstance(obj, bool):
        return b"true" if obj else b"false"
    if isinstance(obj, int):
        return str(obj).encode("ascii")
    if isinstance(obj, str):
        return json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if isinstance(obj, list):
        return b"[" + b",".join(jcs_canonical(v) for v in obj) + b"]"
    if isinstance(obj, dict):
        items = sorted(obj.items(), key=lambda kv: kv[0].encode("utf-16-be"))
        parts = [
            json.dumps(k, ensure_ascii=False).encode("utf-8") + b":" + jcs_canonical(v)
            for k, v in items
        ]
        return b"{" + b",".join(parts) + b"}"
    raise Refusal("non_canonical_payload")


def sha256_ref(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def domain_digest(domain: str, obj) -> str:
    return sha256_ref((domain + "\n").encode("utf-8") + jcs_canonical(obj))


def parse_utc(value: str, reason: str) -> dt.datetime:
    require(isinstance(value, str) and _UTC_RE.fullmatch(value) is not None, reason)
    try:
        return dt.datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise Refusal(reason)


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def sign_sk_ssh(
    digest: str, ns: str, key_id: str, flags_parsed: bool, up: bool, uv: bool
) -> str:
    msg = (
        f"sk-ssh|{digest}|{ns}|{key_id}|{int(flags_parsed)}|{int(up)}|{int(uv)}".encode(
            "utf-8"
        )
    )
    return base64.b64encode(hashlib.sha256(msg).digest()).decode("ascii")


def sign_webauthn(auth_data: bytes, client_data: bytes, cred_id: str) -> str:
    msg = (
        b"webauthn|"
        + auth_data
        + hashlib.sha256(client_data).digest()
        + b"|"
        + cred_id.encode("utf-8")
    )
    return base64.b64encode(hashlib.sha256(msg).digest()).decode("ascii")


def sign_machine(digest: str, key_id: str) -> str:
    msg = f"machine-ed25519|{digest}|{key_id}".encode("utf-8")
    return base64.b64encode(hashlib.sha256(msg).digest()).decode("ascii")


def compute_request_fingerprint(request: dict) -> str:
    proj = {
        "audience": request["audience"],
        "challenge": request["challenge"],
        "expires_at": request["expires_at"],
        "intended_approver": request["intended_approver"],
        "issued_at": request["issued_at"],
        "purpose": request["purpose"],
        "request_id": request["request_id"],
        "subject": request["subject"],
    }
    if "policy_ref" in request:
        proj["policy_ref"] = request["policy_ref"]
    return domain_digest("3leaps.approval-request.v0", proj)


def compute_review_subject_digest(companion: dict) -> str:
    proj = {
        "base_commit": companion["base_commit"],
        "claim_scope": companion["claim_scope"],
        "disposition": companion["disposition"],
        "evidence_digest": companion["evidence_digest"],
        "gate": companion["gate"],
        "head_commit": companion["head_commit"],
        "participant": companion["participant"],
        "repository_id": companion["repository_id"],
        "review_id": companion["review_id"],
        "round": companion["round"],
        "seat": companion["seat"],
        "tree_digest": companion["tree_digest"],
    }
    return domain_digest("3leaps.review-disposition.v0", proj)


def shape_file(schema_path: pathlib.Path, data_path: pathlib.Path) -> bool:
    res = subprocess.run(
        [
            "goneat",
            "validate",
            "data",
            "--schema-file",
            str(schema_path),
            "--data",
            str(data_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return res.returncode == 0


def load_signer_registry():
    raw = SIGNER_REGISTRY_PATH.read_bytes()
    reg = strict_load(raw)
    return reg, sha256_ref(raw), {p["profile_id"]: p for p in reg["profiles"]}


def verify_proof(
    domain: str,
    signed_obj: dict,
    signer_profile_pin: dict,
    proof: dict,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_keys: set | None = None,
    expected_origin: str = "https://approvals.example.invalid",
    expected_rp_id: str = "approvals.example.invalid",
    raw_signed_bytes: bytes | None = None,
):
    """Verify canonical bytes, signer profile, enrollment/revocation, authenticated proof binding, and assurance."""
    if raw_signed_bytes is not None:
        strict_load(raw_signed_bytes)
        require(raw_signed_bytes == jcs_canonical(signed_obj), "non_canonical_payload")

    pid = signer_profile_pin["id"]
    require(
        pid in profiles
        and profiles[pid]["status"] == "active"
        and signer_profile_pin["digest"] == registry_digest,
        "unknown_signer_profile",
    )
    profile = profiles[pid]
    require(proof["kind"] == profile["proof_kind"], "unknown_signer_profile")

    expected_digest = domain_digest(domain, signed_obj)
    key_id = proof.get("key_id") or proof.get("credential_id")
    require(key_id not in renderer_keys, "renderer_unauthorized")
    require(key_id not in (revoked_keys or set()), "grant_revoked")
    require(key_id in enrolled_keys, "wrong_principal")
    enrollment = enrolled_keys[key_id]

    if proof["kind"] == "sk_ssh":
        up_flag = bool(proof.get("user_present_flag", False))
        uv_flag = bool(proof.get("user_verified_flag", False))
        expected_sig = sign_sk_ssh(
            expected_digest,
            proof["namespace"],
            key_id,
            proof["flags_parsed"],
            up_flag,
            uv_flag,
        )
        require(proof["signature_b64"] == expected_sig, "wrong_principal")
        if proof["flags_parsed"]:
            up = "verified" if up_flag else "unestablished"
            uv = "verified" if uv_flag else "unestablished"
        else:
            up = "unestablished"
            uv = "unestablished"
        tuple_obs = {
            "key_custody": enrollment["key_custody"],
            "user_presence": up,
            "user_verification": uv,
        }
    elif proof["kind"] == "webauthn":
        try:
            client_raw = base64.b64decode(proof["client_data_json_b64"])
            auth_raw = base64.b64decode(proof["authenticator_data_b64"])
            client = strict_load(client_raw)
        except Exception:
            raise Refusal("webauthn_binding_mismatch")
        expected_challenge = b64u(bytes.fromhex(expected_digest.split(":")[1]))
        require(
            client.get("type") == "webauthn.get"
            and client.get("challenge") == expected_challenge
            and client.get("origin") == expected_origin
            and proof["origin"] == expected_origin
            and proof["rp_id"] == expected_rp_id
            and len(auth_raw) >= 37
            and auth_raw[:32]
            == hashlib.sha256(expected_rp_id.encode("utf-8")).digest(),
            "webauthn_binding_mismatch",
        )
        expected_sig = sign_webauthn(auth_raw, client_raw, key_id)
        require(proof["signature_b64"] == expected_sig, "webauthn_binding_mismatch")
        flags = auth_raw[32]
        up = "verified" if (flags & 0x01) else "unestablished"
        uv = "verified" if (flags & 0x04) else "unestablished"
        tuple_obs = {
            "key_custody": enrollment["key_custody"],
            "user_presence": up,
            "user_verification": uv,
        }
    elif proof["kind"] == "machine_ed25519":
        expected_sig = sign_machine(expected_digest, key_id)
        require(proof["signature_b64"] == expected_sig, "wrong_principal")
        tuple_obs = {
            "key_custody": enrollment["key_custody"],
            "user_presence": "not-applicable",
            "user_verification": "not-applicable",
        }
    else:
        raise Refusal("unknown_signer_profile")

    return enrollment["principal"], tuple_obs, expected_digest


def verify_decision(
    decision: dict,
    expected_audience: str,
    now_iso: str,
    acceptable_tuples: list,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_keys: set | None = None,
    consumed_decisions: set | None = None,
    raw_intent_bytes: bytes | None = None,
    require_allow: bool = False,
    expected_request: dict | None = None,
    expected_kind: str | None = None,
):
    intent = decision["intent"]
    require(decision["decision_id"] == intent["decision_id"], "wrong_principal")
    require(intent["audience"] == expected_audience, "audience_mismatch")
    if expected_kind is not None:
        require(intent["decision_kind"] == expected_kind, "wrong_principal")
    if require_allow:
        require(intent["outcome"] == "allow", "approval_missing")
    now = parse_utc(now_iso, "decision_expired")
    issued = parse_utc(intent["issued_at"], "decision_expired")
    expires = parse_utc(intent["expires_at"], "decision_expired")
    require(issued < expires and issued <= now < expires, "decision_expired")

    if expected_request is not None:
        recomputed_fp = compute_request_fingerprint(expected_request)
        require(
            intent["request_id"] == expected_request["request_id"]
            and intent["request_fingerprint"] == recomputed_fp
            and intent["challenge"] == expected_request["challenge"]
            and intent["subject"] == expected_request["subject"]
            and intent["intended_approver"] == expected_request["intended_approver"]
            and intent.get("policy_ref") == expected_request.get("policy_ref"),
            "stale_plan",
        )

    principal, obs_tuple, signed_digest = verify_proof(
        decision["domain"],
        intent,
        decision["signer_profile"],
        decision["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=revoked_keys,
        raw_signed_bytes=raw_intent_bytes,
    )
    if consumed_decisions is not None:
        require(signed_digest not in consumed_decisions, "approval_replayed")
    require(principal == intent["intended_approver"], "wrong_principal")
    require(obs_tuple in acceptable_tuples, "assurance_insufficient")
    return principal, obs_tuple, signed_digest


def verify_review_companion(
    companion: dict,
    decision_bytes: bytes,
    countersig_bytes: bytes | None,
    now_iso: str,
    seat_tuples: list,
    human_tuples: list,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
):
    expected_subj_digest = compute_review_subject_digest(companion)
    require(
        sha256_ref(decision_bytes) == companion["decision_ref"]["digest"], "stale_plan"
    )
    dec = strict_load(decision_bytes)
    require(dec["decision_id"] == companion["decision_ref"]["id"], "stale_plan")
    require(
        dec["intent"]["subject"]["subject_digest"] == expected_subj_digest, "stale_plan"
    )
    seat_actor, _, _ = verify_decision(
        dec,
        "review-journal-service",
        now_iso,
        seat_tuples,
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        require_allow=True,
        expected_kind="review_disposition",
    )
    require(seat_actor == companion["participant"], "wrong_principal")

    if countersig_bytes is not None:
        cref = companion["countersignature_refs"][0]
        require(sha256_ref(countersig_bytes) == cref["digest"], "stale_plan")
        cdec = strict_load(countersig_bytes)
        require(cdec["decision_id"] == cref["id"], "stale_plan")
        require(
            cdec["intent"]["subject"]["subject_digest"] == expected_subj_digest,
            "stale_plan",
        )
        human_actor, _, _ = verify_decision(
            cdec,
            "review-journal-service",
            now_iso,
            human_tuples,
            registry_digest,
            profiles,
            enrolled_keys,
            renderer_keys,
            require_allow=True,
            expected_kind="review_countersignature",
        )
        require(
            human_actor["kind"] == "human" and human_actor != seat_actor,
            "wrong_principal",
        )


def verify_exception(
    exc: dict,
    exc_raw_bytes: bytes | None,
    grant_payload: dict,
    trusted_policy: dict,
    now_iso: str,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_keys: set,
    revoked_exceptions: set,
    exception_uses: dict,
):
    p = exc["payload"]
    require(exc["exception_id"] == p["exception_id"], "exception_out_of_scope")
    exc_ref = grant_payload["constraints"].get("exception_ref")
    require(
        exc_ref is not None and exc_ref["id"] == p["exception_id"],
        "exception_out_of_scope",
    )
    if exc_raw_bytes is not None:
        require(
            sha256_ref(exc_raw_bytes) == exc_ref["digest"], "exception_out_of_scope"
        )

    require(p["exception_id"] not in revoked_exceptions, "exception_revoked")
    now = parse_utc(now_iso, "exception_expired")
    issued = parse_utc(p["issued_at"], "exception_expired")
    expires = parse_utc(p["expires_at"], "exception_expired")
    require(
        issued < expires
        and issued <= now < expires
        and (expires - issued).total_seconds()
        <= DEFAULT_EXCEPTION_MAX_LIFETIME_SECONDS,
        "exception_expired",
    )
    op = grant_payload["operation"]
    c = grant_payload["constraints"]
    target = op["target"]
    tscope = p["target_scope"]
    scope_ok = (
        p["policy_ref"] == c["policy_ref"]
        and p["audience"] == grant_payload["audience"]
        and p["effect_class"] == op["effect_class"]
        and p["operation_id"] == op["operation_id"]
        and tscope["kind"] == target["kind"]
    )
    if scope_ok and target["kind"] == "filesystem":
        scope_ok = target["root_id"] == tscope["scope_id"] and (
            "path_prefix" not in tscope
            or target["relative_name"] == tscope["path_prefix"]
            or target["relative_name"].startswith(
                tscope["path_prefix"].rstrip("/") + "/"
            )
        )
    elif scope_ok and target["kind"] == "broker":
        scope_ok = target["resolved_identity"] == tscope["scope_id"]
    require(scope_ok, "exception_out_of_scope")

    # Trusted policy floor must match declared original_floor (never self-weakened)
    trusted_floor = trusted_policy["destructive_floor"]
    require(p["original_floor"] == trusted_floor, "exception_insufficient_assurance")

    issuer, obs_tuple, _ = verify_proof(
        exc["domain"],
        p,
        exc["signer_profile"],
        exc["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=revoked_keys,
        raw_signed_bytes=jcs_canonical(p),
    )
    require(
        issuer == p["issuer"] and issuer["id"] in trusted_policy["policy_officers"],
        "wrong_principal",
    )
    require(
        obs_tuple in trusted_floor["acceptable_assurance_tuples"],
        "exception_insufficient_assurance",
    )
    used = exception_uses.get(p["exception_id"], 0)
    if "max_uses" in p:
        require(used < p["max_uses"], "limit_exceeded")
    return p


def expand_argv(
    template: list, params: dict, allowed_parameters: dict | None = None
) -> list:
    out = []
    used_slots = set()
    for elem in template:
        if elem["kind"] == "literal":
            val = elem["value"]
            require(
                not any(
                    ch in val for ch in (";", "|", "&", "$", "`", "\n", "\r", "\x00")
                ),
                "unsafe_argv_expansion",
            )
            out.append(val)
        else:
            slot = elem["slot_id"]
            require(slot in params, "unsafe_argv_expansion")
            used_slots.add(slot)
            val = params[slot]
            if allowed_parameters is not None and slot in allowed_parameters:
                require(val == allowed_parameters[slot], "unsafe_argv_expansion")
            stype = elem["scalar_type"]
            if stype == "integer":
                require(
                    isinstance(val, int) and not isinstance(val, bool),
                    "unsafe_argv_expansion",
                )
                if "min_int" in elem:
                    require(val >= elem["min_int"], "unsafe_argv_expansion")
                if "max_int" in elem:
                    require(val <= elem["max_int"], "unsafe_argv_expansion")
            elif stype == "string":
                require(isinstance(val, str), "unsafe_argv_expansion")
                if "max_length" in elem:
                    require(len(val) <= elem["max_length"], "unsafe_argv_expansion")
                require(
                    not val.startswith("-")
                    and not any(
                        ch in val
                        for ch in (";", "|", "&", "$", "`", "\n", "\r", "\x00")
                    ),
                    "unsafe_argv_expansion",
                )
            elif stype == "boolean":
                require(isinstance(val, bool), "unsafe_argv_expansion")
            if "allowlist" in elem:
                require(val in elem["allowlist"], "unsafe_argv_expansion")
            out.append(str(val))
    require(set(params.keys()) <= used_slots, "unsafe_argv_expansion")
    return out


def verify_evidence(
    required_evidence: list, evidence: list, expected_target_id: str, now: dt.datetime
):
    for req_ev in required_evidence:
        matched = False
        for ev in evidence:
            if (
                ev.get("provider_id") != req_ev["provider_id"]
                or ev.get("contract_ref") != req_ev["contract_ref"]
                or ev.get("predicate_name") != req_ev["predicate_name"]
                or ev.get("target_id") != expected_target_id
            ):
                continue
            obs_at = parse_utc(ev.get("observed_at", ""), "evidence_unsatisfied")
            age = (now - obs_at).total_seconds()
            if age < 0 or age > req_ev["max_age_seconds"]:
                continue
            if req_ev["predicate_name"] == "trim_headroom_bytes_gte":
                min_bytes = req_ev.get("predicate_params", {}).get("min_bytes", 0)
                if ev.get("observed_headroom_bytes", -1) >= min_bytes:
                    matched = True
                    break
        require(matched, "evidence_unsatisfied")


def admit_and_run(
    grants: list,
    request: dict,
    state: dict,
    trusted_policy: dict,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    now_iso: str,
    caller_grantee: dict,
    decision: dict | None = None,
    exception: dict | None = None,
    exception_raw_bytes: bytes | None = None,
    observations: dict | None = None,
    evidence: list | None = None,
    argv_params: dict | None = None,
    persistence_uncertain: bool = False,
    batch_hooks: list | None = None,
    batches: int = 1,
    batch_objects: int = 1,
    batch_bytes: int = 0,
    surface_confirmation: str = "inherit",
):
    require(len(grants) == 1, "partial_grant_forbidden")
    grant = grants[0]
    gp = grant["payload"]
    op = gp["operation"]
    c = gp["constraints"]
    gid = gp["grant_id"]
    require(grant["grant_id"] == gid, "wrong_principal")

    # Independent request fingerprint recomputation before idempotency lookup
    recomputed_fp = compute_request_fingerprint(request)
    require(request["request_fingerprint"] == recomputed_fp, "request_conflict")
    idem_key = request["idempotency_key"]

    lock = state.setdefault("lock", threading.Lock())
    with lock:
        if idem_key in state["idempotency"]:
            prev = state["idempotency"][idem_key]
            require(prev["request_fingerprint"] == recomputed_fp, "request_conflict")
            return prev["receipt"]

        now = parse_utc(now_iso, "request_expired")
        req_issued = parse_utc(request["issued_at"], "request_expired")
        req_expires = parse_utc(request["expires_at"], "request_expired")
        require(
            req_issued < req_expires and req_issued <= now < req_expires,
            "request_expired",
        )

        # Grantee, audience, delegation, and catalog resolution
        require(caller_grantee == gp["grantee"], "wrong_principal")
        require(gp["audience"] == state["audience"], "audience_mismatch")
        require(gid not in state["revoked_grants"], "grant_revoked")

        catalog = trusted_policy["operation_catalog"]
        op_id = op["operation_id"]
        require(op_id in catalog, "unknown_effect_class")
        cat_entry = catalog[op_id]
        require(
            op["effect_class"] == cat_entry["effect_class"]
            and op["operation_profile"] == cat_entry["operation_profile"]
            and op["shape"] == cat_entry["shape"],
            "unknown_effect_class",
        )

        # Verify issuer signature & current delegation
        issuer_principal, issuer_tuple, _ = verify_proof(
            grant["domain"],
            gp,
            grant["signer_profile"],
            grant["proof"],
            registry_digest,
            profiles,
            enrolled_keys,
            renderer_keys,
            revoked_keys=state["revoked_keys"],
            raw_signed_bytes=jcs_canonical(gp),
        )
        require(issuer_principal == gp["issuer"], "wrong_principal")
        deleg_key = (issuer_principal["id"], op_id, gp["grantee"]["id"])
        require(deleg_key in trusted_policy["delegations"], "wrong_principal")

        # Temporal ordering on grant
        g_issued = parse_utc(gp["issued_at"], "grant_expired")
        require(g_issued <= now, "grant_expired")
        review_due = False
        if c["lifetime"] in ("single_use", "expires"):
            g_expires = parse_utc(c["expires_at"], "grant_expired")
            require(
                g_issued < g_expires
                and (g_expires - g_issued).total_seconds()
                <= MAX_POLICY_GRANT_LIFETIME_SECONDS
                and now < g_expires,
                "grant_expired",
            )
        elif c["lifetime"] == "until_revoked":
            g_review = parse_utc(c["review_by"], "grant_expired")
            require(g_issued < g_review, "grant_expired")
            review_due = now >= g_review

        # Destructive floor & optional signed policy exception
        floor_posture = "at_or_above_floor"
        effective_tuples = [
            t
            for t in c["acceptable_assurance_tuples"]
            if t in trusted_policy["acceptable_assurance_tuples"]
        ]
        if op["effect_class"] == "deletes-possibly-unrecoverable":
            allowed_pairs = set(DESTRUCTIVE_DEFAULT_PAIRS)
            floor_tuples = list(DESTRUCTIVE_FLOOR_TUPLES)
            if exception is not None:
                exc_p = verify_exception(
                    exception,
                    exception_raw_bytes,
                    gp,
                    trusted_policy,
                    now_iso,
                    registry_digest,
                    profiles,
                    enrolled_keys,
                    renderer_keys,
                    state["revoked_keys"],
                    state["revoked_exceptions"],
                    state["exception_uses"],
                )
                if "allowed_lifetime" in exc_p:
                    allowed_pairs.add(
                        (exc_p["allowed_lifetime"], c["confirmation_posture"])
                    )
                if "replacement_assurance_tuples" in exc_p:
                    floor_tuples = exc_p["replacement_assurance_tuples"]
                floor_posture = "below_recommended_floor"
            require(
                (c["lifetime"], c["confirmation_posture"]) in allowed_pairs,
                "lifetime_forbidden",
            )
            effective_tuples = [t for t in effective_tuples if t in floor_tuples]
        else:
            require(exception is None, "exception_out_of_scope")

        require(issuer_tuple in effective_tuples, "assurance_insufficient")

        # Surface confirmation posture intersection
        needs_confirm = (
            c["confirmation_posture"] == "confirm_each"
            or surface_confirmation == "required"
        )
        if needs_confirm and surface_confirmation == "forbidden":
            raise Refusal("approval_missing")

        # Single-use consumption & limits (max_uses, rolling window, batch/object/byte caps)
        if c["lifetime"] == "single_use":
            require(gid not in state["consumed_single_use"], "grant_already_consumed")

        limits = c["limits"]
        if "max_uses" in c:
            require(state["grant_uses"].get(gid, 0) < c["max_uses"], "limit_exceeded")
        win_sec = limits["window_seconds"]
        prior_runs = [
            t
            for t in state["run_timestamps"].get(gid, [])
            if 0 < (now - t).total_seconds() <= win_sec
        ]
        require(len(prior_runs) < limits["runs_per_window"], "limit_exceeded")
        require(batch_objects <= limits["batch_size_max"], "limit_exceeded")
        total_objects = batches * batch_objects
        if "max_objects_per_run" in limits:
            require(total_objects <= limits["max_objects_per_run"], "limit_exceeded")
        total_bytes = batches * batch_bytes
        if "max_run_bytes" in limits:
            require(total_bytes <= int(limits["max_run_bytes"]), "limit_exceeded")

        # Confirmation decision verification (full binding + outcome == allow)
        consumed_dec_digest = None
        if needs_confirm:
            require(decision is not None, "approval_missing")
            _, _, consumed_dec_digest = verify_decision(
                decision,
                state["audience"],
                now_iso,
                effective_tuples,
                registry_digest,
                profiles,
                enrolled_keys,
                renderer_keys,
                revoked_keys=state["revoked_keys"],
                consumed_decisions=state["consumed_decisions"],
                raw_intent_bytes=jcs_canonical(decision["intent"]),
                require_allow=True,
                expected_request=request,
                expected_kind="action_grant_confirmation",
            )

        # Mandatory observations & exact pins
        obs = observations or {}
        if "exact_plan" in c:
            ep = c["exact_plan"]
            require(
                obs.get("plan_digest") == ep["plan_digest"]
                and obs.get("candidate_set_digest") == ep["candidate_set_digest"],
                "stale_plan",
            )
        if op["target"]["kind"] == "broker":
            require(
                obs.get("target_identity") == op["target"]["resolved_identity"]
                and obs.get("target_generation") == op["target"]["generation"],
                "stale_plan",
            )
        if op["shape"] == "pinned_adapter":
            require(
                obs.get("executable_sha256") == op["executable_sha256"],
                "adapter_digest_mismatch",
            )
            expand_argv(
                op["argv_template"], argv_params or {}, c.get("allowed_parameters")
            )
        elif op["shape"] == "typed_in_process":
            require(
                obs.get("implementation_id") == op["implementation_id"]
                and obs.get("implementation_version") == op["implementation_version"],
                "adapter_digest_mismatch",
            )
            if op["effect_class"] == "issues-credential":
                require(
                    obs.get("issued_credential_profile")
                    == op["issued_credential_profile"],
                    "stale_plan",
                )

        # Evidence verification
        target_id = (
            op["target"]["resolved_identity"]
            if op["target"]["kind"] == "broker"
            else op["target"]["root_id"] + ":" + op["target"]["relative_name"]
        )
        verify_evidence(c.get("required_evidence", []), evidence or [], target_id, now)

        # Uncertain consumption blocks dispatch without mutating committed state
        if persistence_uncertain:
            raise Refusal("persistence_uncertain")

        # Atomic durable admission commit
        if c["lifetime"] == "single_use":
            state["consumed_single_use"].add(gid)
        state["grant_uses"][gid] = state["grant_uses"].get(gid, 0) + 1
        state["run_timestamps"].setdefault(gid, []).append(now)
        if consumed_dec_digest is not None:
            state["consumed_decisions"].add(consumed_dec_digest)
        if exception is not None:
            eid = exception["payload"]["exception_id"]
            state["exception_uses"][eid] = state["exception_uses"].get(eid, 0) + 1

        # Per-batch re-evaluation and complete withheld accounting
        applied = 0
        withheld = 0
        outcome = "applied"
        reason = None
        for b in range(batches):
            if batch_hooks and b < len(batch_hooks) and batch_hooks[b] is not None:
                batch_hooks[b](state)
            try:
                require(gid not in state["revoked_grants"], "grant_revoked")
                if exception is not None:
                    require(
                        exception["payload"]["exception_id"]
                        not in state["revoked_exceptions"],
                        "exception_revoked",
                    )
                verify_evidence(
                    c.get("required_evidence", []), evidence or [], target_id, now
                )
            except Refusal as err:
                withheld = (batches - b) * batch_objects
                outcome = "partially_applied" if applied > 0 else "withheld"
                reason = str(err)
                break
            applied += batch_objects

        receipt = {
            "outcome": outcome,
            "reason": reason,
            "applied_count": applied,
            "withheld_count": withheld,
            "floor_posture": floor_posture,
            "review_due": review_due,
            "exception_id": exception["payload"]["exception_id"]
            if exception is not None
            else None,
        }
        state["idempotency"][idem_key] = {
            "request_fingerprint": recomputed_fp,
            "receipt": receipt,
        }
        return receipt


def documented_reasons(path: pathlib.Path) -> set:
    text = path.read_text()
    section = text.split("\n## Refusal Reasons\n", 1)[1]
    return set(re.findall(r"^\| `([a-z_]+)` +\|", section, re.M))


def expect_refusal(fn, expected_reason: str, exercised: set):
    try:
        fn()
    except Refusal as err:
        got = str(err)
        require(got == expected_reason, f"expected {expected_reason}, got {got}")
        exercised.add(got)
        return
    raise Refusal(f"expected refusal {expected_reason}, but succeeded")


def main():
    # 1. Schema & defs parity checks
    ad_schema = json.loads((AD_BASE / "approval-decision.schema.json").read_text())
    exc_schema = json.loads((AD_BASE / "policy-exception.schema.json").read_text())
    ag_schema = json.loads((AG_BASE / "action-grant.schema.json").read_text())
    rrn_schema = json.loads(
        (
            ROOT / "schemas/filesystem-access/v0/root-relative-name.schema.json"
        ).read_text()
    )

    for key in (
        "signature_proof",
        "proof_sk_ssh",
        "proof_webauthn",
        "proof_secure_enclave",
        "proof_machine_ed25519",
    ):
        require(
            exc_schema["$defs"][key] == ad_schema["$defs"][key],
            "exc_proof_defs_drift:" + key,
        )
        require(
            ag_schema["$defs"][key] == ad_schema["$defs"][key],
            "ag_proof_defs_drift:" + key,
        )
    for key in ("type", "minLength", "maxLength", "pattern", "allOf"):
        require(
            ag_schema["$defs"]["root_relative_name"][key] == rrn_schema[key],
            "root_relative_name_drift:" + key,
        )

    # 2. Validate positive examples & signer registry
    require(
        shape_file(
            AD_BASE / "signer-profile-registry.schema.json", SIGNER_REGISTRY_PATH
        ),
        "registry_shape",
    )
    positive_pairs = [
        (
            AD_BASE / "approval-request.schema.json",
            AD_BASE / "examples/approval-request.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-sk-ssh.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-webauthn.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-machine.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-countersig.json",
        ),
        (
            AD_BASE / "review-decision-companion.schema.json",
            AD_BASE / "examples/review-decision-companion.json",
        ),
        (
            AD_BASE / "policy-exception.schema.json",
            AD_BASE / "examples/policy-exception.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE / "examples/action-grant-exact-plan.json",
        ),
        (
            AG_BASE / "grant-consumption.schema.json",
            AG_BASE / "examples/grant-consumption-exact-plan.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE / "examples/grant-receipt-exact-plan.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE / "examples/action-grant-credential-issuance.json",
        ),
        (
            AG_BASE / "grant-consumption.schema.json",
            AG_BASE / "examples/grant-consumption-credential-issuance.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE / "examples/grant-receipt-credential-issuance.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE / "examples/action-grant-standing-trim.json",
        ),
    ]
    for sch, dat in positive_pairs:
        require(shape_file(sch, dat), "positive_shape:" + dat.name)

    # 3. Validate schema rejects
    reject_pairs = [
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "rejects/schema/reject-approval-decision--unknown-field.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-decision--confirmation-missing-policy.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "rejects/schema/reject-approval-decision--non-utc-offset.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE
            / "rejects/schema/reject-action-grant--issues-credential-missing-profile.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE
            / "rejects/schema/reject-action-grant--until-revoked-with-expires-at.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE / "rejects/schema/reject-action-grant--dotdot-target-name.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE
            / "rejects/schema/reject-action-grant--unbounded-integer-placeholder.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--below-floor-missing-exception.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--refused-with-consumption.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--applied-issuance-missing-credential.json",
        ),
    ]
    for sch, dat in reject_pairs:
        require(not shape_file(sch, dat), "schema_reject_accepted:" + dat.name)

    # 4. Behavioral & adversarial controls
    _, reg_digest, profiles = load_signer_registry()
    enrolled = {
        "sk-key-alice-01": {
            "principal": {
                "id": "operator-alice",
                "kind": "human",
                "scope": "example-org",
            },
            "key_custody": "hardware-backed",
        },
        "cred-alice-webauthn-01": {
            "principal": {
                "id": "operator-alice",
                "kind": "human",
                "scope": "example-org",
            },
            "key_custody": "hardware-backed",
        },
        "sk-key-bob-01": {
            "principal": {
                "id": "maintainer-bob",
                "kind": "human",
                "scope": "example-org",
            },
            "key_custody": "hardware-backed",
        },
        "sk-key-carol-policy-01": {
            "principal": {
                "id": "policy-officer-carol",
                "kind": "human",
                "scope": "example-org",
            },
            "key_custody": "hardware-backed",
        },
        "seat-key-arch-01": {
            "principal": {
                "id": "reviewer-seat-1",
                "kind": "seat",
                "scope": "example-org",
            },
            "key_custody": "os-managed",
        },
    }
    renderer_keys = {"renderer-ui-key-01"}
    trusted_policy = {
        "acceptable_assurance_tuples": DESTRUCTIVE_FLOOR_TUPLES,
        "destructive_floor": {
            "acceptable_assurance_tuples": DESTRUCTIVE_FLOOR_TUPLES,
            "forbidden_lifetimes": ["until_revoked"],
        },
        "policy_officers": {"policy-officer-carol"},
        "delegations": {
            ("operator-alice", "cleanup.prune", "cleanup-worker-01"),
            ("operator-alice", "cleanup.prune_permanent", "maintenance-worker-01"),
            ("operator-alice", "broker.issue_write_ticket", "session-seat-01"),
            ("operator-alice", "vm.trim", "maintenance-worker-01"),
        },
        "operation_catalog": {
            "cleanup.prune": {
                "shape": "pinned_adapter",
                "effect_class": "deletes-rebuildable",
                "operation_profile": {
                    "id": "cleanup-prune/v1",
                    "digest": "sha256:" + "33" * 32,
                },
            },
            "cleanup.prune_permanent": {
                "shape": "pinned_adapter",
                "effect_class": "deletes-possibly-unrecoverable",
                "operation_profile": {
                    "id": "vm-trim/v1",
                    "digest": "sha256:" + "55" * 32,
                },
            },
            "broker.issue_write_ticket": {
                "shape": "typed_in_process",
                "effect_class": "issues-credential",
                "operation_profile": {
                    "id": "broker-issue-ticket/v1",
                    "digest": "sha256:" + "44" * 32,
                },
            },
            "vm.trim": {
                "shape": "pinned_adapter",
                "effect_class": "reclaims-space-no-delete",
                "operation_profile": {
                    "id": "vm-trim/v1",
                    "digest": "sha256:" + "55" * 32,
                },
            },
        },
    }

    req = strict_load((AD_BASE / "examples/approval-request.json").read_bytes())
    dec_sk = strict_load(
        (AD_BASE / "examples/approval-decision-sk-ssh.json").read_bytes()
    )
    dec_wa = strict_load(
        (AD_BASE / "examples/approval-decision-webauthn.json").read_bytes()
    )
    dec_mach_bytes = (AD_BASE / "examples/approval-decision-machine.json").read_bytes()
    dec_csig_bytes = (
        AD_BASE / "examples/approval-decision-countersig.json"
    ).read_bytes()
    dec_mach = strict_load(dec_mach_bytes)
    companion = strict_load(
        (AD_BASE / "examples/review-decision-companion.json").read_bytes()
    )
    exc_bytes = (AD_BASE / "examples/policy-exception.json").read_bytes()
    exc = strict_load(exc_bytes)
    ag_exact = strict_load(
        (AG_BASE / "examples/action-grant-exact-plan.json").read_bytes()
    )
    ag_issue = strict_load(
        (AG_BASE / "examples/action-grant-credential-issuance.json").read_bytes()
    )
    ag_trim = strict_load(
        (AG_BASE / "examples/action-grant-standing-trim.json").read_bytes()
    )

    exercised = set()
    hw_uv_tuples = [
        {
            "key_custody": "hardware-backed",
            "user_presence": "verified",
            "user_verification": "verified",
        }
    ]
    hw_up_tuples = DESTRUCTIVE_FLOOR_TUPLES
    seat_tuples = [
        {
            "key_custody": "os-managed",
            "user_presence": "not-applicable",
            "user_verification": "not-applicable",
        }
    ]

    # RFC 8785 UTF-16 key ordering check (U+E000 > U+1F600 in UTF-16 because 0xD83D < 0xE000)
    jcs_order = jcs_canonical({"\ue000": 1, "\U0001f600": 2})
    require(
        jcs_order.index("\U0001f600".encode("utf-8"))
        < jcs_order.index("\ue000".encode("utf-8")),
        "jcs_utf16_order",
    )
    expect_refusal(
        lambda: strict_load(b'{"a":1.0}'), "non_canonical_payload", exercised
    )
    expect_refusal(
        lambda: strict_load(b'{"a":"\\ud800"}'), "non_canonical_payload", exercised
    )

    # Positive decision & review-companion verifications
    verify_decision(
        dec_sk,
        "resource-broker-prod",
        "2026-12-02T10:05:00Z",
        hw_uv_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        raw_intent_bytes=jcs_canonical(dec_sk["intent"]),
        require_allow=True,
        expected_request=req,
        expected_kind="action_grant_confirmation",
    )
    verify_decision(
        dec_wa,
        "resource-broker-prod",
        "2026-12-02T10:05:00Z",
        hw_uv_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        require_allow=True,
        expected_request=req,
        expected_kind="action_grant_confirmation",
    )
    verify_review_companion(
        companion,
        dec_mach_bytes,
        dec_csig_bytes,
        "2026-12-02T13:06:00Z",
        seat_tuples,
        hw_up_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
    )

    # Review companion tampering: same tree, new head_commit -> stale_plan
    comp_new_head = copy.deepcopy(companion)
    comp_new_head["head_commit"] = "git-sha1:" + "21" * 20
    expect_refusal(
        lambda: verify_review_companion(
            comp_new_head,
            dec_mach_bytes,
            dec_csig_bytes,
            "2026-12-02T13:06:00Z",
            seat_tuples,
            hw_up_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "stale_plan",
        exercised,
    )

    # Negative decision controls: sk-ssh unparsed flags (re-signed honestly -> assurance_insufficient), flag tamper without resign (-> wrong_principal)
    dec_unparsed = copy.deepcopy(dec_sk)
    dec_unparsed["proof"]["flags_parsed"] = False
    dec_unparsed["proof"]["signature_b64"] = sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_unparsed["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        False,
        True,
        True,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_unparsed,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_up_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "assurance_insufficient",
        exercised,
    )

    dec_tamper_flag = copy.deepcopy(dec_unparsed)
    dec_tamper_flag["proof"]["flags_parsed"] = True  # tampered without re-signing
    expect_refusal(
        lambda: verify_decision(
            dec_tamper_flag,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_up_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "wrong_principal",
        exercised,
    )

    # Machine signer refused under human-required policy
    expect_refusal(
        lambda: verify_decision(
            dec_mach,
            "review-journal-service",
            "2026-12-02T13:05:00Z",
            hw_up_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "assurance_insufficient",
        exercised,
    )

    # Signed deny refused for admission
    dec_deny = copy.deepcopy(dec_sk)
    dec_deny["intent"]["outcome"] = "deny"
    dec_deny["proof"]["signature_b64"] = sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_deny["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        True,
        True,
        True,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_deny,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            require_allow=True,
        ),
        "approval_missing",
        exercised,
    )

    # Renderer credential, WebAuthn tamper, non-canonical bytes, expired, audience, wrong principal, unknown profile
    dec_rend = copy.deepcopy(dec_sk)
    dec_rend["proof"]["key_id"] = "renderer-ui-key-01"
    expect_refusal(
        lambda: verify_decision(
            dec_rend,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "renderer_unauthorized",
        exercised,
    )

    dec_wa_bad = copy.deepcopy(dec_wa)
    dec_wa_bad["proof"]["origin"] = "https://evil.example.invalid"
    expect_refusal(
        lambda: verify_decision(
            dec_wa_bad,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "webauthn_binding_mismatch",
        exercised,
    )

    non_canon = json.dumps(dec_sk["intent"], indent=2).encode("utf-8")
    expect_refusal(
        lambda: verify_decision(
            dec_sk,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            raw_intent_bytes=non_canon,
        ),
        "non_canonical_payload",
        exercised,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_sk,
            "resource-broker-prod",
            "2026-12-02T10:15:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "decision_expired",
        exercised,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_sk,
            "wrong-audience",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "audience_mismatch",
        exercised,
    )
    dec_unk = copy.deepcopy(dec_sk)
    dec_unk["signer_profile"]["id"] = "unknown-profile/v9"
    expect_refusal(
        lambda: verify_decision(
            dec_unk,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "unknown_signer_profile",
        exercised,
    )

    # Helper to create fresh receiver state
    def fresh_state(aud):
        return {
            "audience": aud,
            "revoked_grants": set(),
            "revoked_exceptions": set(),
            "revoked_keys": set(),
            "consumed_single_use": set(),
            "consumed_decisions": set(),
            "grant_uses": {},
            "exception_uses": {},
            "run_timestamps": {},
            "idempotency": {},
        }

    def make_req(aud, req_id, idem, issued, expires, approver, subject):
        r = {
            "request_id": req_id,
            "idempotency_key": idem,
            "audience": aud,
            "purpose": "action_grant_confirmation",
            "subject": subject,
            "intended_approver": approver,
            "policy_ref": {"id": "policy-default-v1", "digest": "sha256:" + "11" * 32},
            "challenge": "chg-20261202-9999-abcdef1234567890",
            "issued_at": issued,
            "expires_at": expires,
        }
        r["request_fingerprint"] = compute_request_fingerprint(r)
        return r

    # Trace 1: Exact-plan cleanup run (single_use + pre_authorized)
    st1 = fresh_state("cleanup-daemon-01")
    cleanup_grantee = {
        "id": "cleanup-worker-01",
        "kind": "service",
        "scope": "example-org",
    }
    cleanup_obs = {
        "executable_sha256": "sha256:" + "dd" * 32,
        "plan_digest": "sha256:" + "cc" * 32,
        "candidate_set_digest": "sha256:" + "bb" * 32,
    }
    req1 = make_req(
        "cleanup-daemon-01",
        "req-c1",
        "idem-cleanup-run-0001",
        "2026-12-02T09:00:00Z",
        "2026-12-02T10:00:00Z",
        enrolled["sk-key-alice-01"]["principal"],
        {
            "profile_id": "cleanup-prune/v1",
            "profile_digest": "sha256:" + "33" * 32,
            "subject_digest": "sha256:" + "cc" * 32,
        },
    )
    r1 = admit_and_run(
        [ag_exact],
        req1,
        st1,
        trusted_policy,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T09:05:00Z",
        cleanup_grantee,
        observations=cleanup_obs,
        argv_params={"min_age_days": 14},
    )
    require(r1["outcome"] == "applied" and r1["applied_count"] == 1, "trace1_applied")
    # Exact duplicate returns original receipt; mutated request keeping old fingerprint -> request_conflict
    require(
        admit_and_run(
            [ag_exact],
            req1,
            st1,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        )
        == r1,
        "trace1_dup",
    )
    req1_mut = copy.deepcopy(req1)
    req1_mut["subject"]["subject_digest"] = "sha256:" + "01" * 32
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1_mut,
            st1,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "request_conflict",
        exercised,
    )
    # Second run against consumed single_use -> grant_already_consumed (even if outer grant_id renamed -> wrong_principal)
    req1_b = make_req(
        "cleanup-daemon-01",
        "req-c2",
        "idem-cleanup-run-0002",
        "2026-12-02T09:00:00Z",
        "2026-12-02T10:00:00Z",
        enrolled["sk-key-alice-01"]["principal"],
        req1["subject"],
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1_b,
            st1,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "grant_already_consumed",
        exercised,
    )
    ag_rename = copy.deepcopy(ag_exact)
    ag_rename["grant_id"] = "grt-renamed-bypass"
    expect_refusal(
        lambda: admit_and_run(
            [ag_rename],
            req1_b,
            st1,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "wrong_principal",
        exercised,
    )

    # Fresh state negative controls on Trace 1
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=dict(cleanup_obs, candidate_set_digest="sha256:" + "00" * 32),
            argv_params={"min_age_days": 14},
        ),
        "stale_plan",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=dict(cleanup_obs, executable_sha256="sha256:" + "00" * 32),
            argv_params={"min_age_days": 14},
        ),
        "adapter_digest_mismatch",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 1},
        ),
        "unsafe_argv_expansion",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:05:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "request_expired",
        exercised,
    )
    req1_late = make_req(
        "cleanup-daemon-01",
        "req-c3",
        "idem-cleanup-run-0003",
        "2026-12-02T09:00:00Z",
        "2026-12-04T00:00:00Z",
        enrolled["sk-key-alice-01"]["principal"],
        req1["subject"],
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1_late,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-03T09:00:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "grant_expired",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
            persistence_uncertain=True,
        ),
        "persistence_uncertain",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact, ag_exact],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "partial_grant_forbidden",
        exercised,
    )
    ag_relabel = copy.deepcopy(ag_exact)
    ag_relabel["payload"]["operation"]["effect_class"] = "reclaims-space-no-delete"
    expect_refusal(
        lambda: admit_and_run(
            [ag_relabel],
            req1,
            fresh_state("cleanup-daemon-01"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "unknown_effect_class",
        exercised,
    )

    # Trace 2: Credential issuance (expires + confirm_each)
    st2 = fresh_state("resource-broker-prod")
    seat_grantee = {"id": "session-seat-01", "kind": "seat", "scope": "example-org"}
    issue_obs = {
        "implementation_id": "resource-broker-mint",
        "implementation_version": "2.1.0",
        "target_identity": "bucket-alpha-id-001",
        "target_generation": "17",
        "issued_credential_profile": {
            "id": "write-ticket-profile/v1",
            "digest": "sha256:" + "22" * 32,
        },
    }
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            req,
            st2,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:02:05Z",
            seat_grantee,
            decision=None,
            observations=issue_obs,
        ),
        "approval_missing",
        exercised,
    )
    r2 = admit_and_run(
        [ag_issue],
        req,
        st2,
        trusted_policy,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:02:05Z",
        seat_grantee,
        decision=dec_wa,
        observations=issue_obs,
    )
    require(r2["outcome"] == "applied", "trace2_applied")
    # Replay dec_wa on new request -> approval_replayed (keyed on signed digest, even if decision_id renamed)
    req2_b = dict(req, idempotency_key="idem-20261202-0002-abcdef")
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            req2_b,
            st2,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:03:00Z",
            seat_grantee,
            decision=dec_wa,
            observations=issue_obs,
        ),
        "approval_replayed",
        exercised,
    )
    r2_b = admit_and_run(
        [ag_issue],
        req2_b,
        st2,
        trusted_policy,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:03:00Z",
        seat_grantee,
        decision=dec_sk,
        observations=issue_obs,
    )
    require(r2_b["outcome"] == "applied", "trace2_second_run")
    req2_c = dict(req, idempotency_key="idem-20261202-0003-abcdef")
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            req2_c,
            st2,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:04:00Z",
            seat_grantee,
            decision=dec_sk,
            observations=issue_obs,
        ),
        "limit_exceeded",
        exercised,
    )

    # Trace 3: Standing until_revoked trim + review_due + mid-batch revocation (5 batches -> 1 applied, 4 withheld) + evidence checks
    st3 = fresh_state("maintenance-daemon-01")
    maint_grantee = {
        "id": "maintenance-worker-01",
        "kind": "service",
        "scope": "example-org",
    }
    trim_obs = {
        "executable_sha256": "sha256:" + "ef" * 32,
        "target_identity": "vm-disk-default-01",
        "target_generation": "vm-gen-3",
    }
    req3 = make_req(
        "maintenance-daemon-01",
        "req-t1",
        "idem-trim-run-0001",
        "2027-03-01T00:00:00Z",
        "2027-03-03T00:00:00Z",
        enrolled["sk-key-alice-01"]["principal"],
        {
            "profile_id": "vm-trim/v1",
            "profile_digest": "sha256:" + "55" * 32,
            "subject_digest": "sha256:" + "ef" * 32,
        },
    )
    bad_ev = [
        {
            "provider_id": "host-storage-monitor",
            "contract_ref": {"id": "wrong/v0", "digest": "sha256:" + "ab" * 32},
            "predicate_name": "trim_headroom_bytes_gte",
            "target_id": "vm-disk-default-01",
            "observed_at": "2027-03-02T00:59:00Z",
            "observed_headroom_bytes": 2147483648,
        }
    ]
    expect_refusal(
        lambda: admit_and_run(
            [ag_trim],
            req3,
            st3,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2027-03-02T01:00:00Z",
            maint_grantee,
            observations=trim_obs,
            evidence=bad_ev,
            argv_params={"profile": "default"},
        ),
        "evidence_unsatisfied",
        exercised,
    )
    good_ev = [
        {
            "provider_id": "host-storage-monitor",
            "contract_ref": {
                "id": "disk-headroom-sample/v0",
                "digest": "sha256:" + "ab" * 32,
            },
            "predicate_name": "trim_headroom_bytes_gte",
            "target_id": "vm-disk-default-01",
            "observed_at": "2027-03-02T00:59:00Z",
            "observed_headroom_bytes": 2147483648,
        }
    ]
    r3 = admit_and_run(
        [ag_trim],
        req3,
        st3,
        trusted_policy,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2027-03-02T01:00:00Z",
        maint_grantee,
        observations=trim_obs,
        evidence=good_ev,
        argv_params={"profile": "default"},
        batches=5,
        batch_hooks=[None, lambda s: s["revoked_grants"].add(ag_trim["grant_id"])],
    )
    require(
        r3["review_due"] is True
        and r3["outcome"] == "partially_applied"
        and r3["applied_count"] == 1
        and r3["withheld_count"] == 4
        and r3["reason"] == "grant_revoked",
        "trace3_mid_batch_revoke",
    )
    exercised.add("grant_revoked")

    # Trace 4: Destructive floor (lifetime_forbidden including expires+pre_authorized) + signed policy exception + negative controls
    ag_dest = copy.deepcopy(ag_trim)
    ag_dest["grant_id"] = "grt-dest-exc-001"
    ag_dest["payload"]["grant_id"] = "grt-dest-exc-001"
    ag_dest["payload"]["audience"] = "cleanup-daemon-lab"
    ag_dest["payload"]["operation"]["operation_id"] = "cleanup.prune_permanent"
    ag_dest["payload"]["operation"]["effect_class"] = "deletes-possibly-unrecoverable"
    ag_dest["payload"]["operation"]["target"] = {
        "kind": "filesystem",
        "root_id": "root-lab-scratch",
        "relative_name": "scratch/migration/old",
    }
    ag_dest["payload"]["constraints"]["required_evidence"] = []
    ag_dest["payload"]["constraints"]["exception_ref"] = {
        "id": exc["exception_id"],
        "digest": sha256_ref(exc_bytes),
    }
    ag_dest["proof"]["signature_b64"] = sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_dest["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        True,
        True,
        False,
    )

    dest_obs = {"executable_sha256": "sha256:" + "ef" * 32}
    req4 = make_req(
        "cleanup-daemon-lab",
        "req-d1",
        "idem-dest-exc-0001",
        "2026-12-02T00:00:00Z",
        "2026-12-20T00:00:00Z",
        enrolled["sk-key-alice-01"]["principal"],
        req3["subject"],
    )

    # Default refusal without exception (both until_revoked and expires+pre_authorized)
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_state("cleanup-daemon-lab"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "lifetime_forbidden",
        exercised,
    )

    ag_dest_exp_pre = copy.deepcopy(ag_dest)
    ag_dest_exp_pre["payload"]["constraints"]["lifetime"] = "expires"
    del ag_dest_exp_pre["payload"]["constraints"]["review_by"]
    del ag_dest_exp_pre["payload"]["constraints"]["exception_ref"]
    ag_dest_exp_pre["payload"]["constraints"]["expires_at"] = "2026-12-10T00:00:00Z"
    ag_dest_exp_pre["proof"]["signature_b64"] = sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_dest_exp_pre["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        True,
        True,
        False,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest_exp_pre],
            req4,
            fresh_state("cleanup-daemon-lab"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "lifetime_forbidden",
        exercised,
    )

    # Admitted with valid signed exception -> below_recommended_floor
    r4 = admit_and_run(
        [ag_dest],
        req4,
        fresh_state("cleanup-daemon-lab"),
        trusted_policy,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-05T00:00:00Z",
        maint_grantee,
        exception=exc,
        exception_raw_bytes=exc_bytes,
        observations=dest_obs,
        argv_params={"profile": "default"},
    )
    require(
        r4["outcome"] == "applied"
        and r4["floor_posture"] == "below_recommended_floor"
        and r4["exception_id"] == exc["exception_id"],
        "trace4_exception_admitted",
    )

    # Negative exception controls: expired, revoked, out-of-scope, self-weakened/insufficiently assured
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_state("cleanup-daemon-lab"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-17T00:00:00Z",
            maint_grantee,
            exception=exc,
            exception_raw_bytes=exc_bytes,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_expired",
        exercised,
    )
    st4_rev = fresh_state("cleanup-daemon-lab")
    st4_rev["revoked_exceptions"].add(exc["exception_id"])
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            st4_rev,
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            exception=exc,
            exception_raw_bytes=exc_bytes,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_revoked",
        exercised,
    )
    exc_oos = copy.deepcopy(exc)
    exc_oos["payload"]["operation_id"] = "other.operation"
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_state("cleanup-daemon-lab"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            exception=exc_oos,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_out_of_scope",
        exercised,
    )
    exc_weak = copy.deepcopy(exc)
    exc_weak["proof"]["flags_parsed"] = False
    exc_weak["proof"]["signature_b64"] = sign_sk_ssh(
        domain_digest("3leaps.policy-exception.v0", exc_weak["payload"]),
        "3leaps-policy-exception",
        "sk-key-carol-policy-01",
        False,
        True,
        True,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_state("cleanup-daemon-lab"),
            trusted_policy,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            exception=exc_weak,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_insufficient_assurance",
        exercised,
    )

    # 5. Assert documented refusal reasons parity across both standards
    doc_reasons = documented_reasons(AD_STANDARD) | documented_reasons(AG_STANDARD)
    require(
        exercised == doc_reasons,
        "reason_table_drift:undocumented="
        + ",".join(sorted(exercised - doc_reasons))
        + ":unexercised="
        + ",".join(sorted(doc_reasons - exercised)),
    )

    print(
        json.dumps(
            {
                "positive_objects": len(positive_pairs) + 1,
                "schema_rejects": len(reject_pairs),
                "refusal_reasons_exercised": len(exercised),
                "runtime_qualification": "none",
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Refusal as error:
        print("[!!] action-grant controls: " + str(error), file=sys.stderr)
        sys.exit(1)

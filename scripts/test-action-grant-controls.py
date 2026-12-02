#!/usr/bin/env python3
"""Offline schema, canonical-digest, and semantic controls for approval-decision/v0 and action-grant/v0.

Invocation set (PDR-0006): Python 3 stdlib and goneat JSON Schema validation.
No network requests or instance-selected executable/schema paths are used.
"""

import base64
import copy
import datetime as dt
import hashlib
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
AD_BASE = ROOT / "schemas/approval-decision/v0"
AG_BASE = ROOT / "schemas/action-grant/v0"
SIGNER_REGISTRY_PATH = ROOT / "config/approval-decision/signer-profiles.json"
AD_STANDARD = ROOT / "docs/standards/approval-decision-contract.md"
AG_STANDARD = ROOT / "docs/standards/action-grant-contract.md"

DEFAULT_EXCEPTION_MAX_LIFETIME_SECONDS = (
    30 * 86400
)  # 2592000s (draft ceiling pending secrev)


class Refusal(Exception):
    pass


def require(cond, reason):
    if not cond:
        raise Refusal(reason)


def strict_load(raw: bytes):
    def pairs(items):
        keys = [k for k, _ in items]
        require(len(keys) == len(set(keys)), "non_canonical_payload")
        return dict(items)

    def reject_const(_val):
        raise Refusal("non_canonical_payload")

    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_constant=reject_const,
        )
    except (UnicodeDecodeError, ValueError):
        raise Refusal("non_canonical_payload")


def canonical_json(obj) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_ref(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def domain_digest(domain: str, obj) -> str:
    return sha256_ref((domain + "\n").encode("utf-8") + canonical_json(obj))


def parse_utc(value: str) -> dt.datetime:
    require(isinstance(value, str) and value.endswith("Z"), "decision_expired")
    return dt.datetime.fromisoformat(value[:-1] + "+00:00")


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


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
    expected_origin: str = "https://approvals.example.invalid",
    expected_rp_id: str = "approvals.example.invalid",
    raw_signed_bytes: bytes | None = None,
):
    """Verify signer profile, canonical payload, proof binding, and derive honest assurance."""
    if raw_signed_bytes is not None:
        strict_load(raw_signed_bytes)
        require(raw_signed_bytes == canonical_json(signed_obj), "non_canonical_payload")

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
    require(key_id in enrolled_keys, "wrong_principal")
    enrollment = enrolled_keys[key_id]

    if proof["kind"] == "sk_ssh":
        expected_sig = base64.b64encode(
            ("sig:" + expected_digest).encode("ascii")
        ).decode("ascii")
        require(proof["signature_b64"] == expected_sig, "wrong_principal")
        if proof["flags_parsed"]:
            up = "verified" if proof.get("user_present_flag") else "unestablished"
            uv = "verified" if proof.get("user_verified_flag") else "unestablished"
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
            client = json.loads(client_raw.decode("utf-8"))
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
        expected_sig = base64.b64encode(
            ("wa-sig:" + expected_digest).encode("ascii")
        ).decode("ascii")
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
        expected_sig = base64.b64encode(
            ("ed25519:" + expected_digest).encode("ascii")
        ).decode("ascii")
        require(proof["signature_b64"] == expected_sig, "wrong_principal")
        tuple_obs = {
            "key_custody": enrollment["key_custody"],
            "user_presence": "not-applicable",
            "user_verification": "not-applicable",
        }
    else:
        raise Refusal("unknown_signer_profile")

    return enrollment["principal"], tuple_obs


def verify_decision(
    decision: dict,
    expected_audience: str,
    now_iso: str,
    acceptable_tuples: list,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    consumed_decisions: set | None = None,
    raw_intent_bytes: bytes | None = None,
):
    intent = decision["intent"]
    require(intent["audience"] == expected_audience, "audience_mismatch")
    now = parse_utc(now_iso)
    issued = parse_utc(intent["issued_at"])
    expires = parse_utc(intent["expires_at"])
    require(issued <= now < expires, "decision_expired")
    if consumed_decisions is not None:
        require(decision["decision_id"] not in consumed_decisions, "approval_replayed")

    principal, obs_tuple = verify_proof(
        decision["domain"],
        intent,
        decision["signer_profile"],
        decision["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        raw_signed_bytes=raw_intent_bytes,
    )
    require(principal == intent["intended_approver"], "wrong_principal")
    require(obs_tuple in acceptable_tuples, "assurance_insufficient")
    return principal, obs_tuple


def verify_exception(
    exc: dict,
    grant_payload: dict,
    now_iso: str,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_exceptions: set,
    exception_uses: dict,
):
    p = exc["payload"]
    require(exc["exception_id"] not in revoked_exceptions, "exception_revoked")
    now = parse_utc(now_iso)
    issued = parse_utc(p["issued_at"])
    expires = parse_utc(p["expires_at"])
    require(
        issued <= now < expires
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
    require(scope_ok, "exception_out_of_scope")

    issuer, obs_tuple = verify_proof(
        exc["domain"],
        p,
        exc["signer_profile"],
        exc["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
    )
    require(issuer == p["issuer"], "wrong_principal")
    require(
        obs_tuple in p["original_floor"]["acceptable_assurance_tuples"],
        "exception_insufficient_assurance",
    )
    used = exception_uses.get(exc["exception_id"], 0)
    if "max_uses" in p:
        require(used < p["max_uses"], "limit_exceeded")
    return p


def expand_argv(template: list, params: dict) -> list:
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
                    not any(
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


def admit_and_run(
    grants: list,
    request: dict,
    state: dict,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    now_iso: str,
    decision: dict | None = None,
    exception: dict | None = None,
    observed_adapter_sha: str | None = None,
    observed_plan_digest: str | None = None,
    observed_candidate_digest: str | None = None,
    observed_cred_profile: dict | None = None,
    evidence: list | None = None,
    argv_params: dict | None = None,
    persistence_uncertain: bool = False,
    revoke_after_batch_1: bool = False,
    batches: int = 1,
):
    require(len(grants) == 1, "partial_grant_forbidden")
    grant = grants[0]
    gp = grant["payload"]
    op = gp["operation"]
    c = gp["constraints"]
    gid = grant["grant_id"]

    # Idempotency check
    idem_key = request["idempotency_key"]
    req_fp = request["request_fingerprint"]
    if idem_key in state["idempotency"]:
        prev = state["idempotency"][idem_key]
        require(prev["request_fingerprint"] == req_fp, "request_conflict")
        return prev["receipt"]

    # Request expiry
    now = parse_utc(now_iso)
    require(
        parse_utc(request["issued_at"]) <= now < parse_utc(request["expires_at"]),
        "request_expired",
    )

    # Audience & revocation
    require(gp["audience"] == state["audience"], "audience_mismatch")
    require(gid not in state["revoked_grants"], "grant_revoked")

    # Effect class check against pinned catalog
    known_effects = {
        "reclaims-space-no-delete",
        "deletes-rebuildable",
        "deletes-possibly-unrecoverable",
        "issues-credential",
    }
    require(op["effect_class"] in known_effects, "unknown_effect_class")

    # Verify grant issuer signature under shared signer profile
    issuer_principal, issuer_tuple = verify_proof(
        grant["domain"],
        gp,
        grant["signer_profile"],
        grant["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
    )
    require(issuer_principal == gp["issuer"], "wrong_principal")

    # Policy floor and optional exception
    floor_posture = "at_or_above_floor"
    effective_tuples = list(c["acceptable_assurance_tuples"])
    allowed_lifetimes = {"single_use", "expires", "until_revoked"}
    if op["effect_class"] == "deletes-possibly-unrecoverable":
        allowed_lifetimes = {"single_use", "expires"}
        floor_tuples = [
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
        if exception is not None:
            exc_p = verify_exception(
                exception,
                gp,
                now_iso,
                registry_digest,
                profiles,
                enrolled_keys,
                renderer_keys,
                state["revoked_exceptions"],
                state["exception_uses"],
            )
            if "allowed_lifetime" in exc_p:
                allowed_lifetimes.add(exc_p["allowed_lifetime"])
            if "replacement_assurance_tuples" in exc_p:
                floor_tuples = exc_p["replacement_assurance_tuples"]
            floor_posture = "below_recommended_floor"
        effective_tuples = [t for t in effective_tuples if t in floor_tuples]

    require(c["lifetime"] in allowed_lifetimes, "lifetime_forbidden")
    require(issuer_tuple in effective_tuples, "assurance_insufficient")

    # Lifetime bounds & consumption checks
    review_due = False
    if c["lifetime"] in ("single_use", "expires"):
        require(now < parse_utc(c["expires_at"]), "grant_expired")
    elif c["lifetime"] == "until_revoked":
        review_due = now >= parse_utc(c["review_by"])

    if c["lifetime"] == "single_use":
        require(gid not in state["consumed_single_use"], "grant_already_consumed")
        ep = c["exact_plan"]
        if observed_plan_digest is not None:
            require(observed_plan_digest == ep["plan_digest"], "stale_plan")
        if observed_candidate_digest is not None:
            require(
                observed_candidate_digest == ep["candidate_set_digest"], "stale_plan"
            )

    if "max_uses" in c:
        require(state["grant_uses"].get(gid, 0) < c["max_uses"], "limit_exceeded")

    # Confirmation posture
    if c["confirmation_posture"] == "confirm_each":
        require(decision is not None, "approval_missing")
        verify_decision(
            decision,
            state["audience"],
            now_iso,
            effective_tuples,
            registry_digest,
            profiles,
            enrolled_keys,
            renderer_keys,
            consumed_decisions=state["consumed_decisions"],
        )

    # Operation & credential profile pin checks
    if op["shape"] == "pinned_adapter":
        if observed_adapter_sha is not None:
            require(
                observed_adapter_sha == op["executable_sha256"],
                "adapter_digest_mismatch",
            )
        if argv_params is not None:
            expand_argv(op["argv_template"], argv_params)
    elif (
        op["shape"] == "typed_in_process" and op["effect_class"] == "issues-credential"
    ):
        if observed_cred_profile is not None:
            require(
                observed_cred_profile == op["issued_credential_profile"], "stale_plan"
            )

    # Required evidence
    for req_ev in c.get("required_evidence", []):
        matched = [
            ev
            for ev in (evidence or [])
            if ev.get("provider_id") == req_ev["provider_id"]
            and ev.get("predicate_name") == req_ev["predicate_name"]
            and ev.get("subject_ok", False)
            and ev.get("age_seconds", 999999) <= req_ev["max_age_seconds"]
            and ev.get("satisfied", False)
        ]
        require(bool(matched), "evidence_unsatisfied")

    # Uncertain consumption blocks dispatch
    if persistence_uncertain:
        raise Refusal("persistence_uncertain")

    # Commit durable admission atomically
    if c["lifetime"] == "single_use":
        state["consumed_single_use"].add(gid)
    state["grant_uses"][gid] = state["grant_uses"].get(gid, 0) + 1
    if decision is not None:
        state["consumed_decisions"].add(decision["decision_id"])
    if exception is not None:
        eid = exception["exception_id"]
        state["exception_uses"][eid] = state["exception_uses"].get(eid, 0) + 1

    applied = 0
    withheld = 0
    outcome = "applied"
    reason = None
    for b in range(batches):
        if b > 0 and revoke_after_batch_1:
            state["revoked_grants"].add(gid)
        if gid in state["revoked_grants"]:
            withheld += 1
            outcome = "partially_applied" if applied > 0 else "withheld"
            reason = "grant_revoked"
            break
        applied += 1

    receipt = {
        "outcome": outcome,
        "reason": reason,
        "applied_count": applied,
        "withheld_count": withheld,
        "floor_posture": floor_posture,
        "review_due": review_due,
        "exception_id": exception["exception_id"] if exception is not None else None,
    }
    state["idempotency"][idem_key] = {"request_fingerprint": req_fp, "receipt": receipt}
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
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--below-floor-missing-exception.json",
        ),
    ]
    for sch, dat in reject_pairs:
        require(not shape_file(sch, dat), "schema_reject_accepted:" + dat.name)

    # 4. Behavioral & negative controls across both families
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

    req = strict_load((AD_BASE / "examples/approval-request.json").read_bytes())
    dec_sk = strict_load(
        (AD_BASE / "examples/approval-decision-sk-ssh.json").read_bytes()
    )
    dec_wa = strict_load(
        (AD_BASE / "examples/approval-decision-webauthn.json").read_bytes()
    )
    dec_mach = strict_load(
        (AD_BASE / "examples/approval-decision-machine.json").read_bytes()
    )
    dec_csig = strict_load(
        (AD_BASE / "examples/approval-decision-countersig.json").read_bytes()
    )
    companion = strict_load(
        (AD_BASE / "examples/review-decision-companion.json").read_bytes()
    )
    exc = strict_load((AD_BASE / "examples/policy-exception.json").read_bytes())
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
    hw_up_tuples = hw_uv_tuples + [
        {
            "key_custody": "hardware-backed",
            "user_presence": "verified",
            "user_verification": "unestablished",
        }
    ]
    seat_tuples = [
        {
            "key_custody": "os-managed",
            "user_presence": "not-applicable",
            "user_verification": "not-applicable",
        }
    ]

    # Positive decision verifications (sk-ssh, WebAuthn, machine seat + human countersignature)
    verify_decision(
        dec_sk,
        "resource-broker-prod",
        "2026-12-02T10:05:00Z",
        hw_uv_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        raw_intent_bytes=canonical_json(dec_sk["intent"]),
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
    )
    verify_decision(
        dec_mach,
        "review-journal-service",
        "2026-12-02T13:05:00Z",
        seat_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
    )
    verify_decision(
        dec_csig,
        "review-journal-service",
        "2026-12-02T13:06:00Z",
        hw_up_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
    )
    require(
        companion["decision_ref"]["id"] == dec_mach["decision_id"],
        "companion_decision_link",
    )
    require(
        companion["countersignature_refs"][0]["id"] == dec_csig["decision_id"],
        "companion_countersig_link",
    )

    # Negative decision controls
    # 1. sk-ssh unparsed flags -> unestablished -> assurance_insufficient
    dec_unparsed = copy.deepcopy(dec_sk)
    dec_unparsed["proof"]["flags_parsed"] = False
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

    # 2. Machine signer refused under human-required policy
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

    # 3. Renderer credential attempting to approve -> renderer_unauthorized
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

    # 4. WebAuthn wrong origin -> webauthn_binding_mismatch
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

    # 5. Non-canonical payload bytes -> non_canonical_payload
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

    # 6. Decision expired, audience mismatch, wrong principal, unknown signer profile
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
    dec_wrong_p = copy.deepcopy(dec_sk)
    dec_wrong_p["proof"]["key_id"] = "sk-key-bob-01"
    expect_refusal(
        lambda: verify_decision(
            dec_wrong_p,
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "wrong_principal",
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

    # Trace 1: Exact-plan cleanup run (single_use + pre_authorized)
    st1 = {
        "audience": "cleanup-daemon-01",
        "revoked_grants": set(),
        "revoked_exceptions": set(),
        "consumed_single_use": set(),
        "consumed_decisions": set(),
        "grant_uses": {},
        "exception_uses": {},
        "idempotency": {},
    }
    req1 = {
        "idempotency_key": "idem-cleanup-run-0001",
        "request_fingerprint": "sha256:" + "12" * 32,
        "issued_at": "2026-12-02T09:00:00Z",
        "expires_at": "2026-12-02T10:00:00Z",
    }
    r1 = admit_and_run(
        [ag_exact],
        req1,
        st1,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T09:05:00Z",
        observed_adapter_sha="sha256:" + "dd" * 32,
        observed_plan_digest="sha256:" + "cc" * 32,
        observed_candidate_digest="sha256:" + "bb" * 32,
        argv_params={"min_age_days": 14},
    )
    require(r1["outcome"] == "applied" and r1["applied_count"] == 1, "trace1_applied")
    # Exact duplicate returns original receipt
    r1_dup = admit_and_run(
        [ag_exact],
        req1,
        st1,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T09:06:00Z",
    )
    require(r1_dup == r1, "trace1_idempotent_replay")
    # Changed request under same idempotency key -> request_conflict
    req1_conflict = dict(req1, request_fingerprint="sha256:" + "34" * 32)
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1_conflict,
            st1,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
        ),
        "request_conflict",
        exercised,
    )
    # Second run against consumed single_use -> grant_already_consumed
    req1_second = dict(req1, idempotency_key="idem-cleanup-run-0002")
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1_second,
            st1,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
        ),
        "grant_already_consumed",
        exercised,
    )

    # Fresh state negative controls on Trace 1: stale_plan, adapter_digest_mismatch, unsafe_argv_expansion, request_expired, grant_expired, persistence_uncertain, partial_grant_forbidden, unknown_effect_class
    def fresh_st1():
        return {
            "audience": "cleanup-daemon-01",
            "revoked_grants": set(),
            "revoked_exceptions": set(),
            "consumed_single_use": set(),
            "consumed_decisions": set(),
            "grant_uses": {},
            "exception_uses": {},
            "idempotency": {},
        }

    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            observed_candidate_digest="sha256:" + "00" * 32,
        ),
        "stale_plan",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            observed_adapter_sha="sha256:" + "00" * 32,
        ),
        "adapter_digest_mismatch",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            argv_params={"min_age_days": 9999},
        ),
        "unsafe_argv_expansion",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:05:00Z",
        ),
        "request_expired",
        exercised,
    )
    req1_late = dict(req1, expires_at="2026-12-04T00:00:00Z")
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1_late,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-03T09:00:00Z",
        ),
        "grant_expired",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            persistence_uncertain=True,
        ),
        "persistence_uncertain",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact, ag_exact],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
        ),
        "partial_grant_forbidden",
        exercised,
    )
    ag_bad_eff = copy.deepcopy(ag_exact)
    ag_bad_eff["payload"]["operation"]["effect_class"] = "mystery-effect"
    expect_refusal(
        lambda: admit_and_run(
            [ag_bad_eff],
            req1,
            fresh_st1(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
        ),
        "unknown_effect_class",
        exercised,
    )

    # Trace 2: Credential issuance (expires + confirm_each)
    st2 = {
        "audience": "resource-broker-prod",
        "revoked_grants": set(),
        "revoked_exceptions": set(),
        "consumed_single_use": set(),
        "consumed_decisions": set(),
        "grant_uses": {},
        "exception_uses": {},
        "idempotency": {},
    }
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            req,
            st2,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:02:05Z",
            decision=None,
        ),
        "approval_missing",
        exercised,
    )
    r2 = admit_and_run(
        [ag_issue],
        req,
        st2,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:02:05Z",
        decision=dec_wa,
        observed_cred_profile={
            "id": "write-ticket-profile/v1",
            "digest": "sha256:" + "22" * 32,
        },
    )
    require(r2["outcome"] == "applied", "trace2_applied")
    # Reusing dec_wa for a second run -> approval_replayed
    req2_b = dict(req, idempotency_key="idem-20261202-0002-abcdef")
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            req2_b,
            st2,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:03:00Z",
            decision=dec_wa,
        ),
        "approval_replayed",
        exercised,
    )
    # Second run with fresh decision dec_sk succeeds; third run hits max_uses -> limit_exceeded
    r2_b = admit_and_run(
        [ag_issue],
        req2_b,
        st2,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:03:00Z",
        decision=dec_sk,
    )
    require(r2_b["outcome"] == "applied", "trace2_second_run")
    req2_c = dict(req, idempotency_key="idem-20261202-0003-abcdef")
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            req2_c,
            st2,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:04:00Z",
            decision=dec_sk,
        ),
        "limit_exceeded",
        exercised,
    )

    # Trace 3: Standing until_revoked trim + review_due + mid-batch revocation + evidence_unsatisfied
    st3 = {
        "audience": "maintenance-daemon-01",
        "revoked_grants": set(),
        "revoked_exceptions": set(),
        "consumed_single_use": set(),
        "consumed_decisions": set(),
        "grant_uses": {},
        "exception_uses": {},
        "idempotency": {},
    }
    req3 = {
        "idempotency_key": "idem-trim-run-0001",
        "request_fingerprint": "sha256:" + "56" * 32,
        "issued_at": "2027-03-01T00:00:00Z",
        "expires_at": "2027-03-03T00:00:00Z",
    }
    expect_refusal(
        lambda: admit_and_run(
            [ag_trim],
            req3,
            st3,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2027-03-02T01:00:00Z",
            evidence=[],
        ),
        "evidence_unsatisfied",
        exercised,
    )
    good_ev = [
        {
            "provider_id": "host-storage-monitor",
            "predicate_name": "trim_headroom_bytes_gte",
            "subject_ok": True,
            "age_seconds": 60,
            "satisfied": True,
        }
    ]
    r3 = admit_and_run(
        [ag_trim],
        req3,
        st3,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2027-03-02T01:00:00Z",
        evidence=good_ev,
        revoke_after_batch_1=True,
        batches=2,
    )
    require(
        r3["review_due"] is True
        and r3["outcome"] == "partially_applied"
        and r3["applied_count"] == 1
        and r3["withheld_count"] == 1
        and r3["reason"] == "grant_revoked",
        "trace3_mid_batch_revoke",
    )
    exercised.add("grant_revoked")

    # Trace 4: Destructive floor (lifetime_forbidden) + signed policy exception + negative exception controls
    ag_dest = copy.deepcopy(ag_trim)
    ag_dest["grant_id"] = "grt-dest-exc-001"
    ag_dest["payload"]["grant_id"] = "grt-dest-exc-001"
    ag_dest["payload"]["audience"] = "cleanup-daemon-lab"
    ag_dest["payload"]["operation"]["operation_id"] = "cleanup.prune"
    ag_dest["payload"]["operation"]["effect_class"] = "deletes-possibly-unrecoverable"
    ag_dest["payload"]["operation"]["target"] = {
        "kind": "filesystem",
        "root_id": "root-lab-scratch",
        "relative_name": "scratch/migration/old",
    }
    ag_dest["payload"]["constraints"]["required_evidence"] = []
    ag_dest["proof"]["signature_b64"] = base64.b64encode(
        ("sig:" + domain_digest("3leaps.action-grant.v0", ag_dest["payload"])).encode(
            "ascii"
        )
    ).decode("ascii")

    def fresh_st4():
        return {
            "audience": "cleanup-daemon-lab",
            "revoked_grants": set(),
            "revoked_exceptions": set(),
            "consumed_single_use": set(),
            "consumed_decisions": set(),
            "grant_uses": {},
            "exception_uses": {},
            "idempotency": {},
        }

    req4 = {
        "idempotency_key": "idem-dest-exc-0001",
        "request_fingerprint": "sha256:" + "78" * 32,
        "issued_at": "2026-12-02T00:00:00Z",
        "expires_at": "2026-12-20T00:00:00Z",
    }
    # Default refusal without exception
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_st4(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
        ),
        "lifetime_forbidden",
        exercised,
    )
    # Admitted with valid signed exception -> below_recommended_floor
    r4 = admit_and_run(
        [ag_dest],
        req4,
        fresh_st4(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-05T00:00:00Z",
        exception=exc,
    )
    require(
        r4["outcome"] == "applied"
        and r4["floor_posture"] == "below_recommended_floor"
        and r4["exception_id"] == exc["exception_id"],
        "trace4_exception_admitted",
    )
    # Expired exception
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_st4(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-17T00:00:00Z",
            exception=exc,
        ),
        "exception_expired",
        exercised,
    )
    # Revoked exception
    st4_rev = fresh_st4()
    st4_rev["revoked_exceptions"].add(exc["exception_id"])
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            st4_rev,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            exception=exc,
        ),
        "exception_revoked",
        exercised,
    )
    # Out-of-scope exception
    exc_oos = copy.deepcopy(exc)
    exc_oos["payload"]["operation_id"] = "other.operation"
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_st4(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            exception=exc_oos,
        ),
        "exception_out_of_scope",
        exercised,
    )
    # Insufficiently assured exception (unparsed flags)
    exc_weak = copy.deepcopy(exc)
    exc_weak["proof"]["flags_parsed"] = False
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            req4,
            fresh_st4(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            exception=exc_weak,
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

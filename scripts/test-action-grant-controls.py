#!/usr/bin/env python3
"""Offline schema, RFC 8785 canonical-digest, and semantic controls for approval-decision/v0 and action-grant/v0.

Invocation set (PDR-0006): Python 3 stdlib and goneat JSON Schema validation.
No network requests or instance-selected executable/schema paths are used.
Proof helpers use deterministic synthetic offline bindings (proof_model="synthetic_offline_binding",
runtime_qualification="none") and are not a substitute for live SSHSIG/WebAuthn/Ed25519 verification.
"""

import base64
import copy
import datetime as dt
import hashlib
import hmac
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
AD_BASE = ROOT / "schemas/approval-decision/v0"
AG_BASE = ROOT / "schemas/action-grant/v0"
SIGNER_REGISTRY_PATH = ROOT / "config/approval-decision/signer-profiles.json"
AD_STANDARD = ROOT / "docs/standards/approval-decision-contract.md"
AG_STANDARD = ROOT / "docs/standards/action-grant-contract.md"
RFC8785_SCRIPT = ROOT / "scripts/rfc8785-canonicalize.py"
EVIDENCE_COMPANION_SCHEMA = AD_BASE / "evidence-decision-companion.schema.json"
EVIDENCE_COMPANION_PROFILE_ID = "evidence-decision-companion/v0"
PINNED_CANONDOCS_VERSION = "0.2.0"

CONTRACT_EXCEPTION_MAX_LIFETIME_SECONDS = (
    30 * 86400
)  # 2592000s (frozen contract maximum)
MAX_IJSON_SAFE_INT = (1 << 53) - 1
_UTC_RE = re.compile(
    r"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z\Z"
)
_NEG_ZERO_RE = re.compile(
    r'(?:"(?:\\.|[^"\\])*")|(?P<nz>-0(?:\.0+)?(?:[eE][+-]?[0-9]+)?(?![0-9.eE]))'
)


class Refusal(Exception):
    pass


def require(cond, reason):
    if not cond:
        raise Refusal(reason)


def principal_key(p: dict) -> tuple:
    return (p["kind"], p["scope"], p["id"])


def target_scope_key(t: dict) -> tuple:
    if t["kind"] == "broker":
        return ("broker", t["resolver_type"], t["resolved_identity"])
    return ("filesystem", t["root_id"])


def target_evidence_id(t: dict) -> tuple:
    if t["kind"] == "broker":
        return ("broker", t["resolver_type"], t["resolved_identity"], t["generation"])
    return ("filesystem", t["root_id"], t["relative_name"])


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
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Refusal("non_canonical_payload")
    for m in _NEG_ZERO_RE.finditer(text):
        if m.group("nz") is not None:
            raise Refusal("non_canonical_payload")

    def pairs(items):
        keys = [k for k, _ in items]
        require(len(keys) == len(set(keys)), "non_canonical_payload")
        return dict(items)

    def reject_const(_val):
        raise Refusal("non_canonical_payload")

    try:
        parsed = json.loads(text, object_pairs_hook=pairs, parse_constant=reject_const)
    except (ValueError, RecursionError):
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


SK_SSH_FLAG_UP = 0x01
SK_SSH_FLAG_UV = 0x04
SK_SSH_SYNTH_PARSED_PREFIX = b"SSHSIG-SYNTH\x01"
SK_SSH_SYNTH_UNPARSED_PREFIX = b"SSHSIG-SYNTH\x00"


def synthetic_sign_sk_ssh(
    digest: str, ns: str, key_id: str, flags_byte: int | None
) -> str:
    """Synthetic offline binding helper (not live SSHSIG cryptography).

    Encodes parsed sk-ssh flags (or an unparsed marker) inside the synthetic
    signature bytes so verifiers derive presence/UV solely from parsed
    signature bytes rather than producer-declared JSON booleans.
    """
    if flags_byte is None:
        mac = hashlib.sha256(
            f"sk-ssh|{digest}|{ns}|{key_id}|unparsed".encode("utf-8")
        ).digest()
        return base64.b64encode(SK_SSH_SYNTH_UNPARSED_PREFIX + mac).decode("ascii")
    assert 0 <= flags_byte <= 0xFF
    mac = hashlib.sha256(
        f"sk-ssh|{digest}|{ns}|{key_id}|{flags_byte}".encode("utf-8")
    ).digest()
    return base64.b64encode(
        SK_SSH_SYNTH_PARSED_PREFIX + bytes([flags_byte]) + mac
    ).decode("ascii")


def synthetic_sign_webauthn(auth_data: bytes, client_data: bytes, cred_id: str) -> str:
    """Synthetic offline binding helper (not live WebAuthn ECDSA cryptography)."""
    msg = (
        b"webauthn|"
        + auth_data
        + hashlib.sha256(client_data).digest()
        + b"|"
        + cred_id.encode("utf-8")
    )
    return base64.b64encode(hashlib.sha256(msg).digest()).decode("ascii")


def synthetic_sign_machine(digest: str, key_id: str) -> str:
    """Synthetic offline binding helper (not live Ed25519 cryptography)."""
    msg = f"machine-ed25519|{digest}|{key_id}".encode("utf-8")
    return base64.b64encode(hashlib.sha256(msg).digest()).decode("ascii")


COMPOSITE_PROOF_SUITE_URN = "urn:3leaps:crucible:identity-evidence:proof-suite:mldsa65-ed25519-sha512-rfc10073-strict:v0"
COMPOSITE_KEY_REP_URN = (
    "urn:3leaps:crucible:identity-evidence:key-rep:mldsa65-ed25519-raw:v0"
)
COMPOSITE_SIG_BYTES = 3373
COMPOSITE_SIG_B64_LEN = 4500


def synthetic_sign_machine_composite(digest: str, key_id: str) -> str:
    """Synthetic offline binding helper for 3,373-byte composite signatures (4,500-char padded Base64)."""
    seed = hashlib.sha256(
        f"machine-mldsa65-ed25519-sha512|{digest}|{key_id}".encode("utf-8")
    ).digest()
    buf = bytearray()
    ctr = 0
    while len(buf) < COMPOSITE_SIG_BYTES:
        buf.extend(hashlib.sha256(seed + ctr.to_bytes(4, "big")).digest())
        ctr += 1
    sig_b64 = base64.b64encode(bytes(buf[:COMPOSITE_SIG_BYTES])).decode("ascii")
    assert len(sig_b64) == COMPOSITE_SIG_B64_LEN and sig_b64.endswith("==")
    return sig_b64


def classify_composite_verification(
    suite_id: str,
    permitted_suites: set[str],
    sig_b64: str,
    expected_sig_b64: str,
    context: bytes = b"",
) -> str:
    """Distinctly classify composite verification outcomes (unsupported_suite vs invalid_proof)."""
    if suite_id != COMPOSITE_PROOF_SUITE_URN or suite_id not in permitted_suites:
        return "unsupported_suite"
    if len(context) > 255:
        return "invalid_proof"
    if len(sig_b64) != COMPOSITE_SIG_B64_LEN or not sig_b64.endswith("=="):
        return "invalid_proof"
    try:
        raw = base64.b64decode(sig_b64, validate=True)
    except Exception:
        return "invalid_proof"
    if len(raw) != COMPOSITE_SIG_BYTES:
        return "invalid_proof"
    if sig_b64 != expected_sig_b64:
        return "invalid_proof"
    return "accepted"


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


def compute_execution_subject_digest(
    grant_payload: dict,
    params: dict,
    plan_digest: str | None = None,
    candidate_set_digest: str | None = None,
    batches: int = 1,
    batch_objects: int = 1,
    batch_bytes: int = 0,
) -> str:
    """Run-bound execution subject projection binding grant, resolved params, plan/candidates, and quantities."""
    op = grant_payload["operation"]
    proj = {
        "batch_bytes": batch_bytes,
        "batch_objects": batch_objects,
        "batches": batches,
        "grant_digest": domain_digest("3leaps.action-grant.v0", grant_payload),
        "grant_id": grant_payload["grant_id"],
        "grantee": grant_payload["grantee"],
        "operation_id": op["operation_id"],
        "params": params,
        "policy_ref": grant_payload["constraints"]["policy_ref"],
        "target": op["target"],
    }
    if "issued_credential_profile" in op:
        proj["issued_credential_profile"] = op["issued_credential_profile"]
    if plan_digest is not None:
        proj["plan_digest"] = plan_digest
    if candidate_set_digest is not None:
        proj["candidate_set_digest"] = candidate_set_digest
    return domain_digest("3leaps.action-grant-execution.v0", proj)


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


def evidence_subject_projection(companion: dict) -> dict:
    proj = {
        "action": companion["action"],
        "declared_intent": companion["declared_intent"],
        "endpoint_establishment": companion["endpoint_establishment"],
        "evidence_digest": companion["evidence_digest"],
        "evidence_profile": companion["evidence_profile"],
        "result_class": companion["result_class"],
    }
    if "content_commitment" in companion:
        proj["content_commitment"] = companion["content_commitment"]
    return proj


def compute_evidence_subject_digest(companion: dict) -> str:
    return domain_digest(
        "3leaps.evidence-disposition.v0", evidence_subject_projection(companion)
    )


def derive_deciding_actor_kind(
    signer_profile_id: str, enrollment_entry: dict
) -> str | None:
    """Derive deciding_actor_kind ('human' | 'service' | None) strictly from verified credential profile and unambiguous enrollment."""
    actor_kind = enrollment_entry["principal"]["kind"]
    explicit_actor = enrollment_entry.get("actor_kind")
    if signer_profile_id in ("sk-ssh/v0", "webauthn-es256/v0", "secure-enclave/v0"):
        if actor_kind == "human" or explicit_actor == "human":
            return "human"
        return None
    if signer_profile_id in (
        "machine-ed25519/v0",
        "machine-mldsa65-ed25519-sha512/v0",
    ):
        if actor_kind == "service" or explicit_actor == "service":
            return "service"
        return None
    return None


def evaluate_content_commitment(
    commitment: dict,
    candidate_bytes: bytes,
    evidence_digest: str,
    supported_keyed_profiles: dict,
    held_keys: dict,
    trusted_comparisons: list,
) -> str:
    """Return content_equality ('verified' | 'mismatch' | 'unverified'); raise 'unsupported' for unknown commitment profiles."""
    kind = commitment["kind"]
    if kind == "digest":
        return (
            "verified"
            if sha256_ref(candidate_bytes) == commitment["digest"]
            else "mismatch"
        )
    if kind == "keyed":
        prof = commitment["profile"]
        if (
            prof["id"] not in supported_keyed_profiles
            or supported_keyed_profiles[prof["id"]] != prof["digest"]
        ):
            raise Refusal("unsupported")
        krev = commitment["key_revision"]
        key_lookup = (prof["id"], krev)
        if key_lookup in held_keys:
            expected_val = (
                base64.urlsafe_b64encode(
                    hmac.new(
                        held_keys[key_lookup], candidate_bytes, hashlib.sha256
                    ).digest()
                )
                .rstrip(b"=")
                .decode("ascii")
            )
            return (
                "verified"
                if hmac.compare_digest(expected_val, commitment["value"])
                else "mismatch"
            )
        cand_digest = sha256_ref(candidate_bytes)
        for comp in trusted_comparisons:
            if (
                comp.get("candidate_digest") == cand_digest
                and comp.get("profile") == prof
                and comp.get("key_revision") == krev
                and comp.get("commitment_value") == commitment["value"]
                and comp.get("evidence_digest") == evidence_digest
            ):
                return "verified" if comp.get("matched") is True else "mismatch"
        return "unverified"
    raise Refusal("unsupported")


def check_evidence_disposition_pairing(
    decision_intent: dict | None = None,
    *,
    expected_request: dict | None = None,
    expected_kind: str | None = None,
    expected_companion_profile_digest: str | None = None,
) -> None:
    """Enforce closed bidirectional pairing across decision_kind, purpose, and subject.profile_id."""
    is_ev_expected = expected_kind == "evidence_disposition"
    is_ev_kind = (
        decision_intent is not None
        and decision_intent.get("decision_kind") == "evidence_disposition"
    )
    is_ev_dec_subj = (
        decision_intent is not None
        and decision_intent.get("subject", {}).get("profile_id")
        == EVIDENCE_COMPANION_PROFILE_ID
    )
    is_ev_purpose = (
        expected_request is not None
        and expected_request.get("purpose") == "evidence_disposition"
    )
    is_ev_req_subj = (
        expected_request is not None
        and expected_request.get("subject", {}).get("profile_id")
        == EVIDENCE_COMPANION_PROFILE_ID
    )
    if not (
        is_ev_expected
        or is_ev_kind
        or is_ev_dec_subj
        or is_ev_purpose
        or is_ev_req_subj
    ):
        return

    if expected_kind is not None:
        require(expected_kind == "evidence_disposition", "stale_plan")
    if decision_intent is not None:
        require(is_ev_kind and is_ev_dec_subj, "stale_plan")
        if expected_companion_profile_digest is not None:
            require(
                decision_intent["subject"].get("profile_digest")
                == expected_companion_profile_digest,
                "stale_plan",
            )
    if expected_request is not None:
        require(is_ev_purpose and is_ev_req_subj, "stale_plan")
        if expected_companion_profile_digest is not None:
            require(
                expected_request["subject"].get("profile_digest")
                == expected_companion_profile_digest,
                "stale_plan",
            )


def verify_evidence_disposition(
    companion: dict,
    request: dict,
    decision_wire_bytes: bytes,
    raw_evidence_bytes: bytes,
    endpoint_establishment_bytes: bytes,
    declared_intent_bytes: bytes,
    candidate_content_bytes: bytes,
    expected_audience: str,
    expected_policy_ref: dict,
    expected_companion_profile_digest: str,
    now_iso: str,
    acceptable_tuples: list,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    supported_evidence_profiles: dict,
    supported_keyed_profiles: dict,
    held_keys: dict,
    trusted_comparisons: list,
    approval_delegations: set,
    require_established_actor_kind: bool = True,
    revoked_keys: set | None = None,
    consumed_decisions: set | None = None,
) -> dict:
    """Verify an evidence_disposition request, decision wire envelope, companion, and raw evidence bytes."""
    require("countersignature_refs" not in companion, "stale_plan")
    dec, raw_intent_bytes = extract_signed_member_wire_span(
        decision_wire_bytes, "intent"
    )
    # Inbound unsigned assessment carries zero evidentiary weight and MUST be ignored/recomputed
    dec = {k: v for k, v in dec.items() if k != "assessment"}
    intent = dec["intent"]

    # Mandatory policy_ref and bidirectional pairing across decision_kind, purpose, and subject.profile_id
    check_evidence_disposition_pairing(
        intent,
        expected_request=request,
        expected_kind="evidence_disposition",
        expected_companion_profile_digest=expected_companion_profile_digest,
    )

    require(
        "policy_ref" in request
        and "policy_ref" in intent
        and request["policy_ref"] == expected_policy_ref
        and intent["policy_ref"] == expected_policy_ref,
        "stale_plan",
    )

    # Whole-record decision_ref pin and framed subject_digest check
    require(
        sha256_ref(decision_wire_bytes) == companion["decision_ref"]["digest"]
        and dec["decision_id"] == companion["decision_ref"]["id"],
        "stale_plan",
    )
    expected_subj_digest = compute_evidence_subject_digest(companion)
    require(
        request["subject"]["subject_digest"] == expected_subj_digest
        and intent["subject"]["subject_digest"] == expected_subj_digest,
        "stale_plan",
    )

    # Request freshness and cryptographic decision signature verification
    now_dt = parse_utc(now_iso, "request_expired")
    req_issued = parse_utc(request["issued_at"], "request_expired")
    req_expires = parse_utc(request["expires_at"], "request_expired")
    require(
        req_issued < req_expires and req_issued <= now_dt < req_expires,
        "request_expired",
    )

    verified_actor, obs_tuple, signed_digest = verify_decision(
        dec,
        raw_intent_bytes,
        expected_audience,
        now_iso,
        acceptable_tuples,
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=revoked_keys,
        consumed_decisions=consumed_decisions,
        require_allow=False,
        expected_request=request,
        expected_kind="evidence_disposition",
        approval_delegations=approval_delegations,
    )

    key_id = dec["proof"].get("key_id") or dec["proof"].get("credential_id")
    deciding_actor_kind = derive_deciding_actor_kind(
        dec["signer_profile"]["id"], enrolled_keys[key_id]
    )
    if require_established_actor_kind:
        require(deciding_actor_kind in ("human", "service"), "wrong_principal")

    outcome = intent["outcome"]
    # Asymmetric no_decision rule Part 1: signed no_decision suffices immediately to refuse allow
    if outcome == "allow" and companion["result_class"] == "no_decision":
        raise Refusal("evidence_unsatisfied")

    # Offline raw evidence digest, endpoint_establishment applicability, and pre-evaluation declared_intent checks
    recomputed_ev_digest = sha256_ref(raw_evidence_bytes)
    require(recomputed_ev_digest == companion["evidence_digest"], "stale_plan")

    require(
        sha256_ref(endpoint_establishment_bytes)
        == companion["endpoint_establishment"]["digest"],
        "stale_plan",
    )
    est_doc = strict_load(endpoint_establishment_bytes)
    est_issued = parse_utc(est_doc["issued_at"], "stale_plan")
    est_expires = parse_utc(est_doc["expires_at"], "stale_plan")
    require(
        est_doc.get("audience") == expected_audience
        and est_doc.get("policy_ref") == expected_policy_ref
        and est_issued < est_expires,
        "stale_plan",
    )

    require(
        sha256_ref(declared_intent_bytes) == companion["declared_intent"]["digest"],
        "stale_plan",
    )
    d_intent_doc = strict_load(declared_intent_bytes)
    intent_fixed_dt = parse_utc(d_intent_doc["fixed_at"], "stale_plan")
    require(d_intent_doc.get("action") == companion["action"], "stale_plan")

    # Offline extraction under receiver-pinned evidence_profile
    ev_prof = companion["evidence_profile"]
    if (
        ev_prof["id"] not in supported_evidence_profiles
        or supported_evidence_profiles[ev_prof["id"]]["digest"] != ev_prof["digest"]
    ):
        raise Refusal("unsupported")
    extractor = supported_evidence_profiles[ev_prof["id"]]["extract"]
    extracted = extractor(raw_evidence_bytes)
    eval_dt = parse_utc(extracted["evaluated_at"], "stale_plan")
    require(
        est_issued <= eval_dt < est_expires and intent_fixed_dt <= eval_dt,
        "stale_plan",
    )

    # Duplicate commitment consistency across companion, extracted evidence, and pre-evaluation declared_intent
    extracted_comm = extracted.get("content_commitment")
    direct_comm = companion.get("content_commitment")
    require(extracted_comm is not None or direct_comm is not None, "stale_plan")
    if extracted_comm is not None and direct_comm is not None:
        require(extracted_comm == direct_comm, "stale_plan")
    authoritative_comm = direct_comm if direct_comm is not None else extracted_comm
    require(
        "content_commitment" in d_intent_doc
        and d_intent_doc["content_commitment"] == authoritative_comm,
        "stale_plan",
    )

    # Asymmetric no_decision rule Part 2: offline result_class verification
    if outcome == "allow":
        require(
            extracted["result_class"] == "affirmative"
            and companion["result_class"] == "affirmative",
            "evidence_unsatisfied",
        )
    else:
        require(
            extracted["result_class"] == companion["result_class"],
            "stale_plan",
        )

    content_equality = evaluate_content_commitment(
        authoritative_comm,
        candidate_content_bytes,
        recomputed_ev_digest,
        supported_keyed_profiles,
        held_keys,
        trusted_comparisons,
    )
    if content_equality == "mismatch":
        raise Refusal("stale_plan")
    if content_equality == "unverified":
        raise Refusal("insufficient_evidence")

    return {
        "eligible": outcome == "allow",
        "outcome": outcome,
        "verified_actor": verified_actor,
        "deciding_actor_kind": deciding_actor_kind,
        "content_equality": content_equality,
        "assurance": obs_tuple,
        "signed_digest": signed_digest,
    }


def run_canondocs_jcs_crosstest(
    jcs_objects: list[tuple[str, object]],
    *,
    canondocs_bin_override: str | None = None,
    in_ci_override: bool | None = None,
) -> tuple[str, int]:
    """Cross-test canonical JSON bytes against scripts/rfc8785-canonicalize.py and pinned canondocs 0.2.0."""
    with tempfile.TemporaryDirectory() as jcs_tmp_dir:
        in_path = pathlib.Path(jcs_tmp_dir) / "input.json"
        for label, obj in jcs_objects:
            want = jcs_canonical(obj)
            in_path.write_bytes(
                json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
            )
            res_wit = subprocess.run(
                [sys.executable, str(RFC8785_SCRIPT), str(in_path)],
                capture_output=True,
                timeout=15,
            )
            require(
                res_wit.returncode == 0 and res_wit.stdout == want,
                f"rfc8785_witness_mismatch:{label}",
            )

        in_ci = (
            in_ci_override
            if in_ci_override is not None
            else (
                os.environ.get("CI", "").strip().lower() in ("1", "true")
                or os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
            )
        )
        if canondocs_bin_override is not None:
            canondocs_bin = canondocs_bin_override or None
        else:
            canondocs_bin = os.environ.get(
                "THREELEAPS_CRUCIBLE_CANONDOCS_BIN"
            ) or shutil.which("canondocs")

        if not canondocs_bin:
            if in_ci:
                raise Refusal("canondocs_missing_in_ci")
            print(
                f"SKIPPED: canondocs {PINNED_CANONDOCS_VERSION} JCS cross-test "
                "(binary not installed locally; required in CI)",
                file=sys.stderr,
            )
            return "skipped", 0

        canondocs_cmd = (
            [sys.executable, canondocs_bin]
            if canondocs_bin.endswith(".py")
            else [canondocs_bin]
        )
        ver_proc = subprocess.run(
            [*canondocs_cmd, "version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        got_ver = ver_proc.stdout.splitlines()[0].strip() if ver_proc.stdout else ""
        require(
            ver_proc.returncode == 0
            and got_ver == f"canondocs {PINNED_CANONDOCS_VERSION}",
            f"canondocs_version_mismatch:{got_ver}",
        )

        checked = 0
        for label, obj in jcs_objects:
            want = jcs_canonical(obj)
            in_path.write_bytes(
                json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
            )
            proc = subprocess.run(
                [*canondocs_cmd, "jcs", str(in_path)],
                capture_output=True,
                timeout=15,
            )
            require(
                proc.returncode == 0 and proc.stdout == want,
                f"canondocs_jcs_mismatch:{label}",
            )
            checked += 1
    return "verified", checked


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


_JSON_WS_RE = re.compile(r"[ \t\r\n]*")


def extract_signed_member_wire_span(
    raw_wire: bytes, member_key: str
) -> tuple[dict, bytes]:
    """Parse a wire envelope strictly and extract the exact original UTF-8 byte span
    ({ through } inclusive, excluding outer whitespace) of top-level member_key."""
    parsed = strict_load(raw_wire)
    require(
        isinstance(parsed, dict)
        and member_key in parsed
        and isinstance(parsed[member_key], dict),
        "non_canonical_payload",
    )
    text = raw_wire.decode("utf-8")
    decoder = json.JSONDecoder()
    pos = _JSON_WS_RE.match(text, 0).end()
    require(pos < len(text) and text[pos] == "{", "non_canonical_payload")
    pos += 1
    while True:
        pos = _JSON_WS_RE.match(text, pos).end()
        require(pos < len(text) and text[pos] != "}", "non_canonical_payload")
        key, key_end = decoder.raw_decode(text, pos)
        require(isinstance(key, str), "non_canonical_payload")
        pos = _JSON_WS_RE.match(text, key_end).end()
        require(pos < len(text) and text[pos] == ":", "non_canonical_payload")
        val_start = _JSON_WS_RE.match(text, pos + 1).end()
        _, val_end = decoder.raw_decode(text, val_start)
        if key == member_key:
            require(
                text[val_start] == "{" and text[val_end - 1] == "}",
                "non_canonical_payload",
            )
            byte_start = len(text[:val_start].encode("utf-8"))
            byte_end = len(text[:val_end].encode("utf-8"))
            return parsed, bytes(raw_wire[byte_start:byte_end])
        pos = _JSON_WS_RE.match(text, val_end).end()
        require(pos < len(text) and text[pos] == ",", "non_canonical_payload")
        pos += 1


def load_signer_registry_bytes(raw: bytes):
    reg = strict_load(raw)
    profiles = {}
    seen_ids = set()
    for p in reg.get("profiles", []):
        pid = p["profile_id"]
        require(pid not in seen_ids, "unknown_signer_profile")
        seen_ids.add(pid)
        profiles[pid] = p
    for p in reg.get("reserved_profiles", []):
        pid = p["profile_id"]
        require(pid not in seen_ids, "unknown_signer_profile")
        seen_ids.add(pid)
    return reg, sha256_ref(raw), profiles


def load_signer_registry():
    return load_signer_registry_bytes(SIGNER_REGISTRY_PATH.read_bytes())


def verify_proof(
    domain: str,
    signed_obj: dict,
    raw_signed_bytes: bytes,
    signer_profile_pin: dict,
    proof: dict,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_keys: set | None = None,
    expected_origin: str = "https://approvals.example.invalid",
    expected_rp_id: str = "approvals.example.invalid",
):
    """Verify mandatory canonical raw bytes, signer profile, enrollment/revocation, synthetic proof binding, and assurance."""
    require(isinstance(raw_signed_bytes, (bytes, bytearray)), "non_canonical_payload")
    parsed_raw = strict_load(bytes(raw_signed_bytes))
    require(
        parsed_raw == signed_obj
        and bytes(raw_signed_bytes) == jcs_canonical(signed_obj),
        "non_canonical_payload",
    )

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
        require(
            not any(
                k in proof
                for k in ("flags_parsed", "user_present_flag", "user_verified_flag")
            ),
            "wrong_principal",
        )
        try:
            sig_raw = base64.b64decode(proof["signature_b64"], validate=True)
        except Exception:
            raise Refusal("wrong_principal")
        if (
            sig_raw.startswith(SK_SSH_SYNTH_PARSED_PREFIX)
            and len(sig_raw) == len(SK_SSH_SYNTH_PARSED_PREFIX) + 1 + 32
        ):
            flags_byte = sig_raw[len(SK_SSH_SYNTH_PARSED_PREFIX)]
            expected_sig = synthetic_sign_sk_ssh(
                expected_digest, proof["namespace"], key_id, flags_byte
            )
            require(proof["signature_b64"] == expected_sig, "wrong_principal")
            up = "verified" if (flags_byte & SK_SSH_FLAG_UP) else "unestablished"
            uv = "verified" if (flags_byte & SK_SSH_FLAG_UV) else "unestablished"
        elif (
            sig_raw.startswith(SK_SSH_SYNTH_UNPARSED_PREFIX)
            and len(sig_raw) == len(SK_SSH_SYNTH_UNPARSED_PREFIX) + 32
        ):
            expected_sig = synthetic_sign_sk_ssh(
                expected_digest, proof["namespace"], key_id, None
            )
            require(proof["signature_b64"] == expected_sig, "wrong_principal")
            up = "unestablished"
            uv = "unestablished"
        else:
            raise Refusal("wrong_principal")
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
        expected_sig = synthetic_sign_webauthn(auth_raw, client_raw, key_id)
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
        expected_sig = synthetic_sign_machine(expected_digest, key_id)
        require(proof["signature_b64"] == expected_sig, "wrong_principal")
        tuple_obs = {
            "key_custody": enrollment["key_custody"],
            "user_presence": "not-applicable",
            "user_verification": "not-applicable",
        }
    elif proof["kind"] == "machine_mldsa65_ed25519_sha512":
        sig_b64 = proof["signature_b64"]
        require(
            len(sig_b64) == COMPOSITE_SIG_B64_LEN and sig_b64.endswith("=="),
            "wrong_principal",
        )
        raw_sig = base64.b64decode(sig_b64, validate=True)
        require(len(raw_sig) == COMPOSITE_SIG_BYTES, "wrong_principal")
        expected_sig = synthetic_sign_machine_composite(expected_digest, key_id)
        require(sig_b64 == expected_sig, "wrong_principal")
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
    raw_intent_bytes: bytes,
    expected_audience: str,
    now_iso: str,
    acceptable_tuples: list,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_keys: set | None = None,
    consumed_decisions: set | None = None,
    require_allow: bool = False,
    expected_request: dict | None = None,
    expected_kind: str | None = None,
    approval_delegations: set | None = None,
):
    intent = decision["intent"]
    require(decision["decision_id"] == intent["decision_id"], "wrong_principal")
    require(intent["audience"] == expected_audience, "audience_mismatch")
    check_evidence_disposition_pairing(
        intent,
        expected_request=expected_request,
        expected_kind=expected_kind,
    )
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
        raw_intent_bytes,
        decision["signer_profile"],
        decision["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=revoked_keys,
    )
    if consumed_decisions is not None:
        require(signed_digest not in consumed_decisions, "approval_replayed")
    require(principal == intent["intended_approver"], "wrong_principal")
    if approval_delegations is not None:
        require(
            (principal_key(principal), expected_audience, intent["decision_kind"])
            in approval_delegations,
            "wrong_principal",
        )
    require(obs_tuple in acceptable_tuples, "assurance_insufficient")
    return principal, obs_tuple, signed_digest


def verify_review_companion(
    companion: dict,
    decision_bytes: bytes,
    raw_decision_intent_bytes: bytes,
    countersig_blobs: dict,
    review_authority: dict,
    now_iso: str,
    seat_tuples: list,
    human_tuples: list,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    revoked_keys: set | None = None,
):
    expected_subj_digest = compute_review_subject_digest(companion)
    require(
        sha256_ref(decision_bytes) == companion["decision_ref"]["digest"], "stale_plan"
    )
    dec = strict_load(decision_bytes)
    require(dec["decision_id"] == companion["decision_ref"]["id"], "stale_plan")
    check_evidence_disposition_pairing(
        dec["intent"],
        expected_kind="review_disposition",
    )
    require(
        dec["intent"]["subject"].get("profile_id") == "review-decision-companion/v0"
        and dec["intent"]["subject"]["subject_digest"] == expected_subj_digest,
        "stale_plan",
    )
    seat_actor, _, _ = verify_decision(
        dec,
        raw_decision_intent_bytes,
        "review-journal-service",
        now_iso,
        seat_tuples,
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=revoked_keys,
        require_allow=True,
        expected_kind="review_disposition",
    )
    require(seat_actor == companion["participant"], "wrong_principal")
    seat_scope = (
        companion["repository_id"],
        companion["seat"],
        companion["gate"],
        principal_key(seat_actor),
    )
    require(seat_scope in review_authority["authorized_seats"], "wrong_principal")

    declared_refs = companion.get("countersignature_refs", [])
    if review_authority.get("require_countersignature"):
        require(len(declared_refs) >= 1, "approval_missing")
    seen_humans = set()
    for cref in declared_refs:
        cid = cref["id"]
        require(cid in countersig_blobs, "approval_missing")
        cbytes, raw_cintent_bytes = countersig_blobs[cid]
        require(sha256_ref(cbytes) == cref["digest"], "stale_plan")
        cdec = strict_load(cbytes)
        require(cdec["decision_id"] == cid, "stale_plan")
        check_evidence_disposition_pairing(
            cdec["intent"],
            expected_kind="review_countersignature",
        )
        require(
            cdec["intent"]["subject"].get("profile_id")
            == "review-decision-companion/v0"
            and cdec["intent"]["subject"]["subject_digest"] == expected_subj_digest,
            "stale_plan",
        )
        human_actor, _, _ = verify_decision(
            cdec,
            raw_cintent_bytes,
            "review-journal-service",
            now_iso,
            human_tuples,
            registry_digest,
            profiles,
            enrolled_keys,
            renderer_keys,
            revoked_keys=revoked_keys,
            require_allow=True,
            expected_kind="review_countersignature",
        )
        hk = principal_key(human_actor)
        require(
            human_actor["kind"] == "human"
            and hk != principal_key(seat_actor)
            and hk not in seen_humans
            and (companion["repository_id"], companion["gate"], hk)
            in review_authority["authorized_countersigners"],
            "wrong_principal",
        )
        seen_humans.add(hk)


def verify_exception_from_bytes(
    exc_raw_bytes: bytes | None,
    raw_exc_payload_bytes: bytes | None,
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
    exc_ref = grant_payload["constraints"].get("exception_ref")
    require(
        exc_ref is not None
        and exc_raw_bytes is not None
        and raw_exc_payload_bytes is not None,
        "exception_out_of_scope",
    )
    require(sha256_ref(exc_raw_bytes) == exc_ref["digest"], "exception_out_of_scope")
    exc = strict_load(exc_raw_bytes)
    p = exc["payload"]
    require(
        exc["exception_id"] == p["exception_id"] == exc_ref["id"],
        "exception_out_of_scope",
    )
    require(p["exception_id"] not in revoked_exceptions, "exception_revoked")

    now = parse_utc(now_iso, "exception_expired")
    issued = parse_utc(p["issued_at"], "exception_expired")
    expires = parse_utc(p["expires_at"], "exception_expired")
    policy_exc_life = trusted_policy.get(
        "exception_max_lifetime_seconds", CONTRACT_EXCEPTION_MAX_LIFETIME_SECONDS
    )
    require(
        isinstance(policy_exc_life, int)
        and not isinstance(policy_exc_life, bool)
        and policy_exc_life > 0,
        "exception_expired",
    )
    max_exc_life = min(policy_exc_life, CONTRACT_EXCEPTION_MAX_LIFETIME_SECONDS)
    require(
        issued < expires
        and issued <= now < expires
        and (expires - issued) <= dt.timedelta(seconds=max_exc_life),
        "exception_expired",
    )
    op = grant_payload["operation"]
    c = grant_payload["constraints"]
    target = op["target"]
    tscope = p["target_scope"]
    if tscope["kind"] == "broker":
        require("path_prefix" not in tscope, "exception_out_of_scope")
    scope_ok = (
        p["policy_ref"] == trusted_policy["policy_ref"]
        and p["policy_ref"] == c["policy_ref"]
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
        scope_ok = (
            tscope.get("resolver_type") == target["resolver_type"]
            and target["resolved_identity"] == tscope["scope_id"]
        )
    require(scope_ok, "exception_out_of_scope")

    trusted_floor = trusted_policy["destructive_floor"]
    require(p["original_floor"] == trusted_floor, "exception_insufficient_assurance")

    issuer, obs_tuple, _ = verify_proof(
        exc["domain"],
        p,
        raw_exc_payload_bytes,
        exc["signer_profile"],
        exc["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=revoked_keys,
    )
    require(
        issuer == p["issuer"]
        and (principal_key(issuer), grant_payload["audience"], p["policy_ref"]["id"])
        in trusted_policy["policy_officers"],
        "wrong_principal",
    )
    require(
        obs_tuple in trusted_floor["acceptable_assurance_tuples"],
        "exception_insufficient_assurance",
    )
    used = exception_uses.get(p["exception_id"], 0)
    if "max_uses" in p:
        require(used < p["max_uses"], "limit_exceeded")
    return exc, p


def _same_typed_scalar(a, b) -> bool:
    return type(a) is type(b) and a == b


def expand_argv(
    template: list,
    params: dict,
    allowed_parameters: dict | None,
    expected_grammar: list,
) -> list:
    require(len(template) == len(expected_grammar), "unsafe_argv_expansion")
    out = []
    used_slots = set()
    for elem, (g_kind, g_val) in zip(template, expected_grammar):
        if g_kind == "literal":
            require(
                elem["kind"] == "literal" and elem["value"] == g_val,
                "unsafe_argv_expansion",
            )
            out.append(elem["value"])
        else:
            require(
                elem["kind"] == "placeholder" and elem["slot_id"] == g_val,
                "unsafe_argv_expansion",
            )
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
                require(
                    any(_same_typed_scalar(val, a) for a in elem["allowlist"]),
                    "unsafe_argv_expansion",
                )
            out.append(str(val))
    require(set(params.keys()) == used_slots, "unsafe_argv_expansion")
    if allowed_parameters is not None:
        for k, allowed_val in allowed_parameters.items():
            require(
                k in used_slots and _same_typed_scalar(params[k], allowed_val),
                "unsafe_argv_expansion",
            )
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
                pp = req_ev.get("predicate_params") or {}
                min_bytes = pp.get("min_bytes")
                obs_bytes = ev.get("observed_headroom_bytes")
                if (
                    isinstance(min_bytes, int)
                    and not isinstance(min_bytes, bool)
                    and min_bytes >= 0
                    and isinstance(obs_bytes, int)
                    and not isinstance(obs_bytes, bool)
                    and obs_bytes >= min_bytes
                ):
                    matched = True
                    break
        require(matched, "evidence_unsatisfied")


def _check_observations(op: dict, c: dict, obs: dict):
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
    elif op["target"]["kind"] == "filesystem":
        require(
            obs.get("filesystem_root_id") == op["target"]["root_id"]
            and obs.get("filesystem_relative_name") == op["target"]["relative_name"]
            and obs.get("filesystem_contained") is True,
            "stale_plan",
        )
    if op["shape"] == "pinned_adapter":
        require(
            obs.get("executable_sha256") == op["executable_sha256"],
            "adapter_digest_mismatch",
        )
    elif op["shape"] == "typed_in_process":
        require(
            obs.get("implementation_id") == op["implementation_id"]
            and obs.get("implementation_version") == op["implementation_version"],
            "adapter_digest_mismatch",
        )
        if "implementation_digest" in op:
            require(
                obs.get("implementation_digest") == op["implementation_digest"],
                "adapter_digest_mismatch",
            )
        if op["effect_class"] == "issues-credential":
            require(
                obs.get("issued_credential_profile") == op["issued_credential_profile"],
                "stale_plan",
            )


def _check_current_eligibility(
    grant: dict,
    raw_grant_payload_bytes: bytes,
    request: dict,
    state: dict,
    trusted_policy: dict,
    registry_digest: str,
    profiles: dict,
    enrolled_keys: dict,
    renderer_keys: set,
    now_dt: dt.datetime,
    now_iso: str,
    obs: dict,
    cur_evidence: list,
    argv_params: dict | None,
    batches: int,
    batch_objects: int,
    batch_bytes: int,
    surface_assurance_tuples: list | None,
    exception_raw_bytes: bytes | None,
    raw_exception_payload_bytes: bytes | None,
    decision: dict | None,
    raw_decision_intent_bytes: bytes | None,
    needs_confirm: bool,
    check_exception_uses: bool,
):
    gp = grant["payload"]
    op = gp["operation"]
    c = gp["constraints"]
    gid = gp["grant_id"]

    require(c["policy_ref"] == trusted_policy["policy_ref"], "stale_plan")
    require(gp["audience"] == state["audience"], "audience_mismatch")
    check_evidence_disposition_pairing(
        decision["intent"] if decision is not None else None,
        expected_request=request,
        expected_kind="action_grant_confirmation",
    )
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
    if op["shape"] == "pinned_adapter":
        require(
            op["executable_sha256"] in cat_entry["allowed_executables"],
            "adapter_digest_mismatch",
        )
    else:
        require(
            (op["implementation_id"], op["implementation_version"])
            in cat_entry["allowed_implementations"],
            "adapter_digest_mismatch",
        )
        allowed_in_keys = cat_entry.get("allowed_input_keys")
        if allowed_in_keys is not None:
            require(
                set(op["inputs"].keys()) <= allowed_in_keys, "unsafe_argv_expansion"
            )
    tscope_k = target_scope_key(op["target"])
    require(tscope_k in cat_entry["allowed_targets"], "unknown_effect_class")

    issuer_principal, issuer_tuple, _ = verify_proof(
        grant["domain"],
        gp,
        raw_grant_payload_bytes,
        grant["signer_profile"],
        grant["proof"],
        registry_digest,
        profiles,
        enrolled_keys,
        renderer_keys,
        revoked_keys=state["revoked_keys"],
    )
    require(issuer_principal == gp["issuer"], "wrong_principal")
    deleg_key = (
        principal_key(issuer_principal),
        gp["audience"],
        op_id,
        tscope_k,
        principal_key(gp["grantee"]),
    )
    require(deleg_key in trusted_policy["delegations"], "wrong_principal")

    g_issued = parse_utc(gp["issued_at"], "grant_expired")
    require(g_issued <= now_dt, "grant_expired")
    review_due = False
    if c["lifetime"] in ("single_use", "expires"):
        g_expires = parse_utc(c["expires_at"], "grant_expired")
        require(
            g_issued < g_expires
            and (g_expires - g_issued).total_seconds()
            <= trusted_policy["max_grant_lifetime_seconds"]
            and now_dt < g_expires,
            "grant_expired",
        )
    elif c["lifetime"] == "until_revoked":
        g_review = parse_utc(c["review_by"], "grant_expired")
        require(
            g_issued < g_review
            and (g_review - g_issued).total_seconds()
            <= trusted_policy["max_review_horizon_seconds"],
            "grant_expired",
        )
        review_due = now_dt >= g_review

    effective_tuples = [
        t
        for t in c["acceptable_assurance_tuples"]
        if t in trusted_policy["acceptable_assurance_tuples"]
    ]
    if surface_assurance_tuples is not None:
        effective_tuples = [
            t for t in effective_tuples if t in surface_assurance_tuples
        ]

    floor_posture = "at_or_above_floor"
    exc_payload = None
    has_exc_ref = "exception_ref" in c
    if op["effect_class"] == "deletes-possibly-unrecoverable":
        trusted_floor = trusted_policy["destructive_floor"]
        forbidden = set(trusted_floor["forbidden_lifetimes"])
        allowed_pairs = {
            pair
            for pair in {
                ("single_use", "pre_authorized"),
                ("single_use", "confirm_each"),
                ("expires", "confirm_each"),
            }
            if pair[0] not in forbidden
        }
        floor_tuples = list(trusted_floor["acceptable_assurance_tuples"])
        if has_exc_ref or exception_raw_bytes is not None:
            uses_map = state["exception_uses"] if check_exception_uses else {}
            _, exc_payload = verify_exception_from_bytes(
                exception_raw_bytes,
                raw_exception_payload_bytes,
                gp,
                trusted_policy,
                now_iso,
                registry_digest,
                profiles,
                enrolled_keys,
                renderer_keys,
                state["revoked_keys"],
                state["revoked_exceptions"],
                uses_map,
            )
            if "allowed_lifetime" in exc_payload:
                al = exc_payload["allowed_lifetime"]
                allowed_pairs.add((al, "confirm_each"))
            if "replacement_assurance_tuples" in exc_payload:
                floor_tuples = exc_payload["replacement_assurance_tuples"]
            floor_posture = "below_recommended_floor"
        require(
            (c["lifetime"], c["confirmation_posture"]) in allowed_pairs,
            "lifetime_forbidden",
        )
        effective_tuples = [t for t in effective_tuples if t in floor_tuples]
    else:
        require(
            not has_exc_ref and exception_raw_bytes is None, "exception_out_of_scope"
        )

    require(issuer_tuple in effective_tuples, "assurance_insufficient")

    # Enforce trusted argv grammar & constrained parameter survival at admission AND every batch
    if op["shape"] == "pinned_adapter":
        expand_argv(
            op["argv_template"],
            argv_params or {},
            c.get("allowed_parameters"),
            cat_entry["expected_argv_grammar"],
        )
    elif op["shape"] == "typed_in_process" and "allowed_parameters" in c:
        for k, allowed_val in c["allowed_parameters"].items():
            require(
                k in op["inputs"] and _same_typed_scalar(op["inputs"][k], allowed_val),
                "unsafe_argv_expansion",
            )

    if needs_confirm and decision is not None:
        effective_params = (
            (argv_params or {}) if op["shape"] == "pinned_adapter" else op["inputs"]
        )
        expected_subj_profile = (
            op["issued_credential_profile"]
            if op["effect_class"] == "issues-credential"
            else op["operation_profile"]
        )
        expected_exec_subj = compute_execution_subject_digest(
            gp,
            effective_params,
            plan_digest=obs.get("plan_digest"),
            candidate_set_digest=obs.get("candidate_set_digest"),
            batches=batches,
            batch_objects=batch_objects,
            batch_bytes=batch_bytes,
        )
        require(
            request.get("policy_ref") == trusted_policy["policy_ref"]
            and request["subject"]["profile_id"] == expected_subj_profile["id"]
            and request["subject"]["profile_digest"] == expected_subj_profile["digest"]
            and request["subject"]["subject_digest"] == expected_exec_subj,
            "stale_plan",
        )
        verify_decision(
            decision,
            raw_decision_intent_bytes,
            state["audience"],
            now_iso,
            effective_tuples,
            registry_digest,
            profiles,
            enrolled_keys,
            renderer_keys,
            revoked_keys=state["revoked_keys"],
            require_allow=True,
            expected_request=request,
            expected_kind="action_grant_confirmation",
            approval_delegations=trusted_policy["approval_delegations"],
        )

    _check_observations(op, c, obs)
    verify_evidence(
        c.get("required_evidence", []),
        cur_evidence,
        target_evidence_id(op["target"]),
        now_dt,
    )
    return cat_entry, effective_tuples, floor_posture, exc_payload, review_due


def admit_and_run(
    grants: list,
    raw_grant_payload_bytes: bytes,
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
    raw_decision_intent_bytes: bytes | None = None,
    exception_raw_bytes: bytes | None = None,
    raw_exception_payload_bytes: bytes | None = None,
    observations: dict | None = None,
    evidence: list | None = None,
    argv_params: dict | None = None,
    persistence_uncertain: bool = False,
    batch_hooks: list | None = None,
    batches: int = 1,
    batch_objects: int = 1,
    batch_bytes: int = 0,
    surface_confirmation: str = "inherit",
    surface_assurance_tuples: list | None = None,
):
    require(len(grants) == 1, "partial_grant_forbidden")
    require(
        isinstance(batches, int)
        and not isinstance(batches, bool)
        and batches >= 1
        and isinstance(batch_objects, int)
        and not isinstance(batch_objects, bool)
        and batch_objects >= 1
        and isinstance(batch_bytes, int)
        and not isinstance(batch_bytes, bool)
        and batch_bytes >= 0,
        "limit_exceeded",
    )
    grant = grants[0]
    gp = grant["payload"]
    op = gp["operation"]
    c = gp["constraints"]
    gid = gp["grant_id"]
    require(grant["grant_id"] == gid, "wrong_principal")
    if op["effect_class"] == "issues-credential":
        require(
            batches == 1 and batch_objects == 1 and batch_bytes == 0,
            "limit_exceeded",
        )

    require(caller_grantee == gp["grantee"], "wrong_principal")
    recomputed_fp = compute_request_fingerprint(request)
    require(request["request_fingerprint"] == recomputed_fp, "request_conflict")
    grant_digest = domain_digest("3leaps.action-grant.v0", gp)
    effective_params = (
        (argv_params or {}) if op["shape"] == "pinned_adapter" else op["inputs"]
    )
    exec_idem_fp = (
        recomputed_fp,
        grant_digest,
        principal_key(caller_grantee),
        jcs_canonical(effective_params),
        batches,
        batch_objects,
        batch_bytes,
    )
    idem_key = request["idempotency_key"]

    lock = state.setdefault("lock", threading.Lock())
    with lock:
        if idem_key in state["idempotency"]:
            prev = state["idempotency"][idem_key]
            require(prev["exec_idem_fp"] == exec_idem_fp, "request_conflict")
            if prev["state"] == "uncertain":
                raise Refusal("persistence_uncertain")
            return prev["receipt"]

        now = parse_utc(now_iso, "request_expired")
        req_issued = parse_utc(request["issued_at"], "request_expired")
        req_expires = parse_utc(request["expires_at"], "request_expired")
        require(
            req_issued < req_expires and req_issued <= now < req_expires,
            "request_expired",
        )

        needs_confirm = (
            c["confirmation_posture"] == "confirm_each"
            or surface_confirmation == "required"
        )
        if needs_confirm and surface_confirmation == "forbidden":
            raise Refusal("approval_missing")

        obs = dict(observations or {})
        cur_evidence = list(evidence or [])

        # Full eligibility check at admission
        cat_entry, effective_tuples, floor_posture, exc_payload, review_due = (
            _check_current_eligibility(
                grant,
                raw_grant_payload_bytes,
                request,
                state,
                trusted_policy,
                registry_digest,
                profiles,
                enrolled_keys,
                renderer_keys,
                now,
                now_iso,
                obs,
                cur_evidence,
                argv_params,
                batches,
                batch_objects,
                batch_bytes,
                surface_assurance_tuples,
                exception_raw_bytes,
                raw_exception_payload_bytes,
                None,
                None,
                False,
                check_exception_uses=True,
            )
        )

        # Unresolved uncertain-consumption barriers block conflicting admissions under ANY key
        require(
            gid not in state.setdefault("uncertain_grants", set()),
            "persistence_uncertain",
        )

        # Single-use consumption & limits
        if c["lifetime"] == "single_use":
            require(gid not in state["consumed_single_use"], "grant_already_consumed")
        limits = c["limits"]
        if "max_uses" in c:
            require(state["grant_uses"].get(gid, 0) < c["max_uses"], "limit_exceeded")
        win_sec = limits["window_seconds"]
        prior_in_window = 0
        for t in state["run_timestamps"].get(gid, []):
            age = (now - t).total_seconds()
            if age < 0:
                raise Refusal("limit_exceeded")
            if 0 <= age < win_sec:
                prior_in_window += 1
        require(prior_in_window < limits["runs_per_window"], "limit_exceeded")
        require(batch_objects <= limits["batch_size_max"], "limit_exceeded")
        if "max_objects_per_run" in limits:
            require(
                batches * batch_objects <= limits["max_objects_per_run"],
                "limit_exceeded",
            )
        if "max_run_bytes" in limits:
            require(
                batches * batch_bytes <= int(limits["max_run_bytes"]), "limit_exceeded"
            )

        # Confirmation decision bound to resolved run subject + subject profile pin
        consumed_dec_digest = None
        if needs_confirm:
            require(
                decision is not None and raw_decision_intent_bytes is not None,
                "approval_missing",
            )
            expected_subj_profile = (
                op["issued_credential_profile"]
                if op["effect_class"] == "issues-credential"
                else op["operation_profile"]
            )
            expected_exec_subj = compute_execution_subject_digest(
                gp,
                effective_params,
                plan_digest=obs.get("plan_digest"),
                candidate_set_digest=obs.get("candidate_set_digest"),
                batches=batches,
                batch_objects=batch_objects,
                batch_bytes=batch_bytes,
            )
            require(
                request.get("policy_ref") == trusted_policy["policy_ref"]
                and request["subject"]["profile_id"] == expected_subj_profile["id"]
                and request["subject"]["profile_digest"]
                == expected_subj_profile["digest"]
                and request["subject"]["subject_digest"] == expected_exec_subj,
                "stale_plan",
            )
            _, _, consumed_dec_digest = verify_decision(
                decision,
                raw_decision_intent_bytes,
                state["audience"],
                now_iso,
                effective_tuples,
                registry_digest,
                profiles,
                enrolled_keys,
                renderer_keys,
                revoked_keys=state["revoked_keys"],
                consumed_decisions=state["consumed_decisions"],
                require_allow=True,
                expected_request=request,
                expected_kind="action_grant_confirmation",
                approval_delegations=trusted_policy["approval_delegations"],
            )
            require(
                consumed_dec_digest
                not in state.setdefault("uncertain_decisions", set()),
                "persistence_uncertain",
            )

        # Uncertain consumption preserves unresolved barriers across ALL keys until reconciled
        if persistence_uncertain:
            state["idempotency"][idem_key] = {
                "exec_idem_fp": exec_idem_fp,
                "state": "uncertain",
                "receipt": None,
            }
            state.setdefault("uncertain_grants", set()).add(gid)
            if consumed_dec_digest is not None:
                state.setdefault("uncertain_decisions", set()).add(consumed_dec_digest)
            state["grant_uses"][gid] = state["grant_uses"].get(gid, 0) + 1
            state["run_timestamps"].setdefault(gid, []).append(now)
            if exc_payload is not None:
                eid = exc_payload["exception_id"]
                state["exception_uses"][eid] = state["exception_uses"].get(eid, 0) + 1
            raise Refusal("persistence_uncertain")

        # Atomic durable admission + in-flight idempotency entry BEFORE batch 1
        if c["lifetime"] == "single_use":
            state["consumed_single_use"].add(gid)
        state["grant_uses"][gid] = state["grant_uses"].get(gid, 0) + 1
        state["run_timestamps"].setdefault(gid, []).append(now)
        if consumed_dec_digest is not None:
            state["consumed_decisions"].add(consumed_dec_digest)
        if exc_payload is not None:
            eid = exc_payload["exception_id"]
            state["exception_uses"][eid] = state["exception_uses"].get(eid, 0) + 1
        state["idempotency"][idem_key] = {
            "exec_idem_fp": exec_idem_fp,
            "state": "uncertain",
            "receipt": None,
        }

        # Full pre-batch re-evaluation before EVERY batch (including batch 1)
        applied = 0
        withheld = 0
        outcome = "applied"
        reason = None
        batch_ctx = {
            "now": now,
            "now_iso": now_iso,
            "obs": obs,
            "evidence": cur_evidence,
        }
        for b in range(batches):
            if batch_hooks and b < len(batch_hooks) and batch_hooks[b] is not None:
                batch_hooks[b](state, trusted_policy, batch_ctx)
            try:
                _check_current_eligibility(
                    grant,
                    raw_grant_payload_bytes,
                    request,
                    state,
                    trusted_policy,
                    registry_digest,
                    profiles,
                    enrolled_keys,
                    renderer_keys,
                    batch_ctx["now"],
                    batch_ctx["now_iso"],
                    batch_ctx["obs"],
                    batch_ctx["evidence"],
                    argv_params,
                    batches,
                    batch_objects,
                    batch_bytes,
                    surface_assurance_tuples,
                    exception_raw_bytes,
                    raw_exception_payload_bytes,
                    decision,
                    raw_decision_intent_bytes,
                    needs_confirm,
                    check_exception_uses=False,
                )
            except Refusal as err:
                withheld = (batches - b) * batch_objects
                outcome = "partially_applied" if applied > 0 else "withheld"
                reason = str(err)
                break
            applied += batch_objects

        review_due = (
            batch_ctx["now"] >= parse_utc(c["review_by"], "grant_expired")
            if c["lifetime"] == "until_revoked"
            else False
        )
        receipt = {
            "outcome": outcome,
            "reason": reason,
            "applied_count": applied,
            "withheld_count": withheld,
            "floor_posture": floor_posture,
            "review_due": review_due,
            "exception_id": exc_payload["exception_id"]
            if exc_payload is not None
            else None,
        }
        state["idempotency"][idem_key] = {
            "exec_idem_fp": exec_idem_fp,
            "state": "final",
            "receipt": receipt,
        }
        return receipt


def documented_reasons(path: pathlib.Path) -> set:
    text = path.read_text(encoding="utf-8")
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
    ad_schema = json.loads(
        (AD_BASE / "approval-decision.schema.json").read_text(encoding="utf-8")
    )
    exc_schema = json.loads(
        (AD_BASE / "policy-exception.schema.json").read_text(encoding="utf-8")
    )
    ag_schema = json.loads(
        (AG_BASE / "action-grant.schema.json").read_text(encoding="utf-8")
    )
    rrn_schema = json.loads(
        (
            ROOT / "schemas/filesystem-access/v0/root-relative-name.schema.json"
        ).read_text(encoding="utf-8")
    )

    for key in (
        "signature_proof",
        "proof_sk_ssh",
        "proof_webauthn",
        "proof_secure_enclave",
        "proof_machine_ed25519",
        "proof_machine_mldsa65_ed25519_sha512",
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
            AD_BASE / "signer-profile-registry.schema.json",
            AD_BASE / "examples/signer-profile-registry-composite.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-machine-composite.json",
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
            AD_BASE / "approval-request.schema.json",
            AD_BASE / "examples/approval-request-evidence.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-evidence-human.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE / "examples/approval-decision-evidence-service.json",
        ),
        (
            AD_BASE / "evidence-decision-companion.schema.json",
            AD_BASE / "examples/evidence-decision-companion-digest.json",
        ),
        (
            AD_BASE / "evidence-decision-companion.schema.json",
            AD_BASE / "examples/evidence-decision-companion-keyed.json",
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

    # 3. Validate schema rejects (17 total)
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
            AD_BASE / "policy-exception.schema.json",
            AD_BASE
            / "rejects/schema/reject-policy-exception--broker-with-path-prefix.json",
        ),
        (
            AD_BASE / "policy-exception.schema.json",
            AD_BASE
            / "rejects/schema/reject-policy-exception--broker-missing-resolver.json",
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
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--refused-with-unknown-count.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--withheld-with-applied-count.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--withheld-with-applied-bytes.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--partially-applied-issuance-missing-credential.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--applied-with-withheld-bytes.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--withheld-with-unknown-count.json",
        ),
        (
            AG_BASE / "grant-receipt.schema.json",
            AG_BASE
            / "rejects/schema/reject-grant-receipt--partially-applied-no-withheld-or-unknown.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-decision--sk-ssh-self-declared-flags.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-decision--secure-enclave-self-declared-flags.json",
        ),
        (
            AD_BASE / "policy-exception.schema.json",
            AD_BASE
            / "rejects/schema/reject-policy-exception--sk-ssh-self-declared-flags.json",
        ),
        (
            AG_BASE / "action-grant.schema.json",
            AG_BASE
            / "rejects/schema/reject-action-grant--sk-ssh-self-declared-flags.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-decision--evidence-missing-policy.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-decision--intent-self-declared-actor-kind.json",
        ),
        (
            AD_BASE / "approval-decision.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-decision--evidence-assessment-missing-actor-kind.json",
        ),
        (
            AD_BASE / "approval-request.schema.json",
            AD_BASE
            / "rejects/schema/reject-approval-request--evidence-missing-policy.json",
        ),
        (
            AD_BASE / "evidence-decision-companion.schema.json",
            AD_BASE
            / "rejects/schema/reject-evidence-companion--with-countersignatures.json",
        ),
        (
            AD_BASE / "evidence-decision-companion.schema.json",
            AD_BASE
            / "rejects/schema/reject-evidence-companion--keyed-with-raw-key.json",
        ),
    ]
    for sch, dat in reject_pairs:
        require(not shape_file(sch, dat), "schema_reject_accepted:" + dat.name)

    # 4. Behavioral & adversarial controls
    _, reg_digest, profiles = load_signer_registry()
    alice = {"id": "operator-alice", "kind": "human", "scope": "example-org"}
    bob = {"id": "maintainer-bob", "kind": "human", "scope": "example-org"}
    carol = {"id": "policy-officer-carol", "kind": "human", "scope": "example-org"}
    arch_seat = {"id": "reviewer-seat-1", "kind": "seat", "scope": "example-org"}
    cleanup_grantee = {
        "id": "cleanup-worker-01",
        "kind": "service",
        "scope": "example-org",
    }
    maint_grantee = {
        "id": "maintenance-worker-01",
        "kind": "service",
        "scope": "example-org",
    }
    seat_grantee = {"id": "session-seat-01", "kind": "seat", "scope": "example-org"}
    ev_service = {
        "id": "evidence-gate-service-01",
        "kind": "service",
        "scope": "example-org",
    }

    enrolled = {
        "sk-key-alice-01": {"principal": alice, "key_custody": "hardware-backed"},
        "cred-alice-webauthn-01": {
            "principal": alice,
            "key_custody": "hardware-backed",
        },
        "sk-key-bob-01": {"principal": bob, "key_custody": "hardware-backed"},
        "sk-key-carol-policy-01": {
            "principal": carol,
            "key_custody": "hardware-backed",
        },
        "seat-key-arch-01": {"principal": arch_seat, "key_custody": "os-managed"},
        "svc-key-evidence-gate-01": {
            "principal": ev_service,
            "key_custody": "os-managed",
        },
    }
    renderer_keys = {"renderer-ui-key-01"}

    hw_uv_tuples = [
        {
            "key_custody": "hardware-backed",
            "user_presence": "verified",
            "user_verification": "verified",
        }
    ]
    hw_up_tuples = [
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
    seat_tuples = [
        {
            "key_custody": "os-managed",
            "user_presence": "not-applicable",
            "user_verification": "not-applicable",
        }
    ]
    policy_ref = {"id": "policy-default-v1", "digest": "sha256:" + "11" * 32}

    def make_trusted_policy():
        return {
            "policy_ref": policy_ref,
            "acceptable_assurance_tuples": hw_up_tuples,
            "destructive_floor": {
                "acceptable_assurance_tuples": hw_up_tuples,
                "forbidden_lifetimes": ["until_revoked"],
            },
            "max_grant_lifetime_seconds": 365 * 86400,
            "max_review_horizon_seconds": 180 * 86400,
            "exception_max_lifetime_seconds": CONTRACT_EXCEPTION_MAX_LIFETIME_SECONDS,
            "policy_officers": {
                (principal_key(carol), "cleanup-daemon-lab", "policy-default-v1")
            },
            "approval_delegations": {
                (
                    principal_key(alice),
                    "resource-broker-prod",
                    "action_grant_confirmation",
                ),
                (
                    principal_key(alice),
                    "cleanup-daemon-lab",
                    "action_grant_confirmation",
                ),
            },
            "delegations": {
                (
                    principal_key(alice),
                    "cleanup-daemon-01",
                    "cleanup.prune",
                    ("filesystem", "root-workstation-cache"),
                    principal_key(cleanup_grantee),
                ),
                (
                    principal_key(alice),
                    "cleanup-daemon-lab",
                    "cleanup.prune_permanent",
                    ("filesystem", "root-lab-scratch"),
                    principal_key(maint_grantee),
                ),
                (
                    principal_key(alice),
                    "resource-broker-prod",
                    "broker.issue_write_ticket",
                    ("broker", "storage-resource/v1", "bucket-alpha-id-001"),
                    principal_key(seat_grantee),
                ),
                (
                    principal_key(alice),
                    "maintenance-daemon-01",
                    "vm.trim",
                    ("broker", "vm-profile/v0", "vm-disk-default-01"),
                    principal_key(maint_grantee),
                ),
            },
            "operation_catalog": {
                "cleanup.prune": {
                    "shape": "pinned_adapter",
                    "effect_class": "deletes-rebuildable",
                    "operation_profile": {
                        "id": "cleanup-prune/v1",
                        "digest": "sha256:" + "33" * 32,
                    },
                    "allowed_executables": {"sha256:" + "dd" * 32},
                    "expected_argv_grammar": [
                        ("literal", "prune"),
                        ("literal", "--min-age-days"),
                        ("slot", "min_age_days"),
                    ],
                    "allowed_targets": {("filesystem", "root-workstation-cache")},
                },
                "cleanup.prune_permanent": {
                    "shape": "pinned_adapter",
                    "effect_class": "deletes-possibly-unrecoverable",
                    "operation_profile": {
                        "id": "vm-trim/v1",
                        "digest": "sha256:" + "55" * 32,
                    },
                    "allowed_executables": {"sha256:" + "ef" * 32},
                    "expected_argv_grammar": [
                        ("literal", "trim"),
                        ("literal", "--profile"),
                        ("slot", "profile"),
                    ],
                    "allowed_targets": {("filesystem", "root-lab-scratch")},
                },
                "broker.issue_write_ticket": {
                    "shape": "typed_in_process",
                    "effect_class": "issues-credential",
                    "operation_profile": {
                        "id": "broker-issue-ticket/v1",
                        "digest": "sha256:" + "44" * 32,
                    },
                    "allowed_implementations": {("resource-broker-mint", "2.1.0")},
                    "allowed_input_keys": {"max_ttl_seconds", "prefix"},
                    "allowed_targets": {
                        ("broker", "storage-resource/v1", "bucket-alpha-id-001")
                    },
                },
                "vm.trim": {
                    "shape": "pinned_adapter",
                    "effect_class": "reclaims-space-no-delete",
                    "operation_profile": {
                        "id": "vm-trim/v1",
                        "digest": "sha256:" + "55" * 32,
                    },
                    "allowed_executables": {"sha256:" + "ef" * 32},
                    "expected_argv_grammar": [
                        ("literal", "trim"),
                        ("literal", "--profile"),
                        ("slot", "profile"),
                    ],
                    "allowed_targets": {
                        ("broker", "vm-profile/v0", "vm-disk-default-01")
                    },
                },
            },
        }

    review_auth = {
        "authorized_seats": {
            (
                "example/catalog",
                "architecture-reviewer",
                "architecture",
                principal_key(arch_seat),
            )
        },
        "authorized_countersigners": {
            ("example/catalog", "architecture", principal_key(bob))
        },
        "require_countersignature": True,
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
    dec_csig = strict_load(dec_csig_bytes)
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

    # JCS UTF-16 ordering, -0 lexical rejection, float & lone-surrogate rejection
    jcs_order = jcs_canonical({"\ue000": 1, "\U0001f600": 2})
    require(
        jcs_order.index("\U0001f600".encode("utf-8"))
        < jcs_order.index("\ue000".encode("utf-8")),
        "jcs_utf16_order",
    )
    expect_refusal(lambda: strict_load(b'{"a":-0}'), "non_canonical_payload", exercised)
    expect_refusal(
        lambda: strict_load(b'{"a":1.0}'), "non_canonical_payload", exercised
    )
    expect_refusal(
        lambda: strict_load(b'{"a":"\\ud800"}'), "non_canonical_payload", exercised
    )

    # Positive decision & review-companion verifications
    tp = make_trusted_policy()
    verify_decision(
        dec_sk,
        jcs_canonical(dec_sk["intent"]),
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
        approval_delegations=tp["approval_delegations"],
    )
    verify_decision(
        dec_wa,
        jcs_canonical(dec_wa["intent"]),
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
        approval_delegations=tp["approval_delegations"],
    )
    verify_review_companion(
        companion,
        dec_mach_bytes,
        jcs_canonical(dec_mach["intent"]),
        {
            "dec-countersig-20261202-001": (
                dec_csig_bytes,
                jcs_canonical(dec_csig["intent"]),
            )
        },
        review_auth,
        "2026-12-02T13:06:00Z",
        seat_tuples,
        hw_up_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
    )

    # Review companion negatives
    comp_new_head = copy.deepcopy(companion)
    comp_new_head["head_commit"] = "git-sha1:" + "21" * 20
    expect_refusal(
        lambda: verify_review_companion(
            comp_new_head,
            dec_mach_bytes,
            jcs_canonical(dec_mach["intent"]),
            {
                "dec-countersig-20261202-001": (
                    dec_csig_bytes,
                    jcs_canonical(dec_csig["intent"]),
                )
            },
            review_auth,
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
    expect_refusal(
        lambda: verify_review_companion(
            companion,
            dec_mach_bytes,
            jcs_canonical(dec_mach["intent"]),
            {},
            review_auth,
            "2026-12-02T13:06:00Z",
            seat_tuples,
            hw_up_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "approval_missing",
        exercised,
    )
    expect_refusal(
        lambda: verify_review_companion(
            companion,
            dec_mach_bytes,
            jcs_canonical(dec_mach["intent"]),
            {
                "dec-countersig-20261202-001": (
                    dec_csig_bytes,
                    jcs_canonical(dec_csig["intent"]),
                )
            },
            review_auth,
            "2026-12-02T13:06:00Z",
            seat_tuples,
            hw_up_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            revoked_keys={"seat-key-arch-01"},
        ),
        "grant_revoked",
        exercised,
    )

    # Negative decision controls
    dec_unparsed = copy.deepcopy(dec_sk)
    dec_unparsed["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_unparsed["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        None,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_unparsed,
            jcs_canonical(dec_unparsed["intent"]),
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
    # No-touch-required signature (flags_byte=0x00) must also classify UP/UV as unestablished
    dec_notouch = copy.deepcopy(dec_sk)
    dec_notouch["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_notouch["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        0x00,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_notouch,
            jcs_canonical(dec_notouch["intent"]),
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
    # Tampering the flags byte inside signature bytes without re-signing must fail verification
    dec_tamper = copy.deepcopy(dec_notouch)
    tampered_bytes = bytearray(base64.b64decode(dec_tamper["proof"]["signature_b64"]))
    tampered_bytes[len(SK_SSH_SYNTH_PARSED_PREFIX)] = SK_SSH_FLAG_UP | SK_SSH_FLAG_UV
    dec_tamper["proof"]["signature_b64"] = base64.b64encode(
        bytes(tampered_bytes)
    ).decode("ascii")
    expect_refusal(
        lambda: verify_decision(
            dec_tamper,
            jcs_canonical(dec_tamper["intent"]),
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
    expect_refusal(
        lambda: verify_decision(
            dec_mach,
            jcs_canonical(dec_mach["intent"]),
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
    dec_rend = copy.deepcopy(dec_sk)
    dec_rend["proof"]["key_id"] = "renderer-ui-key-01"
    expect_refusal(
        lambda: verify_decision(
            dec_rend,
            jcs_canonical(dec_rend["intent"]),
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
            jcs_canonical(dec_wa_bad["intent"]),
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
    expect_refusal(
        lambda: verify_decision(
            dec_sk,
            json.dumps(dec_sk["intent"], indent=2).encode("utf-8"),
            "resource-broker-prod",
            "2026-12-02T10:05:00Z",
            hw_uv_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
        ),
        "non_canonical_payload",
        exercised,
    )
    expect_refusal(
        lambda: verify_decision(
            dec_sk,
            jcs_canonical(dec_sk["intent"]),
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
            jcs_canonical(dec_sk["intent"]),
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
            jcs_canonical(dec_unk["intent"]),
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
            "policy_ref": policy_ref,
            "challenge": "chg-20261202-9999-abcdef1234567890",
            "issued_at": issued,
            "expires_at": expires,
        }
        r["request_fingerprint"] = compute_request_fingerprint(r)
        return r

    # Trace 1: Exact-plan cleanup
    st1 = fresh_state("cleanup-daemon-01")
    ag_exact_raw = jcs_canonical(ag_exact["payload"])
    cleanup_obs = {
        "executable_sha256": "sha256:" + "dd" * 32,
        "plan_digest": "sha256:" + "cc" * 32,
        "candidate_set_digest": "sha256:" + "bb" * 32,
        "filesystem_root_id": "root-workstation-cache",
        "filesystem_relative_name": "caches/build-outputs",
        "filesystem_contained": True,
    }
    req1 = make_req(
        "cleanup-daemon-01",
        "req-c1",
        "idem-cleanup-run-0001",
        "2026-12-02T09:00:00Z",
        "2026-12-02T10:00:00Z",
        alice,
        {
            "profile_id": "cleanup-prune/v1",
            "profile_digest": "sha256:" + "33" * 32,
            "subject_digest": compute_execution_subject_digest(
                ag_exact["payload"],
                {"min_age_days": 14},
                plan_digest="sha256:" + "cc" * 32,
                candidate_set_digest="sha256:" + "bb" * 32,
            ),
        },
    )
    r1 = admit_and_run(
        [ag_exact],
        ag_exact_raw,
        req1,
        st1,
        make_trusted_policy(),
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
    require(
        admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1,
            st1,
            make_trusted_policy(),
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
    # Reusing idempotency key with different runtime arg -> request_conflict
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1,
            st1,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 1},
        ),
        "request_conflict",
        exercised,
    )
    req1_b = make_req(
        "cleanup-daemon-01",
        "req-c2",
        "idem-cleanup-run-0002",
        "2026-12-02T09:00:00Z",
        "2026-12-02T10:00:00Z",
        alice,
        req1["subject"],
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1_b,
            st1,
            make_trusted_policy(),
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

    # Fresh state negative controls on Trace 1 + uncertain consumption barrier blocking retry
    st1_unc = fresh_state("cleanup-daemon-01")
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1,
            st1_unc,
            make_trusted_policy(),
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
            [ag_exact],
            ag_exact_raw,
            req1,
            st1_unc,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "persistence_uncertain",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=dict(cleanup_obs, filesystem_contained=False),
            argv_params={"min_age_days": 14},
        ),
        "stale_plan",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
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
            ag_exact_raw,
            req1,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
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
            ag_exact_raw,
            req1,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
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
        alice,
        req1["subject"],
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1_late,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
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
            [ag_exact, ag_exact],
            ag_exact_raw,
            req1,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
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
            jcs_canonical(ag_relabel["payload"]),
            req1,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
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

    # Trace 2: Credential issuance (expires + confirm_each + run-bound subject)
    st2 = fresh_state("resource-broker-prod")
    ag_issue_raw = jcs_canonical(ag_issue["payload"])
    issue_obs = {
        "implementation_id": "resource-broker-mint",
        "implementation_version": "2.1.0",
        "target_identity": "bucket-alpha-id-001",
        "target_generation": "17",
        "issued_credential_profile": {
            "id": "write-ticket-profile/v1",
            "digest": "sha256:" + "22" * 32,
        },
        "plan_digest": "sha256:" + "71" * 32,
    }
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            ag_issue_raw,
            req,
            st2,
            make_trusted_policy(),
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
        ag_issue_raw,
        req,
        st2,
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:02:05Z",
        seat_grantee,
        decision=dec_wa,
        raw_decision_intent_bytes=jcs_canonical(dec_wa["intent"]),
        observations=issue_obs,
    )
    require(r2["outcome"] == "applied", "trace2_applied")
    req2_b = dict(req, idempotency_key="idem-20261202-0002-abcdef")
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            ag_issue_raw,
            req2_b,
            st2,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:03:00Z",
            seat_grantee,
            decision=dec_wa,
            raw_decision_intent_bytes=jcs_canonical(dec_wa["intent"]),
            observations=issue_obs,
        ),
        "approval_replayed",
        exercised,
    )
    r2_b = admit_and_run(
        [ag_issue],
        ag_issue_raw,
        req2_b,
        st2,
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:03:00Z",
        seat_grantee,
        decision=dec_sk,
        raw_decision_intent_bytes=jcs_canonical(dec_sk["intent"]),
        observations=issue_obs,
    )
    require(r2_b["outcome"] == "applied", "trace2_second_run")
    req2_c = dict(req, idempotency_key="idem-20261202-0003-abcdef")
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue],
            ag_issue_raw,
            req2_c,
            st2,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:04:00Z",
            seat_grantee,
            decision=dec_sk,
            raw_decision_intent_bytes=jcs_canonical(dec_sk["intent"]),
            observations=issue_obs,
        ),
        "limit_exceeded",
        exercised,
    )

    # Trace 3: Standing trim + review_due recomputed at receipt time + mid-batch revocation + evidence
    st3 = fresh_state("maintenance-daemon-01")
    ag_trim_raw = jcs_canonical(ag_trim["payload"])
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
        alice,
        {
            "profile_id": "vm-trim/v1",
            "profile_digest": "sha256:" + "55" * 32,
            "subject_digest": compute_execution_subject_digest(
                ag_trim["payload"], {"profile": "default"}
            ),
        },
    )
    bad_ev = [
        {
            "provider_id": "host-storage-monitor",
            "contract_ref": {
                "id": "disk-headroom-sample/v0",
                "digest": "sha256:" + "ab" * 32,
            },
            "predicate_name": "trim_headroom_bytes_gte",
            "target_id": ("broker", "vm-profile/v0", "vm-disk-default-01", "vm-gen-3"),
            "observed_at": "2027-03-02T00:59:00Z",
            "observed_headroom_bytes": "bad",
        }
    ]
    expect_refusal(
        lambda: admit_and_run(
            [ag_trim],
            ag_trim_raw,
            req3,
            st3,
            make_trusted_policy(),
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
            "target_id": ("broker", "vm-profile/v0", "vm-disk-default-01", "vm-gen-3"),
            "observed_at": "2027-03-01T23:59:00Z",
            "observed_headroom_bytes": 2147483648,
        }
    ]

    def advance_and_revoke(s, _tp, ctx):
        ctx["now"] = parse_utc("2027-03-02T00:00:01Z", "grant_expired")
        ctx["now_iso"] = "2027-03-02T00:00:01Z"
        s["revoked_keys"].add("sk-key-alice-01")

    r3 = admit_and_run(
        [ag_trim],
        ag_trim_raw,
        req3,
        st3,
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2027-03-01T23:59:30Z",
        maint_grantee,
        observations=trim_obs,
        evidence=good_ev,
        argv_params={"profile": "default"},
        batches=5,
        batch_hooks=[None, advance_and_revoke],
    )
    require(
        r3["review_due"] is True
        and r3["outcome"] == "partially_applied"
        and r3["applied_count"] == 1
        and r3["withheld_count"] == 4
        and r3["reason"] == "grant_revoked",
        "trace3_mid_batch_key_revoke",
    )
    exercised.add("grant_revoked")

    # Trace 4: Destructive floor + signed policy exception (lifetime exception preserves confirm_each)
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
    ag_dest["payload"]["constraints"]["confirmation_posture"] = "confirm_each"
    ag_dest["payload"]["constraints"]["required_evidence"] = []
    ag_dest["payload"]["constraints"]["exception_ref"] = {
        "id": exc["exception_id"],
        "digest": sha256_ref(exc_bytes),
    }
    ag_dest["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_dest["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP,
    )
    ag_dest_raw = jcs_canonical(ag_dest["payload"])
    exc_payload_raw = jcs_canonical(exc["payload"])

    dest_obs = {
        "executable_sha256": "sha256:" + "ef" * 32,
        "filesystem_root_id": "root-lab-scratch",
        "filesystem_relative_name": "scratch/migration/old",
        "filesystem_contained": True,
    }
    req4 = make_req(
        "cleanup-daemon-lab",
        "req-d1",
        "idem-dest-exc-0001",
        "2026-12-02T00:00:00Z",
        "2026-12-20T00:00:00Z",
        alice,
        {
            "profile_id": "vm-trim/v1",
            "profile_digest": "sha256:" + "55" * 32,
            "subject_digest": compute_execution_subject_digest(
                ag_dest["payload"], {"profile": "default"}
            ),
        },
    )
    dec4_intent = {
        "audience": "cleanup-daemon-lab",
        "challenge": req4["challenge"],
        "decision_id": "dec-dest-exc-001",
        "decision_kind": "action_grant_confirmation",
        "decision_version": 0,
        "expires_at": "2026-12-20T00:00:00Z",
        "intended_approver": alice,
        "issued_at": "2026-12-05T00:00:00Z",
        "outcome": "allow",
        "policy_ref": policy_ref,
        "request_fingerprint": req4["request_fingerprint"],
        "request_id": req4["request_id"],
        "subject": req4["subject"],
    }
    dec4 = {
        "capabilities": ["contract: approval-decision/v0"],
        "v": 0,
        "decision_id": dec4_intent["decision_id"],
        "domain": "3leaps.approval-decision.v0",
        "intent": dec4_intent,
        "signer_profile": {"id": "sk-ssh/v0", "digest": reg_digest},
        "proof": {
            "kind": "sk_ssh",
            "namespace": "3leaps-approval-decision",
            "key_id": "sk-key-alice-01",
            "signature_b64": synthetic_sign_sk_ssh(
                domain_digest("3leaps.approval-decision.v0", dec4_intent),
                "3leaps-approval-decision",
                "sk-key-alice-01",
                SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
            ),
        },
    }
    dec4_raw = jcs_canonical(dec4_intent)

    ag_dest_no_exc = copy.deepcopy(ag_dest)
    del ag_dest_no_exc["payload"]["constraints"]["exception_ref"]
    ag_dest_no_exc["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_dest_no_exc["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest_no_exc],
            jcs_canonical(ag_dest_no_exc["payload"]),
            req4,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec4,
            raw_decision_intent_bytes=dec4_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "lifetime_forbidden",
        exercised,
    )

    r4 = admit_and_run(
        [ag_dest],
        ag_dest_raw,
        req4,
        fresh_state("cleanup-daemon-lab"),
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-05T00:00:00Z",
        maint_grantee,
        decision=dec4,
        raw_decision_intent_bytes=dec4_raw,
        exception_raw_bytes=exc_bytes,
        raw_exception_payload_bytes=exc_payload_raw,
        observations=dest_obs,
        argv_params={"profile": "default"},
    )
    require(
        r4["outcome"] == "applied"
        and r4["floor_posture"] == "below_recommended_floor"
        and r4["exception_id"] == exc["exception_id"],
        "trace4_exception_admitted",
    )

    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            ag_dest_raw,
            req4,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-17T00:00:00Z",
            maint_grantee,
            decision=dec4,
            raw_decision_intent_bytes=dec4_raw,
            exception_raw_bytes=exc_bytes,
            raw_exception_payload_bytes=exc_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_expired",
        exercised,
    )

    def make_exc_span_bundle(tag: str, issued_at: str, expires_at: str):
        exc_v = copy.deepcopy(exc)
        exc_v["payload"]["issued_at"] = issued_at
        exc_v["payload"]["expires_at"] = expires_at
        exc_v["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
            domain_digest("3leaps.policy-exception.v0", exc_v["payload"]),
            "3leaps-policy-exception",
            "sk-key-carol-policy-01",
            SK_SSH_FLAG_UP,
        )
        exc_v_bytes = (json.dumps(exc_v, indent=2) + "\n").encode("utf-8")
        exc_v_payload_raw = jcs_canonical(exc_v["payload"])
        ag_v = copy.deepcopy(ag_dest)
        ag_v["payload"]["constraints"]["exception_ref"]["digest"] = sha256_ref(
            exc_v_bytes
        )
        ag_v["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
            domain_digest("3leaps.action-grant.v0", ag_v["payload"]),
            "3leaps-action-grant",
            "sk-key-alice-01",
            SK_SSH_FLAG_UP,
        )
        ag_v_raw = jcs_canonical(ag_v["payload"])
        req_v = make_req(
            "cleanup-daemon-lab",
            f"req-exc-{tag}",
            f"idem-exc-{tag}",
            "2026-12-02T00:00:00Z",
            "2026-12-20T00:00:00Z",
            alice,
            {
                "profile_id": "vm-trim/v1",
                "profile_digest": "sha256:" + "55" * 32,
                "subject_digest": compute_execution_subject_digest(
                    ag_v["payload"], {"profile": "default"}
                ),
            },
        )
        dec_v_intent = copy.deepcopy(dec4_intent)
        dec_v_intent["decision_id"] = f"dec-exc-{tag}"
        dec_v_intent["challenge"] = req_v["challenge"]
        dec_v_intent["request_id"] = req_v["request_id"]
        dec_v_intent["request_fingerprint"] = req_v["request_fingerprint"]
        dec_v_intent["subject"] = req_v["subject"]
        dec_v = copy.deepcopy(dec4)
        dec_v["decision_id"] = dec_v_intent["decision_id"]
        dec_v["intent"] = dec_v_intent
        dec_v["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
            domain_digest("3leaps.approval-decision.v0", dec_v_intent),
            "3leaps-approval-decision",
            "sk-key-alice-01",
            SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
        )
        return (
            ag_v,
            ag_v_raw,
            req_v,
            dec_v,
            jcs_canonical(dec_v_intent),
            exc_v_bytes,
            exc_v_payload_raw,
        )

    # Exact frozen contract maximum (2592000s = 30d) is accepted.
    (
        ag_30d,
        ag_30d_raw,
        req_30d,
        dec_30d,
        dec_30d_raw,
        exc_30d_bytes,
        exc_30d_payload_raw,
    ) = make_exc_span_bundle(
        "exact-30d", "2026-12-01T00:00:00Z", "2026-12-31T00:00:00Z"
    )
    r4_30d = admit_and_run(
        [ag_30d],
        ag_30d_raw,
        req_30d,
        fresh_state("cleanup-daemon-lab"),
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-05T00:00:00Z",
        maint_grantee,
        decision=dec_30d,
        raw_decision_intent_bytes=dec_30d_raw,
        exception_raw_bytes=exc_30d_bytes,
        raw_exception_payload_bytes=exc_30d_payload_raw,
        observations=dest_obs,
        argv_params={"profile": "default"},
    )
    require(r4_30d["outcome"] == "applied", "exc_exact_2592000s_accepted")

    # 2592001s (1s over frozen ceiling) is refused as exception_expired.
    (
        ag_over1s,
        ag_over1s_raw,
        req_over1s,
        dec_over1s,
        dec_over1s_raw,
        exc_over1s_bytes,
        exc_over1s_payload_raw,
    ) = make_exc_span_bundle("over-1s", "2026-12-01T00:00:00Z", "2026-12-31T00:00:01Z")
    expect_refusal(
        lambda: admit_and_run(
            [ag_over1s],
            ag_over1s_raw,
            req_over1s,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec_over1s,
            raw_decision_intent_bytes=dec_over1s_raw,
            exception_raw_bytes=exc_over1s_bytes,
            raw_exception_payload_bytes=exc_over1s_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_expired",
        exercised,
    )

    # 2592000.000001s (1 microsecond over frozen ceiling) is also refused.
    (
        ag_over1us,
        ag_over1us_raw,
        req_over1us,
        dec_over1us,
        dec_over1us_raw,
        exc_over1us_bytes,
        exc_over1us_payload_raw,
    ) = make_exc_span_bundle(
        "over-1us", "2026-12-01T00:00:00Z", "2026-12-31T00:00:00.000001Z"
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_over1us],
            ag_over1us_raw,
            req_over1us,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec_over1us,
            raw_decision_intent_bytes=dec_over1us_raw,
            exception_raw_bytes=exc_over1us_bytes,
            raw_exception_payload_bytes=exc_over1us_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_expired",
        exercised,
    )

    # Deployment policy cannot widen the ceiling above the frozen 2592000s contract maximum.
    pol_wide = make_trusted_policy()
    pol_wide["exception_max_lifetime_seconds"] = 90 * 86400
    expect_refusal(
        lambda: admit_and_run(
            [ag_over1s],
            ag_over1s_raw,
            req_over1s,
            fresh_state("cleanup-daemon-lab"),
            pol_wide,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec_over1s,
            raw_decision_intent_bytes=dec_over1s_raw,
            exception_raw_bytes=exc_over1s_bytes,
            raw_exception_payload_bytes=exc_over1s_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_expired",
        exercised,
    )

    # Deployment policy may impose a shorter ceiling (e.g. 1 day rejects a 30-day exception).
    pol_short = make_trusted_policy()
    pol_short["exception_max_lifetime_seconds"] = 86400
    expect_refusal(
        lambda: admit_and_run(
            [ag_30d],
            ag_30d_raw,
            req_30d,
            fresh_state("cleanup-daemon-lab"),
            pol_short,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec_30d,
            raw_decision_intent_bytes=dec_30d_raw,
            exception_raw_bytes=exc_30d_bytes,
            raw_exception_payload_bytes=exc_30d_payload_raw,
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
            ag_dest_raw,
            req4,
            st4_rev,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec4,
            raw_decision_intent_bytes=dec4_raw,
            exception_raw_bytes=exc_bytes,
            raw_exception_payload_bytes=exc_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_revoked",
        exercised,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            ag_dest_raw,
            req4,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec4,
            raw_decision_intent_bytes=dec4_raw,
            exception_raw_bytes=b"{}",
            raw_exception_payload_bytes=b"{}",
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_out_of_scope",
        exercised,
    )
    exc_weak = copy.deepcopy(exc)
    exc_weak["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.policy-exception.v0", exc_weak["payload"]),
        "3leaps-policy-exception",
        "sk-key-carol-policy-01",
        None,
    )
    exc_weak_bytes = (json.dumps(exc_weak, indent=2) + "\n").encode("utf-8")
    ag_dest_weak = copy.deepcopy(ag_dest)
    ag_dest_weak["payload"]["constraints"]["exception_ref"]["digest"] = sha256_ref(
        exc_weak_bytes
    )
    ag_dest_weak["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_dest_weak["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest_weak],
            jcs_canonical(ag_dest_weak["payload"]),
            req4,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec4,
            raw_decision_intent_bytes=dec4_raw,
            exception_raw_bytes=exc_weak_bytes,
            raw_exception_payload_bytes=jcs_canonical(exc_weak["payload"]),
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "exception_insufficient_assurance",
        exercised,
    )

    # Regression coverage (R5-01 / GR-01):
    # 1. Fresh-key retry after uncertain consumption stays blocked and preserves reservations
    req1_fresh_after_unc = make_req(
        "cleanup-daemon-01",
        "req-c-unc-fresh",
        "idem-cleanup-unc-fresh-key",
        "2026-12-02T09:00:00Z",
        "2026-12-02T10:00:00Z",
        alice,
        req1["subject"],
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req1_fresh_after_unc,
            st1_unc,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:06:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "persistence_uncertain",
        exercised,
    )
    require(
        st1_unc["grant_uses"].get(ag_exact["grant_id"], 0) == 1
        and len(st1_unc["run_timestamps"].get(ag_exact["grant_id"], [])) == 1,
        "uncertain_reservation_kept",
    )
    st4_unc = fresh_state("cleanup-daemon-lab")
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest],
            ag_dest_raw,
            req4,
            st4_unc,
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            decision=dec4,
            raw_decision_intent_bytes=dec4_raw,
            exception_raw_bytes=exc_bytes,
            raw_exception_payload_bytes=exc_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
            persistence_uncertain=True,
        ),
        "persistence_uncertain",
        exercised,
    )
    require(
        st4_unc["exception_uses"].get(exc["exception_id"], 0) == 1
        and len(st4_unc["uncertain_decisions"]) == 1,
        "uncertain_exception_and_decision_barrier_kept",
    )

    # 2. Invalid batch quantities (zero, negative, boolean, fractional) refuse before admission
    for bad_q in (
        {"batches": 0},
        {"batches": -1},
        {"batches": True},
        {"batches": 1.5},
        {"batch_objects": 0},
        {"batch_objects": -1},
        {"batch_objects": True},
        {"batch_objects": 1.5},
        {"batch_bytes": -1},
        {"batch_bytes": True},
        {"batch_bytes": 1.5},
    ):
        st_bad_q = fresh_state("cleanup-daemon-01")
        expect_refusal(
            lambda bq=bad_q, st_q=st_bad_q: admit_and_run(
                [ag_exact],
                ag_exact_raw,
                req1,
                st_q,
                make_trusted_policy(),
                reg_digest,
                profiles,
                enrolled,
                renderer_keys,
                "2026-12-02T09:05:00Z",
                cleanup_grantee,
                observations=cleanup_obs,
                argv_params={"min_age_days": 14},
                **bq,
            ),
            "limit_exceeded",
            exercised,
        )
        require(st_bad_q["grant_uses"] == {}, "bad_quantity_must_not_admit")

    # 3. Pre-batch execution-subject drift on confirmed issuance withholds with stale_plan
    r2_drift = admit_and_run(
        [ag_issue],
        ag_issue_raw,
        req,
        fresh_state("resource-broker-prod"),
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:02:05Z",
        seat_grantee,
        decision=dec_wa,
        raw_decision_intent_bytes=jcs_canonical(dec_wa["intent"]),
        observations=issue_obs,
        batch_hooks=[
            lambda _s, _tp, ctx: ctx["obs"].__setitem__(
                "plan_digest", "sha256:" + "00" * 32
            )
        ],
    )
    require(
        r2_drift["outcome"] == "withheld"
        and r2_drift["applied_count"] == 0
        and r2_drift["reason"] == "stale_plan",
        "pre_batch_subject_drift_not_withheld",
    )

    # 4. Pre-batch trusted argv grammar change withholds with unsafe_argv_expansion
    r1_gram_drift = admit_and_run(
        [ag_exact],
        ag_exact_raw,
        req1,
        fresh_state("cleanup-daemon-01"),
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T09:05:00Z",
        cleanup_grantee,
        observations=cleanup_obs,
        argv_params={"min_age_days": 14},
        batch_hooks=[
            lambda _s, tp_live, _ctx: tp_live["operation_catalog"][
                "cleanup.prune"
            ].__setitem__(
                "expected_argv_grammar",
                [
                    ("literal", "preview"),
                    ("literal", "--min-age-days"),
                    ("slot", "min_age_days"),
                ],
            )
        ],
    )
    require(
        r1_gram_drift["outcome"] == "withheld"
        and r1_gram_drift["applied_count"] == 0
        and r1_gram_drift["reason"] == "unsafe_argv_expansion",
        "pre_batch_grammar_drift_not_withheld",
    )

    # 5. Evidence from wrong kind, resolver, identity, or generation fails evidence_unsatisfied
    for bad_tid in (
        ("filesystem", "vm-profile/v0", "vm-disk-default-01", "vm-gen-3"),
        ("broker", "other-profile/v0", "vm-disk-default-01", "vm-gen-3"),
        ("broker", "vm-profile/v0", "other-disk-01", "vm-gen-3"),
        ("broker", "vm-profile/v0", "vm-disk-default-01", "vm-gen-99"),
    ):
        wrong_ev = [
            {
                "provider_id": "host-storage-monitor",
                "contract_ref": {
                    "id": "disk-headroom-sample/v0",
                    "digest": "sha256:" + "ab" * 32,
                },
                "predicate_name": "trim_headroom_bytes_gte",
                "target_id": bad_tid,
                "observed_at": "2027-03-01T23:59:00Z",
                "observed_headroom_bytes": 2147483648,
            }
        ]
        expect_refusal(
            lambda ev=wrong_ev: admit_and_run(
                [ag_trim],
                ag_trim_raw,
                req3,
                fresh_state("maintenance-daemon-01"),
                make_trusted_policy(),
                reg_digest,
                profiles,
                enrolled,
                renderer_keys,
                "2027-03-01T23:59:30Z",
                maint_grantee,
                observations=trim_obs,
                evidence=ev,
                argv_params={"profile": "default"},
            ),
            "evidence_unsatisfied",
            exercised,
        )

    # 6. Lifetime exception must NOT waive confirm_each (destructive until_revoked + pre_authorized -> lifetime_forbidden)
    ag_dest_pre = copy.deepcopy(ag_dest)
    ag_dest_pre["payload"]["constraints"]["confirmation_posture"] = "pre_authorized"
    ag_dest_pre["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_dest_pre["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_dest_pre],
            jcs_canonical(ag_dest_pre["payload"]),
            req4,
            fresh_state("cleanup-daemon-lab"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-05T00:00:00Z",
            maint_grantee,
            exception_raw_bytes=exc_bytes,
            raw_exception_payload_bytes=exc_payload_raw,
            observations=dest_obs,
            argv_params={"profile": "default"},
        ),
        "lifetime_forbidden",
        exercised,
    )

    # 4b. Composite ML-DSA-65 + Ed25519 additive proof arm and outcome controls
    comp_reg_path = AD_BASE / "examples/signer-profile-registry-composite.json"
    comp_reg_raw = comp_reg_path.read_bytes()
    comp_reg = strict_load(comp_reg_raw)
    comp_reg_digest = sha256_ref(comp_reg_raw)
    comp_profiles = {p["profile_id"]: p for p in comp_reg["profiles"]}
    comp_profile = comp_profiles["machine-mldsa65-ed25519-sha512/v0"]
    require(
        COMPOSITE_PROOF_SUITE_URN in comp_profile["verification_profile_refs"]
        and COMPOSITE_KEY_REP_URN in comp_profile["verification_profile_refs"],
        "composite_profile_refs_missing",
    )
    comp_dec_path = AD_BASE / "examples/approval-decision-machine-composite.json"
    comp_dec = strict_load(comp_dec_path.read_bytes())
    comp_enrolled = dict(enrolled)
    comp_enrolled["seat-key-composite-01"] = {
        "principal": {
            "kind": "seat",
            "scope": "example-org",
            "id": "reviewer-seat-1",
        },
        "key_custody": "os-managed",
    }
    comp_actor, comp_tuple, comp_digest = verify_proof(
        comp_dec["domain"],
        comp_dec["intent"],
        jcs_canonical(comp_dec["intent"]),
        comp_dec["signer_profile"],
        comp_dec["proof"],
        comp_reg_digest,
        comp_profiles,
        comp_enrolled,
        renderer_keys,
    )
    require(
        comp_actor["id"] == "reviewer-seat-1"
        and comp_tuple["user_presence"] == "not-applicable"
        and comp_tuple["user_verification"] == "not-applicable",
        "composite_positive_verify",
    )
    # Schema rejects short (88-char, 4096-char), unpadded, and non-canonical trailing-bit base64
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = pathlib.Path(tmpdir) / "bad-composite.json"
        for bad_sig in (
            base64.b64encode(b"\x00" * 64).decode("ascii"),
            "A" * 4096,
            "A" * 4500,
            "A" * 4497 + "B==",
        ):
            bad_dec = copy.deepcopy(comp_dec)
            bad_dec["proof"]["signature_b64"] = bad_sig
            tmp_path.write_text(json.dumps(bad_dec), encoding="utf-8")
            require(
                not shape_file(AD_BASE / "approval-decision.schema.json", tmp_path),
                "composite_bad_length_accepted",
            )
    # Legacy proof/profile substitution refused both ways
    sub_ed_under_comp = copy.deepcopy(comp_dec)
    sub_ed_under_comp["proof"] = {
        "kind": "machine_ed25519",
        "key_id": "seat-key-composite-01",
        "signature_b64": synthetic_sign_machine(comp_digest, "seat-key-composite-01"),
    }
    try:
        verify_proof(
            sub_ed_under_comp["domain"],
            sub_ed_under_comp["intent"],
            jcs_canonical(sub_ed_under_comp["intent"]),
            sub_ed_under_comp["signer_profile"],
            sub_ed_under_comp["proof"],
            comp_reg_digest,
            comp_profiles,
            comp_enrolled,
            renderer_keys,
        )
        raise Refusal("composite_substitution_ed_accepted")
    except Refusal as exc:
        require(str(exc) == "unknown_signer_profile", "composite_substitution_reason")

    sub_comp_under_ed = copy.deepcopy(comp_dec)
    sub_comp_under_ed["signer_profile"]["id"] = "machine-ed25519/v0"
    try:
        verify_proof(
            sub_comp_under_ed["domain"],
            sub_comp_under_ed["intent"],
            jcs_canonical(sub_comp_under_ed["intent"]),
            sub_comp_under_ed["signer_profile"],
            sub_comp_under_ed["proof"],
            comp_reg_digest,
            comp_profiles,
            comp_enrolled,
            renderer_keys,
        )
        raise Refusal("composite_substitution_comp_accepted")
    except Refusal as exc:
        require(str(exc) == "unknown_signer_profile", "composite_substitution_reason")

    # Distinct unsupported_suite vs invalid_proof outcomes
    valid_sig = comp_dec["proof"]["signature_b64"]
    tampered_sig = ("B" if valid_sig[0] != "B" else "C") + valid_sig[1:]
    require(
        classify_composite_verification(
            COMPOSITE_PROOF_SUITE_URN, set(), valid_sig, valid_sig
        )
        == "unsupported_suite",
        "composite_policy_unsupported",
    )
    require(
        classify_composite_verification(
            "urn:example:unknown-suite:v0",
            {COMPOSITE_PROOF_SUITE_URN},
            valid_sig,
            valid_sig,
        )
        == "unsupported_suite",
        "composite_unknown_suite",
    )
    require(
        classify_composite_verification(
            COMPOSITE_PROOF_SUITE_URN,
            {COMPOSITE_PROOF_SUITE_URN},
            tampered_sig,
            valid_sig,
        )
        == "invalid_proof",
        "composite_tampered_invalid",
    )
    require(
        classify_composite_verification(
            COMPOSITE_PROOF_SUITE_URN,
            {COMPOSITE_PROOF_SUITE_URN},
            valid_sig,
            valid_sig,
            context=b"x" * 256,
        )
        == "invalid_proof",
        "composite_overlong_context",
    )
    require(
        classify_composite_verification(
            COMPOSITE_PROOF_SUITE_URN,
            {COMPOSITE_PROOF_SUITE_URN},
            valid_sig,
            valid_sig,
            context=b"3leaps.approval-decision.v0",
        )
        == "accepted",
        "composite_valid_context",
    )

    # 4c. Frozen wire-byte boundary, registry raw-byte pin, and execution-subject vectors
    ad_vec_dir = AD_BASE / "vectors"
    ag_vec_dir = AG_BASE / "vectors"
    ad_vec_manifest = strict_load(
        (ad_vec_dir / "wire-and-registry-vectors.json").read_bytes()
    )
    ag_vec_manifest = strict_load(
        (ag_vec_dir / "wire-and-execution-vectors.json").read_bytes()
    )

    # Registry raw-file pin vs JCS-reserialized digest, whitespace drift, and duplicate ID refusal
    default_reg_bytes = SIGNER_REGISTRY_PATH.read_bytes()
    _, default_file_digest, default_profiles = load_signer_registry_bytes(
        default_reg_bytes
    )
    require(
        default_file_digest == reg_digest
        and default_file_digest
        == ad_vec_manifest["registries"]["default_trusted"]["exact_file_digest"]
        and sha256_ref(jcs_canonical(strict_load(default_reg_bytes)))
        == ad_vec_manifest["registries"]["default_trusted"]["jcs_reserialized_digest"]
        and default_file_digest
        != ad_vec_manifest["registries"]["default_trusted"]["jcs_reserialized_digest"]
        and "machine-mldsa65-ed25519-sha512/v0" not in default_profiles,
        "default_registry_pin_basis_mismatch",
    )
    require(
        comp_reg_digest
        == ad_vec_manifest["registries"]["composite_example_fixture_only"][
            "exact_file_digest"
        ]
        and sha256_ref(jcs_canonical(comp_reg))
        == ad_vec_manifest["registries"]["composite_example_fixture_only"][
            "jcs_reserialized_digest"
        ]
        and comp_reg_digest
        != ad_vec_manifest["registries"]["composite_example_fixture_only"][
            "jcs_reserialized_digest"
        ],
        "composite_fixture_registry_pin_basis_mismatch",
    )
    # Duplicate profile_id in a registry must refuse as unknown_signer_profile
    dup_reg_obj = copy.deepcopy(strict_load(default_reg_bytes))
    dup_reg_obj["profiles"].append(copy.deepcopy(dup_reg_obj["profiles"][0]))
    expect_refusal(
        lambda: load_signer_registry_bytes(jcs_canonical(dup_reg_obj)),
        "unknown_signer_profile",
        exercised,
    )

    # All 9 pretty-formatted examples/*.json are non-canonical on disk and must refuse
    # non_canonical_payload when their raw wire subobject slice is fed to verify_proof
    for base_dir, illus_map in (
        (AD_BASE, ad_vec_manifest["illustrative_examples"]),
        (AG_BASE, ag_vec_manifest["illustrative_examples"]),
    ):
        for ex_name, meta in sorted(illus_map.items()):
            ex_raw = (base_dir / "examples" / ex_name).read_bytes()
            ex_doc, ex_slice = extract_signed_member_wire_span(
                ex_raw, meta["signed_member"]
            )
            is_canonical_on_disk = ex_slice == jcs_canonical(
                ex_doc[meta["signed_member"]]
            )
            require(
                is_canonical_on_disk is False
                and meta["canonical_subobject_on_disk"] is False,
                f"illustrative_example_unexpectedly_canonical:{ex_name}",
            )
            require(
                domain_digest(ex_doc["domain"], ex_doc[meta["signed_member"]])
                == meta["domain_bound_digest"],
                f"illustrative_example_digest_mismatch:{ex_name}",
            )
            use_comp = ex_name == "approval-decision-machine-composite.json"
            expect_refusal(
                lambda d=ex_doc, s=ex_slice, sk=meta["signed_member"], uc=use_comp: (
                    verify_proof(
                        d["domain"],
                        d[sk],
                        s,
                        d["signer_profile"],
                        d["proof"],
                        comp_reg_digest if uc else reg_digest,
                        comp_profiles if uc else profiles,
                        comp_enrolled if uc else enrolled,
                        renderer_keys,
                    )
                ),
                meta["wire_verifier_refusal_on_raw_example"],
                exercised,
            )

    # Positive canonical wire .ndjson vectors (verified from raw extracted wire bytes only)
    wire_schema_map = {
        "3leaps.approval-decision.v0": AD_BASE / "approval-decision.schema.json",
        "3leaps.policy-exception.v0": AD_BASE / "policy-exception.schema.json",
        "3leaps.action-grant.v0": AG_BASE / "action-grant.schema.json",
    }
    by_signed_digest: dict[str, set[str]] = {}
    with tempfile.TemporaryDirectory() as wire_tmp:
        wire_tmp_json = pathlib.Path(wire_tmp) / "wire-envelope.json"
        for vec_dir, manifest in (
            (ad_vec_dir, ad_vec_manifest),
            (ag_vec_dir, ag_vec_manifest),
        ):
            for entry in manifest["positive_wire_vectors"]:
                vec_path = vec_dir / entry["file"]
                raw_wire = vec_path.read_bytes()
                require(
                    raw_wire.count(b"\n") == 1 and raw_wire.endswith(b"\n"),
                    f"ndjson_line_framing:{entry['file']}",
                )
                wire_tmp_json.write_bytes(raw_wire)
                require(
                    shape_file(wire_schema_map[entry["domain"]], wire_tmp_json),
                    f"wire_vector_schema_shape:{entry['file']}",
                )
                require(
                    sha256_ref(raw_wire) == entry["record_digest"],
                    f"wire_record_digest_mismatch:{entry['file']}",
                )
                w_doc, w_slice = extract_signed_member_wire_span(
                    raw_wire, entry["signed_member"]
                )
                require(
                    sha256_ref(w_slice) == entry["signed_bytes_digest"],
                    f"wire_signed_bytes_digest_mismatch:{entry['file']}",
                )
                _, _, verified_digest = verify_proof(
                    w_doc["domain"],
                    w_doc[entry["signed_member"]],
                    w_slice,
                    w_doc["signer_profile"],
                    w_doc["proof"],
                    reg_digest,
                    profiles,
                    enrolled,
                    renderer_keys,
                )
                require(
                    verified_digest == entry["domain_bound_digest"],
                    f"wire_domain_bound_digest_mismatch:{entry['file']}",
                )
                by_signed_digest.setdefault(verified_digest, set()).add(
                    entry["record_digest"]
                )

                # Registry whitespace drift and JCS-reserialized registry pin both refuse unknown_signer_profile
                _, drifted_ws_digest, _ = load_signer_registry_bytes(
                    default_reg_bytes + b"\n"
                )
                jcs_reg_digest = ad_vec_manifest["registries"]["default_trusted"][
                    "jcs_reserialized_digest"
                ]
                for wrong_reg_digest in (drifted_ws_digest, jcs_reg_digest):
                    expect_refusal(
                        lambda wd=w_doc, ws=w_slice, sk=entry["signed_member"], wrd=wrong_reg_digest: (
                            verify_proof(
                                wd["domain"],
                                wd[sk],
                                ws,
                                wd["signer_profile"],
                                wd["proof"],
                                wrd,
                                profiles,
                                enrolled,
                                renderer_keys,
                            )
                        ),
                        "unknown_signer_profile",
                        exercised,
                    )

    # Outer reformatting changes whole-record SHA-256 while preserving domain-bound signed digest
    require(
        any(len(rec_digests) >= 2 for rec_digests in by_signed_digest.values()),
        "outer_reformatting_distinct_record_digest_not_exercised",
    )

    # Isolated negative wire .ndjson controls (inner whitespace, misordered keys, duplicate keys)
    for vec_dir, manifest in (
        (ad_vec_dir, ad_vec_manifest),
        (ag_vec_dir, ag_vec_manifest),
    ):
        for neg in manifest["negative_wire_vectors"]:
            raw_neg = (vec_dir / neg["file"]).read_bytes()

            def _run_neg_wire(rn=raw_neg, sk=neg["signed_member"]):
                ndoc, nslice = extract_signed_member_wire_span(rn, sk)
                verify_proof(
                    ndoc["domain"],
                    ndoc[sk],
                    nslice,
                    ndoc["signer_profile"],
                    ndoc["proof"],
                    reg_digest,
                    profiles,
                    enrolled,
                    renderer_keys,
                )

            expect_refusal(_run_neg_wire, neg["expected_refusal"], exercised)

    # Frozen 3leaps.action-grant-execution.v0 execution-subject vectors (distinguishing
    # projection_only rows on pre_authorized grants from confirm_each admission rows)
    for exec_vec in ag_vec_manifest["execution_subject_vectors"]:
        g_doc = strict_load((ROOT / exec_vec["grant_example"]).read_bytes())
        gp = g_doc["payload"]
        require(
            gp["constraints"]["confirmation_posture"]
            == exec_vec["grant_confirmation_posture"],
            f"exec_vec_posture_mismatch:{exec_vec['id']}",
        )
        if gp["constraints"]["confirmation_posture"] == "pre_authorized":
            require(
                exec_vec["vector_scope"] == "projection_only",
                f"pre_authorized_must_be_projection_only:{exec_vec['id']}",
            )
        require(
            domain_digest("3leaps.action-grant.v0", gp) == exec_vec["grant_digest"],
            f"exec_vec_grant_digest:{exec_vec['id']}",
        )
        op = gp["operation"]
        selected_prof = (
            op["issued_credential_profile"]
            if op["effect_class"] == "issues-credential"
            else op["operation_profile"]
        )
        require(
            selected_prof == exec_vec["expected_subject_profile"],
            f"exec_vec_profile_selection:{exec_vec['id']}",
        )
        q = exec_vec["quantities"]
        if "expected_run_objects" in exec_vec:
            require(
                q["batches"] * q["batch_objects"] == exec_vec["expected_run_objects"],
                f"exec_vec_run_objects:{exec_vec['id']}",
            )
        if "expected_run_bytes" in exec_vec:
            require(
                q["batches"] * q["batch_bytes"] == exec_vec["expected_run_bytes"],
                f"exec_vec_run_bytes:{exec_vec['id']}",
            )
        plan_in = exec_vec["plan"]
        got_subj = compute_execution_subject_digest(
            gp,
            exec_vec["params"],
            plan_digest=plan_in.get("plan_digest"),
            candidate_set_digest=plan_in.get("candidate_set_digest"),
            batches=q["batches"],
            batch_objects=q["batch_objects"],
            batch_bytes=q["batch_bytes"],
        )
        require(
            got_subj == exec_vec["expected_subject_digest"],
            f"exec_vec_subject_digest:{exec_vec['id']}",
        )
        if "matches_approval_request_example" in exec_vec:
            req_example = strict_load(
                (ROOT / exec_vec["matches_approval_request_example"]).read_bytes()
            )
            require(
                req_example["subject"]["subject_digest"] == got_subj
                and req_example["subject"]["profile_id"] == selected_prof["id"]
                and req_example["subject"]["profile_digest"] == selected_prof["digest"],
                f"exec_vec_request_example_mismatch:{exec_vec['id']}",
            )
        got_changed = compute_execution_subject_digest(
            gp,
            exec_vec["params"],
            plan_digest=plan_in.get("plan_digest"),
            candidate_set_digest=plan_in.get("candidate_set_digest"),
            batches=q["batches"],
            batch_objects=2,
            batch_bytes=q["batch_bytes"],
        )
        require(
            got_changed == exec_vec["changed_batch_objects_2_digest"]
            and got_changed != got_subj,
            f"exec_vec_changed_count_digest:{exec_vec['id']}",
        )
        if "changed_plan_digest" in exec_vec:
            got_plan_changed = compute_execution_subject_digest(
                gp,
                exec_vec["params"],
                plan_digest=exec_vec["changed_plan_digest"],
                candidate_set_digest=plan_in.get("candidate_set_digest"),
                batches=q["batches"],
                batch_objects=q["batch_objects"],
                batch_bytes=q["batch_bytes"],
            )
            require(
                got_plan_changed == exec_vec["changed_plan_subject_digest"]
                and got_plan_changed != got_subj,
                f"exec_vec_changed_plan_digest:{exec_vec['id']}",
            )

    # 1) Credential issuance is strictly one mint (1x1, 0 resource bytes):
    #    - multi-mint or non-zero batch_bytes refuses limit_exceeded BEFORE consumption
    #      (even when grant limits are widened), leaving grant_uses and consumed_decisions
    #      untouched so a subsequent valid 1x1x0 admission with the same decision succeeds.
    #    - changed plan_digest at 1x1x0 refuses stale_plan.
    ag_issue_wide = copy.deepcopy(ag_issue)
    ag_issue_wide["payload"]["constraints"]["limits"]["batch_size_max"] = 4
    ag_issue_wide["payload"]["constraints"]["limits"]["max_objects_per_run"] = 4
    ag_issue_wide["payload"]["constraints"]["limits"]["max_run_bytes"] = "1024"
    ag_issue_wide_raw = jcs_canonical(ag_issue_wide["payload"])
    ag_issue_wide["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_issue_wide["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
    )
    issue_subj_1 = compute_execution_subject_digest(
        ag_issue_wide["payload"],
        ag_issue_wide["payload"]["operation"]["inputs"],
        plan_digest=issue_obs["plan_digest"],
        batches=1,
        batch_objects=1,
        batch_bytes=0,
    )
    req_issue_1 = copy.deepcopy(req)
    req_issue_1["idempotency_key"] = "idem-issue-one-mint-01"
    req_issue_1["subject"]["subject_digest"] = issue_subj_1
    req_issue_1["request_fingerprint"] = compute_request_fingerprint(req_issue_1)
    dec_issue_1 = strict_load(
        (AD_BASE / "examples/approval-decision-sk-ssh.json").read_bytes()
    )
    dec_issue_1["intent"] = {
        "audience": req_issue_1["audience"],
        "challenge": req_issue_1["challenge"],
        "decision_id": "dec-issue-one-mint-01",
        "decision_kind": "action_grant_confirmation",
        "decision_version": 0,
        "expires_at": req_issue_1["expires_at"],
        "intended_approver": req_issue_1["intended_approver"],
        "issued_at": req_issue_1["issued_at"],
        "outcome": "allow",
        "policy_ref": req_issue_1["policy_ref"],
        "request_fingerprint": req_issue_1["request_fingerprint"],
        "request_id": req_issue_1["request_id"],
        "subject": copy.deepcopy(req_issue_1["subject"]),
    }
    dec_issue_1["decision_id"] = "dec-issue-one-mint-01"
    dec_issue_1["signer_profile"] = {"id": "sk-ssh/v0", "digest": reg_digest}
    dec_issue_1["proof"] = {
        "kind": "sk_ssh",
        "key_id": "sk-key-alice-01",
        "namespace": "3leaps-approval",
        "signature_b64": synthetic_sign_sk_ssh(
            domain_digest("3leaps.approval-decision.v0", dec_issue_1["intent"]),
            "3leaps-approval",
            "sk-key-alice-01",
            SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
        ),
    }
    st_mint = fresh_state("resource-broker-prod")
    for idx, bad_q in enumerate(((2, 1, 0), (1, 2, 0), (1, 1, 512))):
        expect_refusal(
            lambda bq=bad_q, i=idx: admit_and_run(
                [ag_issue_wide],
                ag_issue_wide_raw,
                dict(req_issue_1, idempotency_key=f"idem-issue-multimint-{i}"),
                st_mint,
                make_trusted_policy(),
                reg_digest,
                profiles,
                enrolled,
                renderer_keys,
                "2026-12-02T10:02:05Z",
                seat_grantee,
                decision=dec_issue_1,
                raw_decision_intent_bytes=jcs_canonical(dec_issue_1["intent"]),
                observations=issue_obs,
                batches=bq[0],
                batch_objects=bq[1],
                batch_bytes=bq[2],
            ),
            "limit_exceeded",
            exercised,
        )
    require(
        st_mint["grant_uses"] == {}
        and st_mint["consumed_decisions"] == set()
        and st_mint["idempotency"] == {},
        "multi_mint_refusal_mutated_consumption_state",
    )
    # Changed plan_digest at valid 1x1x0 mint quantities fails stale_plan
    expect_refusal(
        lambda: admit_and_run(
            [ag_issue_wide],
            ag_issue_wide_raw,
            dict(req_issue_1, idempotency_key="idem-issue-plan-mismatch"),
            fresh_state("resource-broker-prod"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T10:02:05Z",
            seat_grantee,
            decision=dec_issue_1,
            raw_decision_intent_bytes=jcs_canonical(dec_issue_1["intent"]),
            observations=dict(issue_obs, plan_digest="sha256:" + ("72" * 32)),
            batches=1,
            batch_objects=1,
            batch_bytes=0,
        ),
        "stale_plan",
        exercised,
    )
    # Valid 1x1x0 admission on st_mint still succeeds with dec_issue_1 (proving zero prior consumption)
    r_issue_ok = admit_and_run(
        [ag_issue_wide],
        ag_issue_wide_raw,
        req_issue_1,
        st_mint,
        make_trusted_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T10:02:05Z",
        seat_grantee,
        decision=dec_issue_1,
        raw_decision_intent_bytes=jcs_canonical(dec_issue_1["intent"]),
        observations=issue_obs,
        batches=1,
        batch_objects=1,
        batch_bytes=0,
    )
    require(
        r_issue_ok["outcome"] == "applied" and r_issue_ok["applied_count"] == 1,
        "one_mint_after_refusal_not_applied",
    )

    # 2) Non-issuance confirm_each operation (cleanup.prune, deletes-rebuildable):
    #    - changed-count stale_plan (1x1 -> 1x2) isolated from both budget limits and the
    #      credential-issuance one-mint rule;
    #    - multi-batch confirm_each success (2 x 3 x 512 -> applied_count == 6);
    #    - equal-total repartitioning (1 x 6 x 1024 vs 2 x 3 x 512 -> stale_plan);
    #    - per-batch budget multiplication (2 x 3 x 513 = 1026 > 1024 -> limit_exceeded).
    def make_prune_confirm_policy():
        tp = make_trusted_policy()
        tp["approval_delegations"] = set(tp["approval_delegations"]) | {
            (principal_key(alice), "cleanup-daemon-01", "action_grant_confirmation")
        }
        return tp

    ag_prune_ce = copy.deepcopy(ag_exact)
    ag_prune_ce["payload"]["constraints"]["lifetime"] = "expires"
    del ag_prune_ce["payload"]["constraints"]["exact_plan"]
    ag_prune_ce["payload"]["constraints"]["confirmation_posture"] = "confirm_each"
    ag_prune_ce["payload"]["constraints"]["limits"]["batch_size_max"] = 6
    ag_prune_ce["payload"]["constraints"]["limits"]["max_objects_per_run"] = 6
    ag_prune_ce["payload"]["constraints"]["limits"]["max_run_bytes"] = "1024"
    ag_prune_ce["payload"]["constraints"]["limits"]["runs_per_window"] = 8
    ag_prune_ce_raw = jcs_canonical(ag_prune_ce["payload"])
    ag_prune_ce["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.action-grant.v0", ag_prune_ce["payload"]),
        "3leaps-action-grant",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP,
    )
    with tempfile.TemporaryDirectory() as tmp_ce_dir:
        tmp_ce_path = pathlib.Path(tmp_ce_dir) / "ag-prune-ce.json"
        tmp_ce_path.write_text(json.dumps(ag_prune_ce), encoding="utf-8")
        require(
            shape_file(AG_BASE / "action-grant.schema.json", tmp_ce_path),
            "ag_prune_ce_schema_invalid",
        )

    def make_prune_req_and_dec(
        req_id: str, idem_key: str, b: int, bo: int, bb: int
    ) -> tuple[dict, dict]:
        subj_d = compute_execution_subject_digest(
            ag_prune_ce["payload"],
            {"min_age_days": 14},
            plan_digest=cleanup_obs["plan_digest"],
            candidate_set_digest=cleanup_obs["candidate_set_digest"],
            batches=b,
            batch_objects=bo,
            batch_bytes=bb,
        )
        op_prof = ag_prune_ce["payload"]["operation"]["operation_profile"]
        r_obj = {
            "capabilities": ["contract: approval-decision/v0"],
            "v": 0,
            "request_id": req_id,
            "idempotency_key": idem_key,
            "audience": "cleanup-daemon-01",
            "purpose": "action_grant_confirmation",
            "challenge": f"chg-{req_id}-abcdef01",
            "issued_at": "2026-12-02T09:04:00Z",
            "expires_at": "2026-12-02T09:15:00Z",
            "intended_approver": alice,
            "policy_ref": policy_ref,
            "subject": {
                "profile_id": op_prof["id"],
                "profile_digest": op_prof["digest"],
                "subject_digest": subj_d,
                "summary": f"Confirm cleanup.prune {b}x{bo} ({bb}B/batch)",
            },
        }
        r_obj["request_fingerprint"] = compute_request_fingerprint(r_obj)
        d_obj = strict_load(
            (AD_BASE / "examples/approval-decision-sk-ssh.json").read_bytes()
        )
        dec_id = f"dec-{req_id}"
        d_obj["decision_id"] = dec_id
        d_obj["intent"] = {
            "audience": r_obj["audience"],
            "challenge": r_obj["challenge"],
            "decision_id": dec_id,
            "decision_kind": "action_grant_confirmation",
            "decision_version": 0,
            "expires_at": r_obj["expires_at"],
            "intended_approver": alice,
            "issued_at": "2026-12-02T09:04:30Z",
            "outcome": "allow",
            "policy_ref": policy_ref,
            "request_fingerprint": r_obj["request_fingerprint"],
            "request_id": req_id,
            "subject": copy.deepcopy(r_obj["subject"]),
        }
        d_obj["signer_profile"] = {"id": "sk-ssh/v0", "digest": reg_digest}
        d_obj["proof"] = {
            "kind": "sk_ssh",
            "key_id": "sk-key-alice-01",
            "namespace": "3leaps-approval",
            "signature_b64": synthetic_sign_sk_ssh(
                domain_digest("3leaps.approval-decision.v0", d_obj["intent"]),
                "3leaps-approval",
                "sk-key-alice-01",
                SK_SSH_FLAG_UP,
            ),
        }
        return r_obj, d_obj

    # Non-issuance changed-count stale_plan control (1x1 -> 1x2 fails stale_plan, not limit_exceeded or one-mint)
    req_p1, dec_p1 = make_prune_req_and_dec(
        "req-prune-1x1", "idem-prune-1x1-ok", 1, 1, 0
    )
    r_p1_ok = admit_and_run(
        [ag_prune_ce],
        ag_prune_ce_raw,
        req_p1,
        fresh_state("cleanup-daemon-01"),
        make_prune_confirm_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T09:05:00Z",
        cleanup_grantee,
        decision=dec_p1,
        raw_decision_intent_bytes=jcs_canonical(dec_p1["intent"]),
        observations=cleanup_obs,
        argv_params={"min_age_days": 14},
        batches=1,
        batch_objects=1,
        batch_bytes=0,
    )
    require(
        r_p1_ok["outcome"] == "applied" and r_p1_ok["applied_count"] == 1,
        "prune_1x1_not_applied",
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_prune_ce],
            ag_prune_ce_raw,
            dict(req_p1, idempotency_key="idem-prune-1x2-stale"),
            fresh_state("cleanup-daemon-01"),
            make_prune_confirm_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            decision=dec_p1,
            raw_decision_intent_bytes=jcs_canonical(dec_p1["intent"]),
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
            batches=1,
            batch_objects=2,
            batch_bytes=0,
        ),
        "stale_plan",
        exercised,
    )

    # Non-issuance multi-batch confirm_each success (2 x 3 x 512 -> applied_count == 6)
    req_mb, dec_mb = make_prune_req_and_dec(
        "req-prune-2x3", "idem-prune-2x3-ok", 2, 3, 512
    )
    r_mb = admit_and_run(
        [ag_prune_ce],
        ag_prune_ce_raw,
        req_mb,
        fresh_state("cleanup-daemon-01"),
        make_prune_confirm_policy(),
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        "2026-12-02T09:05:00Z",
        cleanup_grantee,
        decision=dec_mb,
        raw_decision_intent_bytes=jcs_canonical(dec_mb["intent"]),
        observations=cleanup_obs,
        argv_params={"min_age_days": 14},
        batches=2,
        batch_objects=3,
        batch_bytes=512,
    )
    require(
        r_mb["outcome"] == "applied" and r_mb["applied_count"] == 6,
        "multibatch_applied_count_mismatch",
    )
    # Equal-total repartitioning (1 x 6 x 1024 vs 2 x 3 x 512) refuses stale_plan
    expect_refusal(
        lambda: admit_and_run(
            [ag_prune_ce],
            ag_prune_ce_raw,
            dict(req_mb, idempotency_key="idem-prune-repartition-1x6"),
            fresh_state("cleanup-daemon-01"),
            make_prune_confirm_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            decision=dec_mb,
            raw_decision_intent_bytes=jcs_canonical(dec_mb["intent"]),
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
            batches=1,
            batch_objects=6,
            batch_bytes=1024,
        ),
        "stale_plan",
        exercised,
    )
    # Per-batch byte multiplication (2 * 513 = 1026 > 1024) with matching confirmation refuses limit_exceeded
    req_mb_over, dec_mb_over = make_prune_req_and_dec(
        "req-prune-2x3-over", "idem-prune-2x3-byte-cap", 2, 3, 513
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_prune_ce],
            ag_prune_ce_raw,
            req_mb_over,
            fresh_state("cleanup-daemon-01"),
            make_prune_confirm_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            decision=dec_mb_over,
            raw_decision_intent_bytes=jcs_canonical(dec_mb_over["intent"]),
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
            batches=2,
            batch_objects=3,
            batch_bytes=513,
        ),
        "limit_exceeded",
        exercised,
    )

    # 5. Evidence disposition (evidence_disposition) controls, framed JCS preimage cross-test,
    #    bidirectional pairing, deciding_actor_kind, content_equality, and asymmetric no_decision rules
    ev_comp_schema_digest = sha256_ref(EVIDENCE_COMPANION_SCHEMA.read_bytes())
    require(
        ev_comp_schema_digest
        == ad_vec_manifest["companion_profiles"][EVIDENCE_COMPANION_PROFILE_ID][
            "exact_file_digest"
        ],
        "evidence_companion_schema_digest_mismatch",
    )

    ev_policy_ref = {
        "id": "policy-evidence-release-v1",
        "digest": "sha256:" + "12" * 32,
    }
    ev_prof_digest_pin = {
        "id": "content-inspection-report/v1",
        "digest": "sha256:" + "a1" * 32,
    }
    ev_prof_keyed_pin = {
        "id": "keyed-content-evaluation/v1",
        "digest": "sha256:" + "a2" * 32,
    }
    keyed_comm_prof_pin = {
        "id": "hmac-sha256-content-commitment/v1",
        "digest": "sha256:" + "b1" * 32,
    }
    candidate_bytes_1 = b"immutable-release-bundle-payload-v1\n"
    candidate_digest_1 = sha256_ref(candidate_bytes_1)
    key_rev_1 = "krev-2026-q4-01"
    key_secret_1 = b"synth-commitment-key-2026-q4-01"
    keyed_val_1 = (
        base64.urlsafe_b64encode(
            hmac.new(key_secret_1, candidate_bytes_1, hashlib.sha256).digest()
        )
        .rstrip(b"=")
        .decode("ascii")
    )

    endpoint_est_bytes = jcs_canonical(
        {
            "audience": "evidence-gate-prod",
            "evaluator_build": "inspector-2.4.0",
            "evaluator_id": "inspector-node-01",
            "expires_at": "2026-12-03T00:00:00Z",
            "issued_at": "2026-12-01T00:00:00Z",
            "policy_ref": ev_policy_ref,
        }
    )
    declared_intent_digest_bytes = jcs_canonical(
        {
            "action": "artifact.promote",
            "content_commitment": {"kind": "digest", "digest": candidate_digest_1},
            "destination": "catalog-public",
            "fixed_at": "2026-12-02T14:00:00Z",
        }
    )
    declared_intent_keyed_bytes = jcs_canonical(
        {
            "action": "artifact.export",
            "content_commitment": {
                "kind": "keyed",
                "key_revision": key_rev_1,
                "profile": keyed_comm_prof_pin,
                "value": keyed_val_1,
            },
            "destination": "partner-export-zone",
            "fixed_at": "2026-12-02T14:00:00Z",
        }
    )
    raw_ev_affirm_digest = jcs_canonical(
        {
            "content_commitment": {"kind": "digest", "digest": candidate_digest_1},
            "evaluated_at": "2026-12-02T14:01:00Z",
            "profile_id": ev_prof_digest_pin["id"],
            "result_class": "affirmative",
        }
    )
    raw_ev_negative_keyed = jcs_canonical(
        {
            "content_commitment": {
                "kind": "keyed",
                "key_revision": key_rev_1,
                "profile": keyed_comm_prof_pin,
                "value": keyed_val_1,
            },
            "evaluated_at": "2026-12-02T14:01:00Z",
            "profile_id": ev_prof_keyed_pin["id"],
            "result_class": "negative",
        }
    )

    def _extract_json_ev(expected_pid: str):
        def _run(raw_b: bytes) -> dict:
            doc = strict_load(raw_b)
            require(doc.get("profile_id") == expected_pid, "stale_plan")
            return {
                "result_class": doc["result_class"],
                "evaluated_at": doc["evaluated_at"],
                "content_commitment": doc["content_commitment"],
            }

        return _run

    supported_ev_profiles = {
        ev_prof_digest_pin["id"]: {
            "digest": ev_prof_digest_pin["digest"],
            "extract": _extract_json_ev(ev_prof_digest_pin["id"]),
        },
        ev_prof_keyed_pin["id"]: {
            "digest": ev_prof_keyed_pin["digest"],
            "extract": _extract_json_ev(ev_prof_keyed_pin["id"]),
        },
    }
    supported_keyed_profiles = {
        keyed_comm_prof_pin["id"]: keyed_comm_prof_pin["digest"]
    }
    held_keys_full = {(keyed_comm_prof_pin["id"], key_rev_1): key_secret_1}
    ev_delegations = {
        (principal_key(alice), "evidence-gate-prod", "evidence_disposition"),
        (principal_key(ev_service), "evidence-gate-prod", "evidence_disposition"),
        (principal_key(arch_seat), "evidence-gate-prod", "evidence_disposition"),
    }
    ev_all_tuples = hw_uv_tuples + seat_tuples

    req_ev_ex = strict_load(
        (AD_BASE / "examples/approval-request-evidence.json").read_bytes()
    )
    comp_ev_digest_ex = strict_load(
        (AD_BASE / "examples/evidence-decision-companion-digest.json").read_bytes()
    )
    comp_ev_keyed_deny_ex = strict_load(
        (AD_BASE / "examples/evidence-decision-companion-keyed.json").read_bytes()
    )
    wire_human_allow = (
        ad_vec_dir / "approval-decision-evidence-human-allow.canonical.ndjson"
    ).read_bytes()
    wire_svc_deny = (
        ad_vec_dir / "approval-decision-evidence-service-deny.canonical.ndjson"
    ).read_bytes()

    # Cross-test framed JCS projections against scripts/rfc8785-canonicalize.py and pinned canondocs 0.2.0
    jcs_crosstest_targets = [
        (
            "evidence-companion-digest-proj",
            evidence_subject_projection(comp_ev_digest_ex),
        ),
        (
            "evidence-companion-keyed-proj",
            evidence_subject_projection(comp_ev_keyed_deny_ex),
        ),
        (
            "evidence-human-allow-intent",
            strict_load(wire_human_allow)["intent"],
        ),
        (
            "evidence-svc-deny-intent",
            strict_load(wire_svc_deny)["intent"],
        ),
    ]
    canondocs_status, canondocs_vectors = run_canondocs_jcs_crosstest(
        jcs_crosstest_targets
    )
    # Self-controls on canondocs CI requirement and version pin
    ci_missing_caught = False
    try:
        run_canondocs_jcs_crosstest(
            jcs_crosstest_targets[:1],
            canondocs_bin_override="",
            in_ci_override=True,
        )
    except Refusal as err:
        ci_missing_caught = str(err) == "canondocs_missing_in_ci"
    require(ci_missing_caught, "canondocs_ci_missing_self_control_failed")
    with tempfile.TemporaryDirectory() as mock_cd_dir:
        mock_cd = pathlib.Path(mock_cd_dir) / "canondocs_mock.py"
        mock_cd.write_text(
            "import sys\n"
            "if sys.argv[1:] == ['version']:\n"
            "    print('canondocs 0.1.9')\n"
            "    sys.exit(0)\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        ver_mismatch_caught = False
        try:
            run_canondocs_jcs_crosstest(
                jcs_crosstest_targets[:1],
                canondocs_bin_override=str(mock_cd),
                in_ci_override=False,
            )
        except Refusal as err:
            ver_mismatch_caught = str(err).startswith("canondocs_version_mismatch:")
        require(ver_mismatch_caught, "canondocs_version_pin_self_control_failed")

    # Positive 1: Human sk-ssh/v0 allow with digest commitment -> deciding_actor_kind == "human", content_equality == "verified"
    comp_human_wire = copy.deepcopy(comp_ev_digest_ex)
    comp_human_wire["decision_ref"]["digest"] = sha256_ref(wire_human_allow)
    res_human_ok = verify_evidence_disposition(
        comp_human_wire,
        req_ev_ex,
        wire_human_allow,
        raw_ev_affirm_digest,
        endpoint_est_bytes,
        declared_intent_digest_bytes,
        candidate_bytes_1,
        "evidence-gate-prod",
        ev_policy_ref,
        ev_comp_schema_digest,
        "2026-12-02T14:04:00Z",
        ev_all_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        supported_ev_profiles,
        supported_keyed_profiles,
        held_keys_full,
        [],
        ev_delegations,
    )
    require(
        res_human_ok["eligible"] is True
        and res_human_ok["outcome"] == "allow"
        and res_human_ok["deciding_actor_kind"] == "human"
        and res_human_ok["content_equality"] == "verified",
        "evidence_human_allow_failed",
    )
    # decision_ref sits outside subject_digest preimage (changing decision_ref.digest does not alter subject_digest)
    require(
        compute_evidence_subject_digest(comp_human_wire)
        == compute_evidence_subject_digest(comp_ev_digest_ex)
        and sha256_ref(jcs_canonical(comp_human_wire))
        != compute_evidence_subject_digest(comp_human_wire),
        "evidence_subject_preimage_framing_mismatch",
    )

    # Positive 2: Service machine-ed25519/v0 deny over result_class == "negative"
    comp_svc_deny_wire = copy.deepcopy(comp_ev_keyed_deny_ex)
    comp_svc_deny_wire["decision_ref"]["digest"] = sha256_ref(wire_svc_deny)
    dec_svc_deny_doc = strict_load(wire_svc_deny)
    req_svc_deny = {
        "capabilities": ["contract: approval-decision/v0"],
        "v": 0,
        "request_id": dec_svc_deny_doc["intent"]["request_id"],
        "dedupe_key": "dedupe-req-ev-20261202-0002",
        "idempotency_key": "idem-ev-20261202-0002-abcdef",
        "audience": "evidence-gate-prod",
        "purpose": "evidence_disposition",
        "subject": copy.deepcopy(dec_svc_deny_doc["intent"]["subject"]),
        "intended_approver": ev_service,
        "policy_ref": ev_policy_ref,
        "challenge": dec_svc_deny_doc["intent"]["challenge"],
        "issued_at": "2026-12-02T14:04:00Z",
        "expires_at": "2026-12-02T14:19:00Z",
        "request_fingerprint": dec_svc_deny_doc["intent"]["request_fingerprint"],
    }
    res_svc_deny = verify_evidence_disposition(
        comp_svc_deny_wire,
        req_svc_deny,
        wire_svc_deny,
        raw_ev_negative_keyed,
        endpoint_est_bytes,
        declared_intent_keyed_bytes,
        candidate_bytes_1,
        "evidence-gate-prod",
        ev_policy_ref,
        ev_comp_schema_digest,
        "2026-12-02T14:05:00Z",
        ev_all_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        supported_ev_profiles,
        supported_keyed_profiles,
        held_keys_full,
        [],
        ev_delegations,
    )
    require(
        res_svc_deny["eligible"] is False
        and res_svc_deny["outcome"] == "deny"
        and res_svc_deny["deciding_actor_kind"] == "service"
        and res_svc_deny["content_equality"] == "verified",
        "evidence_service_deny_failed",
    )

    # Semantic vectors from wire-and-registry-vectors.json:
    # (1) explicit allow over no_decision -> evidence_unsatisfied
    # (2) validly signed false affirmative over unchanged no_decision raw evidence -> evidence_unsatisfied
    # (3) service allow with keyed commitment (verified via held key AND via context-bound independent comparison)
    sem_vecs = {
        v["id"]: v for v in ad_vec_manifest["evidence_disposition_semantic_vectors"]
    }
    for neg_id in (
        "explicit-allow-over-no-decision",
        "signed-false-affirmative-over-unchanged-no-decision-evidence",
    ):
        sv = sem_vecs[neg_id]
        sv_wire = (ad_vec_dir / sv["decision_wire_file"]).read_bytes()
        expect_refusal(
            lambda s=sv, sw=sv_wire: verify_evidence_disposition(
                s["companion"],
                s["request"],
                sw,
                s["raw_evidence_utf8"].encode("utf-8"),
                endpoint_est_bytes,
                declared_intent_digest_bytes,
                candidate_bytes_1,
                "evidence-gate-prod",
                ev_policy_ref,
                ev_comp_schema_digest,
                "2026-12-02T14:06:00Z",
                ev_all_tuples,
                reg_digest,
                profiles,
                enrolled,
                renderer_keys,
                supported_ev_profiles,
                supported_keyed_profiles,
                held_keys_full,
                [],
                ev_delegations,
            ),
            sv["expected_refusal"],
            exercised,
        )

    sv_keyed = sem_vecs["service-allow-keyed-commitment"]
    sv_keyed_wire = (ad_vec_dir / sv_keyed["decision_wire_file"]).read_bytes()
    sv_keyed_raw_ev = sv_keyed["raw_evidence_utf8"].encode("utf-8")

    # Keyed commitment WITHOUT key and WITHOUT independent comparison -> content_equality: "unverified" -> insufficient_evidence
    expect_refusal(
        lambda: verify_evidence_disposition(
            sv_keyed["companion"],
            sv_keyed["request"],
            sv_keyed_wire,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            {},
            [],
            ev_delegations,
        ),
        "insufficient_evidence",
        exercised,
    )

    # Inbound unsigned assessment claiming content_equality=="verified" on unverified wire envelope carries zero weight -> still insufficient_evidence
    dec_forged_assess = strict_load(sv_keyed_wire)
    dec_forged_assess["assessment"] = {
        "verified_actor": ev_service,
        "deciding_actor_kind": "service",
        "key_custody": "software",
        "user_presence": "not_applicable",
        "user_verification": "not_applicable",
        "content_equality": "verified",
        "assessed_at": "2026-12-02T14:05:59Z",
    }
    wire_forged_assess = jcs_canonical(dec_forged_assess) + b"\n"
    comp_forged_assess = copy.deepcopy(sv_keyed["companion"])
    comp_forged_assess["decision_ref"]["digest"] = sha256_ref(wire_forged_assess)
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_forged_assess,
            sv_keyed["request"],
            wire_forged_assess,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            {},
            [],
            ev_delegations,
        ),
        "insufficient_evidence",
        exercised,
    )

    # Keyed commitment WITHOUT key, WITH valid context-bound independent comparison -> content_equality: "verified"
    valid_indep_comp = {
        "candidate_digest": candidate_digest_1,
        "profile": keyed_comm_prof_pin,
        "key_revision": key_rev_1,
        "commitment_value": keyed_val_1,
        "evidence_digest": sha256_ref(sv_keyed_raw_ev),
        "matched": True,
    }
    res_keyed_indep = verify_evidence_disposition(
        sv_keyed["companion"],
        sv_keyed["request"],
        sv_keyed_wire,
        sv_keyed_raw_ev,
        endpoint_est_bytes,
        declared_intent_keyed_bytes,
        candidate_bytes_1,
        "evidence-gate-prod",
        ev_policy_ref,
        ev_comp_schema_digest,
        "2026-12-02T14:06:00Z",
        ev_all_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        supported_ev_profiles,
        supported_keyed_profiles,
        {},
        [valid_indep_comp],
        ev_delegations,
    )
    require(
        res_keyed_indep["eligible"] is True
        and res_keyed_indep["deciding_actor_kind"] == "service"
        and res_keyed_indep["content_equality"] == "verified",
        "keyed_independent_comparison_failed",
    )

    # Replay of valid independent comparison against substituted candidate bytes -> unverified / insufficient_evidence
    expect_refusal(
        lambda: verify_evidence_disposition(
            sv_keyed["companion"],
            sv_keyed["request"],
            sv_keyed_wire,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            b"substituted-other-payload-bytes\n",
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            {},
            [valid_indep_comp],
            ev_delegations,
        ),
        "insufficient_evidence",
        exercised,
    )

    # Replay of independent comparison from a different evidence_digest context -> insufficient_evidence
    replayed_other_ctx = dict(valid_indep_comp, evidence_digest="sha256:" + "99" * 32)
    expect_refusal(
        lambda: verify_evidence_disposition(
            sv_keyed["companion"],
            sv_keyed["request"],
            sv_keyed_wire,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            {},
            [replayed_other_ctx],
            ev_delegations,
        ),
        "insufficient_evidence",
        exercised,
    )

    # Substituted candidate bytes when verifier holds the key -> content_equality: "mismatch" -> stale_plan
    expect_refusal(
        lambda: verify_evidence_disposition(
            sv_keyed["companion"],
            sv_keyed["request"],
            sv_keyed_wire,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            b"substituted-other-payload-bytes\n",
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
        ),
        "stale_plan",
        exercised,
    )

    # Wrong key_revision (verifier holds a different secret under krev-2026-q4-01 or commitment claims wrong revision) -> mismatch -> stale_plan
    wrong_key_held = {(keyed_comm_prof_pin["id"], key_rev_1): b"wrong-rotated-secret"}
    expect_refusal(
        lambda: verify_evidence_disposition(
            sv_keyed["companion"],
            sv_keyed["request"],
            sv_keyed_wire,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            wrong_key_held,
            [],
            ev_delegations,
        ),
        "stale_plan",
        exercised,
    )

    # Unsupported evidence_profile and unsupported keyed commitment profile -> unsupported
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_human_wire,
            req_ev_ex,
            wire_human_allow,
            raw_ev_affirm_digest,
            endpoint_est_bytes,
            declared_intent_digest_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:04:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            {},
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
        ),
        "unsupported",
        exercised,
    )
    expect_refusal(
        lambda: verify_evidence_disposition(
            sv_keyed["companion"],
            sv_keyed["request"],
            sv_keyed_wire,
            sv_keyed_raw_ev,
            endpoint_est_bytes,
            declared_intent_keyed_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:06:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            {},
            held_keys_full,
            [],
            ev_delegations,
        ),
        "unsupported",
        exercised,
    )

    # Wrong audience -> audience_mismatch
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_human_wire,
            req_ev_ex,
            wire_human_allow,
            raw_ev_affirm_digest,
            endpoint_est_bytes,
            declared_intent_digest_bytes,
            candidate_bytes_1,
            "other-gate-audience",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:04:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
        ),
        "audience_mismatch",
        exercised,
    )

    # Pre-evaluation declared_intent missing content_commitment or carrying mismatched content_commitment -> stale_plan
    for bad_intent_doc in (
        {
            "action": "artifact.promote",
            "destination": "catalog-public",
            "fixed_at": "2026-12-02T14:00:00Z",
        },
        {
            "action": "artifact.promote",
            "content_commitment": {"kind": "digest", "digest": "sha256:" + "dd" * 32},
            "destination": "catalog-public",
            "fixed_at": "2026-12-02T14:00:00Z",
        },
    ):
        bad_intent_bytes = jcs_canonical(bad_intent_doc)
        comp_bad_intent = copy.deepcopy(comp_ev_digest_ex)
        comp_bad_intent["declared_intent"]["digest"] = sha256_ref(bad_intent_bytes)
        req_bad_intent = copy.deepcopy(req_ev_ex)
        req_bad_intent["subject"]["subject_digest"] = compute_evidence_subject_digest(
            comp_bad_intent
        )
        req_bad_intent["request_fingerprint"] = compute_request_fingerprint(
            req_bad_intent
        )
        dec_bad_intent = strict_load(wire_human_allow)
        dec_bad_intent["intent"]["subject"] = copy.deepcopy(req_bad_intent["subject"])
        dec_bad_intent["intent"]["request_fingerprint"] = req_bad_intent[
            "request_fingerprint"
        ]
        dec_bad_intent["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
            domain_digest("3leaps.approval-decision.v0", dec_bad_intent["intent"]),
            "3leaps-approval-decision",
            "sk-key-alice-01",
            SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
        )
        wire_bad_intent = jcs_canonical(dec_bad_intent) + b"\n"
        comp_bad_intent["decision_ref"]["digest"] = sha256_ref(wire_bad_intent)
        expect_refusal(
            lambda cb=comp_bad_intent, rb=req_bad_intent, wb=wire_bad_intent, ib=bad_intent_bytes: (
                verify_evidence_disposition(
                    cb,
                    rb,
                    wb,
                    raw_ev_affirm_digest,
                    endpoint_est_bytes,
                    ib,
                    candidate_bytes_1,
                    "evidence-gate-prod",
                    ev_policy_ref,
                    ev_comp_schema_digest,
                    "2026-12-02T14:04:00Z",
                    ev_all_tuples,
                    reg_digest,
                    profiles,
                    enrolled,
                    renderer_keys,
                    supported_ev_profiles,
                    supported_keyed_profiles,
                    held_keys_full,
                    [],
                    ev_delegations,
                )
            ),
            "stale_plan",
            exercised,
        )

    # Pre-evaluation temporal ordering violation (declared_intent fixed AFTER evaluated_at) -> stale_plan
    late_intent_bytes = jcs_canonical(
        {
            "action": "artifact.promote",
            "content_commitment": {"kind": "digest", "digest": candidate_digest_1},
            "destination": "catalog-public",
            "fixed_at": "2026-12-02T14:01:30Z",
        }
    )
    comp_late_intent = copy.deepcopy(comp_ev_digest_ex)
    comp_late_intent["declared_intent"]["digest"] = sha256_ref(late_intent_bytes)
    req_late = copy.deepcopy(req_ev_ex)
    req_late["subject"]["subject_digest"] = compute_evidence_subject_digest(
        comp_late_intent
    )
    req_late["request_fingerprint"] = compute_request_fingerprint(req_late)
    dec_late_obj = strict_load(wire_human_allow)
    dec_late_obj["intent"]["subject"] = copy.deepcopy(req_late["subject"])
    dec_late_obj["intent"]["request_fingerprint"] = req_late["request_fingerprint"]
    dec_late_obj["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_late_obj["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
    )
    wire_late = jcs_canonical(dec_late_obj) + b"\n"
    comp_late_intent["decision_ref"]["digest"] = sha256_ref(wire_late)
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_late_intent,
            req_late,
            wire_late,
            raw_ev_affirm_digest,
            endpoint_est_bytes,
            late_intent_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:04:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
        ),
        "stale_plan",
        exercised,
    )

    # Bidirectional substitution controls:
    # (a) evidence_disposition subject/request presented under review_disposition decision_kind -> stale_plan
    dec_as_review = strict_load(wire_human_allow)
    dec_as_review["intent"]["decision_kind"] = "review_disposition"
    dec_as_review["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_as_review["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
    )
    wire_as_review = jcs_canonical(dec_as_review) + b"\n"
    comp_as_review = copy.deepcopy(comp_human_wire)
    comp_as_review["decision_ref"]["digest"] = sha256_ref(wire_as_review)
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_as_review,
            req_ev_ex,
            wire_as_review,
            raw_ev_affirm_digest,
            endpoint_est_bytes,
            declared_intent_digest_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:04:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
        ),
        "stale_plan",
        exercised,
    )
    # (b) review-decision-companion/v0 subject presented under evidence_disposition decision_kind -> stale_plan
    req_wrong_prof = copy.deepcopy(req_ev_ex)
    req_wrong_prof["subject"]["profile_id"] = "review-decision-companion/v0"
    req_wrong_prof["request_fingerprint"] = compute_request_fingerprint(req_wrong_prof)
    dec_wrong_prof = strict_load(wire_human_allow)
    dec_wrong_prof["intent"]["subject"] = copy.deepcopy(req_wrong_prof["subject"])
    dec_wrong_prof["intent"]["request_fingerprint"] = req_wrong_prof[
        "request_fingerprint"
    ]
    dec_wrong_prof["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_wrong_prof["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
    )
    wire_wrong_prof = jcs_canonical(dec_wrong_prof) + b"\n"
    comp_wrong_prof = copy.deepcopy(comp_human_wire)
    comp_wrong_prof["decision_ref"]["digest"] = sha256_ref(wire_wrong_prof)
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_wrong_prof,
            req_wrong_prof,
            wire_wrong_prof,
            raw_ev_affirm_digest,
            endpoint_est_bytes,
            declared_intent_digest_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:04:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
        ),
        "stale_plan",
        exercised,
    )
    # (c) evidence_disposition request + decision presented to action-grant confirmation -> stale_plan
    req_ev_for_grant = copy.deepcopy(req_ev_ex)
    req_ev_for_grant["idempotency_key"] = "idem-ev-grant-sub-0001"
    req_ev_for_grant["audience"] = "cleanup-daemon-01"
    req_ev_for_grant["policy_ref"] = policy_ref
    req_ev_for_grant["request_fingerprint"] = compute_request_fingerprint(
        req_ev_for_grant
    )
    dec_ev_for_grant = strict_load(wire_human_allow)
    dec_ev_for_grant["intent"]["audience"] = "cleanup-daemon-01"
    dec_ev_for_grant["intent"]["policy_ref"] = policy_ref
    dec_ev_for_grant["intent"]["request_fingerprint"] = req_ev_for_grant[
        "request_fingerprint"
    ]
    dec_ev_for_grant["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_ev_for_grant["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_prune_ce],
            ag_prune_ce_raw,
            req_ev_for_grant,
            fresh_state("cleanup-daemon-01"),
            make_prune_confirm_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T14:04:00Z",
            cleanup_grantee,
            decision=dec_ev_for_grant,
            raw_decision_intent_bytes=jcs_canonical(dec_ev_for_grant["intent"]),
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
            batches=1,
            batch_objects=1,
            batch_bytes=0,
        ),
        "stale_plan",
        exercised,
    )
    # (d) pre_authorized grant invoked with valid action-grant subject but purpose == "evidence_disposition" -> stale_plan
    req_preauth_ev_purpose = copy.deepcopy(req1)
    req_preauth_ev_purpose["idempotency_key"] = "idem-preauth-ev-purpose-0001"
    req_preauth_ev_purpose["purpose"] = "evidence_disposition"
    req_preauth_ev_purpose["policy_ref"] = policy_ref
    req_preauth_ev_purpose["request_fingerprint"] = compute_request_fingerprint(
        req_preauth_ev_purpose
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_exact],
            ag_exact_raw,
            req_preauth_ev_purpose,
            fresh_state("cleanup-daemon-01"),
            make_trusted_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T09:05:00Z",
            cleanup_grantee,
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
        ),
        "stale_plan",
        exercised,
    )
    # (e) confirm_each grant invoked with valid action-grant request/subject but decision_kind == "evidence_disposition" -> stale_plan
    req_ce_valid = make_req(
        "cleanup-daemon-01",
        "req-ce-ev-kind-001",
        "idem-ce-ev-kind-0001",
        "2026-12-02T09:00:00Z",
        "2026-12-02T15:00:00Z",
        alice,
        {
            "profile_id": ag_prune_ce["payload"]["operation"]["operation_profile"][
                "id"
            ],
            "profile_digest": ag_prune_ce["payload"]["operation"]["operation_profile"][
                "digest"
            ],
            "subject_digest": compute_execution_subject_digest(
                ag_prune_ce["payload"], {"min_age_days": 14}
            ),
        },
    )
    req_ce_valid["policy_ref"] = policy_ref
    req_ce_valid["request_fingerprint"] = compute_request_fingerprint(req_ce_valid)
    dec_ce_ev_kind = {
        "capabilities": ["contract: approval-decision/v0"],
        "v": 0,
        "decision_id": "dec-ce-ev-kind-001",
        "domain": "3leaps.approval-decision.v0",
        "intent": {
            "audience": "cleanup-daemon-01",
            "challenge": req_ce_valid["challenge"],
            "decision_id": "dec-ce-ev-kind-001",
            "decision_kind": "evidence_disposition",
            "decision_version": 0,
            "expires_at": "2026-12-02T15:00:00Z",
            "intended_approver": alice,
            "issued_at": "2026-12-02T14:03:00Z",
            "outcome": "allow",
            "policy_ref": policy_ref,
            "request_fingerprint": req_ce_valid["request_fingerprint"],
            "request_id": req_ce_valid["request_id"],
            "subject": copy.deepcopy(req_ce_valid["subject"]),
        },
        "signer_profile": {"id": "sk-ssh/v0", "digest": reg_digest},
        "proof": {
            "kind": "sk_ssh",
            "namespace": "3leaps-approval-decision",
            "key_id": "sk-key-alice-01",
            "signature_b64": "",
        },
    }
    dec_ce_ev_kind["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_ce_ev_kind["intent"]),
        "3leaps-approval-decision",
        "sk-key-alice-01",
        SK_SSH_FLAG_UP | SK_SSH_FLAG_UV,
    )
    expect_refusal(
        lambda: admit_and_run(
            [ag_prune_ce],
            ag_prune_ce_raw,
            req_ce_valid,
            fresh_state("cleanup-daemon-01"),
            make_prune_confirm_policy(),
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            "2026-12-02T14:04:00Z",
            cleanup_grantee,
            decision=dec_ce_ev_kind,
            raw_decision_intent_bytes=jcs_canonical(dec_ce_ev_kind["intent"]),
            observations=cleanup_obs,
            argv_params={"min_age_days": 14},
            batches=1,
            batch_objects=1,
            batch_bytes=0,
        ),
        "stale_plan",
        exercised,
    )
    # (f) verify_review_companion reverse-pairing controls (evidence-decision-companion/v0 profile or evidence_disposition kind on primary/countersig -> stale_plan)
    dec_rev_ev_prof = copy.deepcopy(dec_mach)
    dec_rev_ev_prof["intent"]["subject"]["profile_id"] = EVIDENCE_COMPANION_PROFILE_ID
    dec_rev_ev_prof["proof"]["signature_b64"] = synthetic_sign_machine(
        domain_digest("3leaps.approval-decision.v0", dec_rev_ev_prof["intent"]),
        "seat-key-arch-01",
    )
    dec_rev_ev_prof_bytes = jcs_canonical(dec_rev_ev_prof)
    comp_rev_ev_prof = copy.deepcopy(companion)
    comp_rev_ev_prof["decision_ref"]["digest"] = sha256_ref(dec_rev_ev_prof_bytes)
    dec_rev_ev_prof["intent"]["subject"]["subject_digest"] = (
        compute_review_subject_digest(comp_rev_ev_prof)
    )
    dec_rev_ev_prof["proof"]["signature_b64"] = synthetic_sign_machine(
        domain_digest("3leaps.approval-decision.v0", dec_rev_ev_prof["intent"]),
        "seat-key-arch-01",
    )
    dec_rev_ev_prof_bytes = jcs_canonical(dec_rev_ev_prof)
    comp_rev_ev_prof["decision_ref"]["digest"] = sha256_ref(dec_rev_ev_prof_bytes)
    expect_refusal(
        lambda: verify_review_companion(
            comp_rev_ev_prof,
            dec_rev_ev_prof_bytes,
            jcs_canonical(dec_rev_ev_prof["intent"]),
            {
                "dec-countersig-20261202-001": (
                    dec_csig_bytes,
                    jcs_canonical(dec_csig["intent"]),
                )
            },
            review_auth,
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

    dec_rev_ev_kind = copy.deepcopy(dec_mach)
    dec_rev_ev_kind["intent"]["decision_kind"] = "evidence_disposition"
    dec_rev_ev_kind["intent"]["policy_ref"] = ev_policy_ref
    dec_rev_ev_kind["proof"]["signature_b64"] = synthetic_sign_machine(
        domain_digest("3leaps.approval-decision.v0", dec_rev_ev_kind["intent"]),
        "seat-key-arch-01",
    )
    dec_rev_ev_kind_bytes = jcs_canonical(dec_rev_ev_kind)
    comp_rev_ev_kind = copy.deepcopy(companion)
    comp_rev_ev_kind["decision_ref"]["digest"] = sha256_ref(dec_rev_ev_kind_bytes)
    expect_refusal(
        lambda: verify_review_companion(
            comp_rev_ev_kind,
            dec_rev_ev_kind_bytes,
            jcs_canonical(dec_rev_ev_kind["intent"]),
            {
                "dec-countersig-20261202-001": (
                    dec_csig_bytes,
                    jcs_canonical(dec_csig["intent"]),
                )
            },
            review_auth,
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

    dec_csig_ev_prof = copy.deepcopy(dec_csig)
    dec_csig_ev_prof["intent"]["subject"]["profile_id"] = EVIDENCE_COMPANION_PROFILE_ID
    dec_csig_ev_prof["proof"]["signature_b64"] = synthetic_sign_sk_ssh(
        domain_digest("3leaps.approval-decision.v0", dec_csig_ev_prof["intent"]),
        "3leaps-approval-decision",
        "sk-key-bob-01",
        SK_SSH_FLAG_UP,
    )
    dec_csig_ev_prof_bytes = jcs_canonical(dec_csig_ev_prof)
    comp_csig_ev = copy.deepcopy(companion)
    comp_csig_ev["countersignature_refs"][0]["digest"] = sha256_ref(
        dec_csig_ev_prof_bytes
    )
    dec_mach_for_csig_ev = copy.deepcopy(dec_mach)
    dec_mach_for_csig_ev["intent"]["subject"]["subject_digest"] = (
        compute_review_subject_digest(comp_csig_ev)
    )
    dec_mach_for_csig_ev["proof"]["signature_b64"] = synthetic_sign_machine(
        domain_digest("3leaps.approval-decision.v0", dec_mach_for_csig_ev["intent"]),
        "seat-key-arch-01",
    )
    dec_mach_for_csig_ev_bytes = jcs_canonical(dec_mach_for_csig_ev)
    comp_csig_ev["decision_ref"]["digest"] = sha256_ref(dec_mach_for_csig_ev_bytes)
    expect_refusal(
        lambda: verify_review_companion(
            comp_csig_ev,
            dec_mach_for_csig_ev_bytes,
            jcs_canonical(dec_mach_for_csig_ev["intent"]),
            {
                "dec-countersig-20261202-001": (
                    dec_csig_ev_prof_bytes,
                    jcs_canonical(dec_csig_ev_prof["intent"]),
                )
            },
            review_auth,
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

    # Seat/role principal without unambiguous human/service enrollment -> deciding_actor_kind is None -> refused when established actor kind is required
    require(
        derive_deciding_actor_kind("machine-ed25519/v0", enrolled["seat-key-arch-01"])
        is None,
        "seat_principal_must_not_establish_human_or_service",
    )
    req_seat_ev = copy.deepcopy(req_ev_ex)
    req_seat_ev["intended_approver"] = arch_seat
    req_seat_ev["request_fingerprint"] = compute_request_fingerprint(req_seat_ev)
    dec_seat_ev = strict_load(wire_human_allow)
    dec_seat_ev["intent"]["intended_approver"] = arch_seat
    dec_seat_ev["intent"]["request_fingerprint"] = req_seat_ev["request_fingerprint"]
    dec_seat_ev["signer_profile"] = {"id": "machine-ed25519/v0", "digest": reg_digest}
    dec_seat_ev["proof"] = {
        "kind": "machine_ed25519",
        "key_id": "seat-key-arch-01",
        "signature_b64": synthetic_sign_machine(
            domain_digest("3leaps.approval-decision.v0", dec_seat_ev["intent"]),
            "seat-key-arch-01",
        ),
    }
    wire_seat_ev = jcs_canonical(dec_seat_ev) + b"\n"
    comp_seat_ev = copy.deepcopy(comp_human_wire)
    comp_seat_ev["decision_ref"]["digest"] = sha256_ref(wire_seat_ev)
    expect_refusal(
        lambda: verify_evidence_disposition(
            comp_seat_ev,
            req_seat_ev,
            wire_seat_ev,
            raw_ev_affirm_digest,
            endpoint_est_bytes,
            declared_intent_digest_bytes,
            candidate_bytes_1,
            "evidence-gate-prod",
            ev_policy_ref,
            ev_comp_schema_digest,
            "2026-12-02T14:04:00Z",
            ev_all_tuples,
            reg_digest,
            profiles,
            enrolled,
            renderer_keys,
            supported_ev_profiles,
            supported_keyed_profiles,
            held_keys_full,
            [],
            ev_delegations,
            require_established_actor_kind=True,
        ),
        "wrong_principal",
        exercised,
    )
    res_seat_unresolved = verify_evidence_disposition(
        comp_seat_ev,
        req_seat_ev,
        wire_seat_ev,
        raw_ev_affirm_digest,
        endpoint_est_bytes,
        declared_intent_digest_bytes,
        candidate_bytes_1,
        "evidence-gate-prod",
        ev_policy_ref,
        ev_comp_schema_digest,
        "2026-12-02T14:04:00Z",
        ev_all_tuples,
        reg_digest,
        profiles,
        enrolled,
        renderer_keys,
        supported_ev_profiles,
        supported_keyed_profiles,
        held_keys_full,
        [],
        ev_delegations,
        require_established_actor_kind=False,
    )
    require(
        res_seat_unresolved["deciding_actor_kind"] is None,
        "seat_deciding_actor_kind_expected_none",
    )

    # 6. Assert documented refusal reasons parity across both standards
    doc_reasons = documented_reasons(AD_STANDARD) | documented_reasons(AG_STANDARD)
    require(
        exercised == doc_reasons,
        "reason_table_drift:undocumented="
        + ",".join(sorted(exercised - doc_reasons))
        + ":unexercised="
        + ",".join(sorted(doc_reasons - exercised)),
    )

    summary_out = {
        "positive_objects": len(positive_pairs) + 1,
        "schema_rejects": len(reject_pairs),
        "refusal_reasons_exercised": len(exercised),
        "canondocs_jcs_crosstest": canondocs_status,
        "proof_model": "synthetic_offline_binding",
        "runtime_qualification": "none",
    }
    if canondocs_status == "verified":
        summary_out["canondocs_jcs_vectors"] = canondocs_vectors
    print(json.dumps(summary_out))


if __name__ == "__main__":
    try:
        main()
    except Refusal as error:
        print("[!!] action-grant controls: " + str(error), file=sys.stderr)
        sys.exit(1)

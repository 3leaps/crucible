#!/usr/bin/env python3
"""Controls for identity-evidence/v0 host and process identifier/declaration profiles."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import pathlib
import re
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROFILES_DIR = ROOT / "schemas/identity-evidence/v0/profiles"

PROFILE_NAMES = (
    "host-identifier",
    "host-declaration",
    "process-identifier",
    "process-declaration",
)

STABILITY_ORDER = {
    "unknown": 0,
    "process": 1,
    "boot": 2,
    "installation": 3,
    "enrollment": 4,
    "device": 5,
}
ESTABLISHED_STABILITIES = {"boot", "installation", "enrollment", "device"}
CLONE_PERMISSIVENESS = {
    "device-bound": 0,
    "regenerated": 1,
    "copyable": 2,
    "unknown": 3,
}

U32_MAX = 4294967295
U64_MAX = 18446744073709551615
I64_MAX = 9223372036854775807

PIDNS_RE = re.compile(
    r"^pidns:(0|[1-9][0-9]{0,9}):(0|[1-9][0-9]{0,9}):(0|[1-9][0-9]{0,19})$"
)
TIMENS_RE = re.compile(
    r"^timens:(0|[1-9][0-9]{0,9}):(0|[1-9][0-9]{0,9}):(0|[1-9][0-9]{0,19})$"
)
U64_RE = re.compile(r"^(?:0|[1-9][0-9]{0,19})$")
MACOS_START_RE = re.compile(r"^(0|[1-9][0-9]{0,18})\.[0-9]{6}$")
START_LINUX_SCOPED = (
    "urn:3leaps:identity-evidence:start-identity:linux-procfs-stat-timens-scoped:v0"
)
START_MACOS = "urn:3leaps:identity-evidence:start-identity:macos-kinfo-starttime:v0"
SHA256_TOKEN_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
BUILTIN_IE_PREFIX = "urn:3leaps:identity-evidence:"
HOST_COMPOSITE_ID = "urn:3leaps:identity-evidence:host-composite:v0"
HOST_SOURCE_PREFIX = "urn:3leaps:identity-evidence:host-source:"
HOST_COMPOSITE_LIFECYCLE_BY_PLATFORM = {
    "linux": ("installation", "copyable"),
    "macos": ("device", "unknown"),
}
HOST_SOURCE_LIFECYCLE_BY_PLATFORM = {
    "linux": {
        "urn:3leaps:identity-evidence:host-source:machine-id:v0": (
            "installation",
            "copyable",
        ),
        "urn:3leaps:identity-evidence:host-source:dmi-product-uuid:v0": (
            "device",
            "unknown",
        ),
    },
    "macos": {
        "urn:3leaps:identity-evidence:host-source:io-platform-uuid:v0": (
            "device",
            "unknown",
        ),
    },
}


def validate_process_host_scope(
    platform: str,
    hs: dict,
    *,
    skip_normative_check: bool = False,
) -> tuple[bool, str | None]:
    """Validate process-identifier host_scope against established platform rules."""
    if not isinstance(hs, dict):
        return False, "unestablished-host-scope"
    stability = hs.get("stability")
    if stability not in ESTABLISHED_STABILITIES:
        return False, "unestablished-host-scope"
    if skip_normative_check:
        return True, None
    deriv = hs.get("derivation")
    if not isinstance(deriv, dict):
        return False, "unestablished-host-scope"
    deriv_id = deriv.get("id")
    value = hs.get("value")
    if (
        not isinstance(deriv_id, str)
        or not deriv_id
        or not isinstance(value, str)
        or not value
    ):
        return False, "unestablished-host-scope"
    lifecycle = (stability, hs.get("clone_behavior"))
    if deriv_id == HOST_COMPOSITE_ID:
        expected = HOST_COMPOSITE_LIFECYCLE_BY_PLATFORM.get(platform)
        if (
            expected is None
            or lifecycle != expected
            or not SHA256_TOKEN_RE.fullmatch(value)
        ):
            return False, "unestablished-host-scope"
        return True, None
    if deriv_id.startswith(HOST_SOURCE_PREFIX):
        allowed = HOST_SOURCE_LIFECYCLE_BY_PLATFORM.get(platform, {})
        expected = allowed.get(deriv_id)
        if (
            expected is None
            or lifecycle != expected
            or not SHA256_TOKEN_RE.fullmatch(value)
        ):
            return False, "unestablished-host-scope"
        return True, None
    if deriv_id.startswith(BUILTIN_IE_PREFIX):
        return False, "unestablished-host-scope"
    return True, None


def _valid_ns_tuple(pattern: re.Pattern[str], value: str) -> bool:
    m = pattern.fullmatch(value)
    if not m:
        return False
    maj, minor, ino = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return maj <= U32_MAX and minor <= U32_MAX and ino <= U64_MAX


def _load_jcs_dumps():
    spec = importlib.util.spec_from_file_location(
        "rfc8785_canonicalize", ROOT / "scripts/rfc8785-canonicalize.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to load scripts/rfc8785-canonicalize.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.jcs_dumps


jcs_dumps = _load_jcs_dumps()


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def file_sha256(path: pathlib.Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def u32_be(n: int) -> bytes:
    return struct.pack(">I", n)


def frame(s: str) -> bytes:
    b = s.encode("utf-8")
    return u32_be(len(b)) + b


def jcs_bytes(obj: object) -> bytes:
    return jcs_dumps(obj).encode("utf-8")


def sha256_prefixed(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def validate_namespace(ns: str) -> tuple[bool, str | None]:
    if not isinstance(ns, str) or len(ns) == 0 or len(ns) > 512 or "\x00" in ns:
        return False, "invalid-namespace"
    return True, None


def validate_declared_properties(props: dict) -> tuple[bool, str | None]:
    """Reject-not-trim check for declared_properties keys and string values."""
    if not isinstance(props, dict):
        return False, "invalid-declared-property"
    for key, val in props.items():
        if not isinstance(key, str) or not key or "\x00" in key or key != key.strip():
            return False, "invalid-declared-property"
        if isinstance(val, str):
            if not val or "\x00" in val or val != val.strip():
                return False, "invalid-declared-property"
        elif isinstance(val, dict):
            ok, reason = validate_declared_properties(val)
            if not ok:
                return False, reason
        else:
            return False, "invalid-declared-property"
    return True, None


def validate_source(
    profile: dict,
    source: str,
    raw: str,
    file_kind: str,
    *,
    skip_denylist: bool = False,
) -> tuple[bool, str]:
    if file_kind != "regular":
        return False, "symlink-or-non-regular"
    spec = profile["sources"][source]
    raw_bytes = raw.encode("utf-8")
    if len(raw_bytes) > spec["max_bytes"]:
        return False, "oversize"
    # Strip at most ONE trailing LF (\n), never multiple LFs.
    trimmed = raw[:-1] if raw.endswith("\n") else raw
    if trimmed.strip() == "":
        return False, "empty"
    if "\x00" in trimmed:
        return False, "malformed"
    if not skip_denylist:
        low = trimmed.strip().lower()
        if low == "uninitialized":
            return False, "uninitialized"
        if low in profile["deny_list"]["placeholders"]:
            return False, "known-placeholder"
    candidate = trimmed.lower() if source == "io-platform-uuid" else trimmed
    if not re.fullmatch(spec["canonical_value_pattern"], candidate):
        return False, "malformed"
    if not skip_denylist:
        hex_only = candidate.replace("-", "")
        if set(hex_only) == {"0"}:
            return False, "all-zero"
        if set(hex_only) == {"f"}:
            return False, "all-ones"
    return True, candidate


def derive_host_source(
    ns: str,
    deriv_id: str,
    source: str,
    canonical: str,
    *,
    unframed_mutation: bool = False,
) -> str:
    if unframed_mutation:
        pre = (
            b"3leaps.identity-evidence.host-identifier.source.v0\x00"
            + ns.encode("utf-8")
            + deriv_id.encode("utf-8")
            + source.encode("utf-8")
            + canonical.encode("utf-8")
        )
    else:
        pre = (
            b"3leaps.identity-evidence.host-identifier.source.v0\x00"
            + frame(ns)
            + frame(deriv_id)
            + frame(source)
            + frame(canonical)
        )
    return sha256_prefixed(pre)


def derive_host_composite(
    profile: dict,
    ns: str,
    deriv_id: str,
    platform: str,
    observed_sources: dict[str, str],
) -> tuple[bool, dict]:
    base_list = profile["composite"]["base_tier_by_platform"].get(platform)
    if not base_list:
        return False, {"reason": "unsupported-platform"}
    for req_src in base_list:
        if req_src not in observed_sources:
            return False, {"reason": "base-tier-source-unavailable"}
    pairs = sorted((src, observed_sources[src]) for src in base_list)
    pre = (
        b"3leaps.identity-evidence.host-identifier.composite.v0\x00"
        + frame(ns)
        + frame(deriv_id)
        + frame(platform)
        + u32_be(len(pairs))
    )
    for src, val in pairs:
        pre += frame(src) + frame(val)
    weakest_stability = min(
        (profile["sources"][s]["stability"] for s in base_list),
        key=lambda st: STABILITY_ORDER[st],
    )
    weakest_clone = max(
        (profile["sources"][s]["clone_behavior"] for s in base_list),
        key=lambda cb: CLONE_PERMISSIVENESS[cb],
    )
    return True, {
        "value": sha256_prefixed(pre),
        "stability": weakest_stability,
        "clone_behavior": weakest_clone,
    }


def to_uuid_v8(sha256_token: str) -> str:
    require(sha256_token.startswith("sha256:"), "expected sha256: prefix")
    raw = bytearray(bytes.fromhex(sha256_token.split(":", 1)[1])[:16])
    raw[6] = (raw[6] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    h = raw.hex()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def derive_host_declaration(
    ns: str,
    deriv_id: str,
    props: dict,
    *,
    codepoint_sort_mutation: bool = False,
) -> tuple[bool, str]:
    ok, reason = validate_declared_properties(props)
    if not ok:
        return False, reason or "invalid-declared-property"
    if codepoint_sort_mutation:
        raw_jcs = json.dumps(
            props, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    else:
        raw_jcs = jcs_bytes(props)
    pre = (
        b"3leaps.identity-evidence.host-declaration.v0\x00"
        + frame(ns)
        + frame(deriv_id)
        + u32_be(len(raw_jcs))
        + raw_jcs
    )
    return True, sha256_prefixed(pre)


def derive_process_identifier(
    vec: dict,
    *,
    skip_timens_projection: bool = False,
    skip_host_scope_normative: bool = False,
) -> tuple[bool, str]:
    platform = vec["platform_family"]
    if platform == "windows":
        return False, "windows-collector-not-qualified"
    hs = vec["host_scope"]
    ok_hs, hs_reason = validate_process_host_scope(
        platform, hs, skip_normative_check=skip_host_scope_normative
    )
    if not ok_hs:
        return False, hs_reason or "unestablished-host-scope"
    if platform == "linux":
        st = vec["observer_time_namespace_status"]
        if st == "observed":
            projected = (
                vec["raw_start_ticks"]
                if skip_timens_projection
                else f"{vec['observer_time_namespace_value']};ticks={vec['raw_start_ticks']}"
            )
        elif st == "not-present":
            projected = (
                vec["raw_start_ticks"]
                if skip_timens_projection
                else f"host-boottime;ticks={vec['raw_start_ticks']}"
            )
        else:
            return False, "unprojected-time-namespace"
    else:
        projected = vec["raw_start_ticks"]

    pre = (
        b"3leaps.identity-evidence.process-identifier.v0\x00"
        + frame(vec["namespace"])
        + frame(vec["derivation_id"])
        + frame(hs["namespace"])
        + frame(hs["value"])
        + frame(hs["derivation"]["id"])
        + frame(hs["stability"])
        + frame(hs["clone_behavior"])
        + frame(vec["boot_id"])
        + frame(vec["pid_numbering_namespace"])
        + frame(vec["pid"])
        + frame(vec["start_identity_profile_id"])
        + frame(projected)
    )
    return True, sha256_prefixed(pre)


def admit_process_identifier_payload(
    payload: dict, pi_profile: dict
) -> tuple[bool, str | None]:
    """Semantic admission checks required before accepting identifier_ref."""
    if "identifier_ref" not in payload:
        return True, None
    obs = payload["observer"]
    proc = payload["process"]
    platform = obs["platform_family"]
    if platform == "windows":
        return False, "windows-collector-not-qualified"
    hs = payload["host_scope"]
    ok_hs, hs_reason = validate_process_host_scope(platform, hs)
    if not ok_hs:
        return False, hs_reason
    if proc["boot_id"]["status"] != "observed":
        return False, "missing-boot-id"
    if proc["start_identity"]["status"] != "observed":
        return False, "missing-start-identity"

    reused = pi_profile["reused_start_identity_profiles"]
    if platform == "linux":
        pidns = proc["pid_numbering_namespace"]
        if pidns["status"] != "observed" or not _valid_ns_tuple(
            PIDNS_RE, pidns.get("value", "")
        ):
            return False, "missing-pid-namespace"
        expected_linux = reused["linux"]
        si_prof = proc["start_identity"]["profile"]
        if (
            si_prof["id"] != expected_linux["id"]
            or si_prof["revision"] != expected_linux["revision"]
        ):
            return False, "incompatible-start-identity-profile"
        tns = obs["time_namespace"]
        if tns["status"] == "observed":
            if not _valid_ns_tuple(TIMENS_RE, tns.get("value", "")):
                return False, "unprojected-time-namespace"
            expected_prefix = f"{tns['value']};ticks="
        elif tns["status"] == "not-present":
            expected_prefix = "host-boottime;ticks="
        else:
            return False, "unprojected-time-namespace"
        val = proc["start_identity"].get("value", "")
        if not val.startswith(expected_prefix):
            return False, "clock-domain-mismatch"
        ticks = val[len(expected_prefix) :]
        if not U64_RE.fullmatch(ticks) or int(ticks) > U64_MAX:
            return False, "clock-domain-mismatch"
    elif platform == "macos":
        if (
            proc["pid_numbering_namespace"]["status"] != "unsupported"
            or obs["time_namespace"]["status"] != "unsupported"
        ):
            return False, "invalid-macos-namespace-state"
        expected_macos = reused["macos"]
        si_prof = proc["start_identity"]["profile"]
        if (
            si_prof["id"] != expected_macos["id"]
            or si_prof["revision"] != expected_macos["revision"]
        ):
            return False, "incompatible-start-identity-profile"
        m = MACOS_START_RE.fullmatch(proc["start_identity"].get("value", ""))
        if not m or int(m.group(1)) > I64_MAX:
            return False, "invalid-start-identity"
    else:
        return False, "unsupported-platform"
    return True, None


def derive_process_declaration(
    ns: str,
    deriv_id: str,
    props: dict,
    *,
    codepoint_sort_mutation: bool = False,
) -> tuple[bool, str]:
    ok, reason = validate_declared_properties(props)
    if not ok:
        return False, reason or "invalid-declared-property"
    if codepoint_sort_mutation:
        raw_jcs = json.dumps(
            props, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    else:
        raw_jcs = jcs_bytes(props)
    pre = (
        b"3leaps.identity-evidence.process-declaration.v0\x00"
        + frame(ns)
        + frame(deriv_id)
        + u32_be(len(raw_jcs))
        + raw_jcs
    )
    return True, sha256_prefixed(pre)


def compare_host_identifiers(
    baseline: dict,
    candidate: dict,
    policy: dict,
    *,
    skip_policy_check: bool = False,
    skip_revision_check: bool = False,
) -> tuple[str, str]:
    if not skip_policy_check:
        if (
            "allowed_clone_behaviors" not in policy
            or "require_established_stability" not in policy
        ):
            return "insufficient", "missing-policy"
    if (
        baseline.get("method") == "declaration"
        or candidate.get("method") == "declaration"
    ):
        return "insufficient", "declaration-not-comparable"
    if baseline["namespace"] != candidate["namespace"]:
        return "insufficient", "namespace-mismatch"
    if (
        baseline["derivation_id"] != candidate["derivation_id"]
        or baseline["sources"] != candidate["sources"]
    ):
        return "insufficient", "composite-basis-differs"
    if not skip_revision_check and (
        baseline["derivation_revision"] != candidate["derivation_revision"]
    ):
        return "insufficient", "derivation-revision-mismatch"
    if baseline["status"] != "observed" or candidate["status"] != "observed":
        return "insufficient", "source-unavailable"
    if policy.get("require_established_stability", False):
        if (
            baseline["stability"] not in ESTABLISHED_STABILITIES
            or candidate["stability"] not in ESTABLISHED_STABILITIES
        ):
            return "insufficient", "unestablished-stability"
    allowed = set(policy.get("allowed_clone_behaviors", []))
    if (
        baseline["clone_behavior"] not in allowed
        or candidate["clone_behavior"] not in allowed
    ):
        return "insufficient", "disallowed-clone-behavior"
    if baseline["value"] != candidate["value"]:
        return "mismatch", "host-identifier-mismatch"
    if (
        baseline.get("boot_id")
        and candidate.get("boot_id")
        and baseline["boot_id"] != candidate["boot_id"]
    ):
        return "match", "host-match-rebooted"
    return "match", "host-match"


def check_report_binding(
    method: str,
    profile_id: str,
    has_evaluator: bool,
    assessments_count: int,
    *,
    skip_method_check: bool = False,
    skip_observation_only: bool = False,
) -> tuple[bool, str | None]:
    if not skip_observation_only and (has_evaluator or assessments_count > 0):
        return False, "not-observation-only"
    expected_method = (
        "declaration" if profile_id.endswith("-declaration:v0") else "os-observation"
    )
    if not skip_method_check and method != expected_method:
        return False, "method-profile-mismatch"
    return True, None


def goneat_validate(schema_path: pathlib.Path, data_path: pathlib.Path) -> bool:
    proc = subprocess.Popen(
        [
            "goneat",
            "validate",
            "data",
            "--schema-file",
            str(schema_path),
            "--data",
            str(data_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    proc.communicate()
    return proc.returncode == 0


def main() -> int:
    # 1. Verify profile.json sha256 pins and mandatory non-secret/non-auth/non-recency notice.
    profiles: dict[str, dict] = {}
    for name in PROFILE_NAMES:
        pdir = PROFILES_DIR / name
        prof = json.loads((pdir / "profile.json").read_text(encoding="utf-8"))
        profiles[name] = prof
        readme_text = (pdir / "README.md").read_text(encoding="utf-8")
        require(
            prof["specification"]["revision"] == file_sha256(pdir / "README.md"),
            f"{name}: specification.revision digest mismatch",
        )
        require(
            prof["evidence_schema"]["revision"]
            == file_sha256(pdir / "evidence.schema.json"),
            f"{name}: evidence_schema.revision digest mismatch",
        )
        require(
            "not a secret, not authentication, and not proof" in readme_text,
            f"{name}: README missing mandatory non-secret/non-auth/non-recency disclaimer",
        )
        require(
            "collected_at" in readme_text,
            f"{name}: README missing collected_at claimed-timestamp note",
        )

    # 2. Schema validation via goneat: positive examples + cross-method disjointness + negative rejects.
    for name in PROFILE_NAMES:
        pdir = PROFILES_DIR / name
        require(
            goneat_validate(
                pdir / "evidence.schema.json", pdir / "evidence.example.json"
            ),
            f"{name}: evidence.example.json failed schema validation",
        )
    disjoint_pairs = (
        ("host-identifier", "host-declaration"),
        ("host-declaration", "host-identifier"),
        ("process-identifier", "process-declaration"),
        ("process-declaration", "process-identifier"),
    )
    for schema_name, example_name in disjoint_pairs:
        ok = goneat_validate(
            PROFILES_DIR / schema_name / "evidence.schema.json",
            PROFILES_DIR / example_name / "evidence.example.json",
        )
        require(
            not ok,
            f"method-confusion: {example_name} example unexpectedly validated under {schema_name} schema",
        )

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        hi_ex = json.loads(
            (PROFILES_DIR / "host-identifier/evidence.example.json").read_text(
                encoding="utf-8"
            )
        )
        bad_raw = copy.deepcopy(hi_ex)
        bad_raw["sources"][0]["raw_value"] = "0123456789abcdef0123456789abcdef"
        p = tmp / "bad_raw.json"
        p.write_text(json.dumps(bad_raw), encoding="utf-8")
        require(
            not goneat_validate(
                PROFILES_DIR / "host-identifier/evidence.schema.json", p
            ),
            "host-identifier schema must reject raw_value field",
        )

        no_src = copy.deepcopy(hi_ex)
        no_src["sources"] = [
            {
                "source": "machine-id",
                "tier": "base",
                "status": "not-present",
                "reason": "file-missing",
            }
        ]
        no_src["composite"] = {
            "status": "not-present",
            "sources": ["machine-id"],
            "reason": "base-tier-source-unavailable",
        }
        p_nosrc = tmp / "no_src.json"
        p_nosrc.write_text(json.dumps(no_src), encoding="utf-8")
        require(
            goneat_validate(
                PROFILES_DIR / "host-identifier/evidence.schema.json", p_nosrc
            ),
            "host-identifier schema must allow valid no-usable-source payload",
        )

        masked_boot = copy.deepcopy(hi_ex)
        masked_boot["host_subject_kind"] = "container"
        masked_boot["continuity"]["boot_id"] = {
            "status": "inaccessible",
            "reason": "proc-sys-masked",
        }
        p_boot = tmp / "masked_boot.json"
        p_boot.write_text(json.dumps(masked_boot), encoding="utf-8")
        require(
            goneat_validate(
                PROFILES_DIR / "host-identifier/evidence.schema.json", p_boot
            ),
            "host-identifier schema must allow container with inaccessible boot_id",
        )

        hd_ex = json.loads(
            (PROFILES_DIR / "host-declaration/evidence.example.json").read_text(
                encoding="utf-8"
            )
        )
        bad_role = copy.deepcopy(hd_ex)
        bad_role["collector"]["role"] = "host-local"
        p_role = tmp / "bad_role.json"
        p_role.write_text(json.dumps(bad_role), encoding="utf-8")
        require(
            not goneat_validate(
                PROFILES_DIR / "host-declaration/evidence.schema.json", p_role
            ),
            "host-declaration schema must reject collector.role != operator-side",
        )

        pi_ex = json.loads(
            (PROFILES_DIR / "process-identifier/evidence.example.json").read_text(
                encoding="utf-8"
            )
        )
        bad_pid = copy.deepcopy(pi_ex)
        bad_pid["process"]["pid"] = "0"
        p_pid = tmp / "bad_pid.json"
        p_pid.write_text(json.dumps(bad_pid), encoding="utf-8")
        require(
            not goneat_validate(
                PROFILES_DIR / "process-identifier/evidence.schema.json", p_pid
            ),
            "process-identifier schema must reject pid 0",
        )

        # 2b. Semantic admission controls for process-identifier identifier_ref.
        pi_prof = profiles["process-identifier"]
        require(
            admit_process_identifier_payload(pi_ex, pi_prof) == (True, None),
            "valid process-identifier example must pass semantic admission",
        )
        # Probe-only payload without identifier_ref is permitted even on Windows.
        probe_only = copy.deepcopy(pi_ex)
        del probe_only["identifier_ref"]
        probe_only["observer"]["platform_family"] = "windows"
        require(
            admit_process_identifier_payload(probe_only, pi_prof) == (True, None),
            "probe-only payload without identifier_ref must be allowed",
        )
        # Mutated payloads carrying identifier_ref MUST be refused.
        raw_ticks = copy.deepcopy(pi_ex)
        raw_ticks["process"]["start_identity"]["value"] = "987654321"
        require(
            admit_process_identifier_payload(raw_ticks, pi_prof)
            == (False, "clock-domain-mismatch"),
            "raw Linux ticks with identifier_ref must be refused",
        )
        overflow_ticks = copy.deepcopy(pi_ex)
        overflow_ticks["process"]["start_identity"]["value"] = (
            "timens:0:4:4026531834;ticks=18446744073709551616"
        )
        require(
            admit_process_identifier_payload(overflow_ticks, pi_prof)
            == (False, "clock-domain-mismatch"),
            "u64 max + 1 Linux ticks must be refused",
        )
        wrong_timens = copy.deepcopy(pi_ex)
        wrong_timens["process"]["start_identity"]["value"] = (
            "timens:0:4:4026539999;ticks=987654321"
        )
        require(
            admit_process_identifier_payload(wrong_timens, pi_prof)
            == (False, "clock-domain-mismatch"),
            "mismatched observer time_namespace clock domain must be refused",
        )
        overflow_pidns = copy.deepcopy(pi_ex)
        overflow_pidns["process"]["pid_numbering_namespace"]["value"] = (
            "pidns:4294967296:4:4026531836"
        )
        require(
            admit_process_identifier_payload(overflow_pidns, pi_prof)
            == (False, "missing-pid-namespace"),
            "u32 max + 1 pidns major must be refused",
        )
        wrong_si_rev = copy.deepcopy(pi_ex)
        wrong_si_rev["process"]["start_identity"]["profile"]["revision"] = (
            "sha256:" + "0" * 64
        )
        require(
            admit_process_identifier_payload(wrong_si_rev, pi_prof)
            == (False, "incompatible-start-identity-profile"),
            "wrong start_identity.profile.revision must be refused",
        )
        macos_valid = copy.deepcopy(pi_ex)
        macos_valid["observer"]["platform_family"] = "macos"
        macos_valid["host_scope"] = {
            "namespace": "example.test/hosts",
            "value": "sha256:6a9f51a05292b32eb1c50209793e72fd68e035d013d95e406dc45acd6f774178",
            "derivation": {
                "id": "urn:3leaps:identity-evidence:host-composite:v0",
                "revision": "sha256:7639445217f76c2ffa1d0f4a48844279f891240750e2dc61b9b5740304c81076",
            },
            "stability": "device",
            "clone_behavior": "unknown",
        }
        macos_valid["observer"]["time_namespace"] = {
            "status": "unsupported",
            "reason": "macos-no-timens",
        }
        macos_valid["process"]["pid_numbering_namespace"] = {
            "status": "unsupported",
            "reason": "macos-no-pidns",
        }
        macos_valid["process"]["start_identity"]["profile"] = {
            "id": START_MACOS,
            "revision": pi_prof["reused_start_identity_profiles"]["macos"]["revision"],
        }
        macos_valid["process"]["start_identity"]["value"] = "1732881600.123456"
        require(
            admit_process_identifier_payload(macos_valid, pi_prof) == (True, None),
            "valid macOS process-identifier payload must pass semantic admission",
        )
        macos_io_src = copy.deepcopy(macos_valid)
        macos_io_src["host_scope"]["derivation"]["id"] = (
            "urn:3leaps:identity-evidence:host-source:io-platform-uuid:v0"
        )
        require(
            admit_process_identifier_payload(macos_io_src, pi_prof) == (True, None),
            "valid macOS io-platform-uuid host_scope must pass semantic admission",
        )
        macos_linux_hs = copy.deepcopy(macos_valid)
        macos_linux_hs["host_scope"] = copy.deepcopy(pi_ex["host_scope"])
        require(
            admit_process_identifier_payload(macos_linux_hs, pi_prof)
            == (False, "unestablished-host-scope"),
            "macOS payload with Linux installation/copyable host_scope must be refused",
        )
        macos_overflow = copy.deepcopy(macos_valid)
        macos_overflow["process"]["start_identity"]["value"] = (
            "9223372036854775808.000000"
        )
        require(
            admit_process_identifier_payload(macos_overflow, pi_prof)
            == (False, "invalid-start-identity"),
            "i64 max + 1 macOS start seconds must be refused",
        )
        linux_dmi_src = copy.deepcopy(pi_ex)
        linux_dmi_src["host_scope"]["derivation"]["id"] = (
            "urn:3leaps:identity-evidence:host-source:dmi-product-uuid:v0"
        )
        linux_dmi_src["host_scope"]["stability"] = "device"
        linux_dmi_src["host_scope"]["clone_behavior"] = "unknown"
        require(
            admit_process_identifier_payload(linux_dmi_src, pi_prof) == (True, None),
            "valid Linux dmi-product-uuid host_scope must pass semantic admission",
        )
        linux_machine_src = copy.deepcopy(pi_ex)
        linux_machine_src["host_scope"]["derivation"]["id"] = (
            "urn:3leaps:identity-evidence:host-source:machine-id:v0"
        )
        require(
            admit_process_identifier_payload(linux_machine_src, pi_prof)
            == (True, None),
            "valid Linux machine-id host_scope must pass semantic admission",
        )
        for bad_name, mut_fn in (
            (
                "linux-composite-wrong-lifecycle",
                lambda p: p["host_scope"].update(
                    {"stability": "device", "clone_behavior": "unknown"}
                ),
            ),
            (
                "linux-composite-non-sha256-value",
                lambda p: p["host_scope"].update({"value": "not-a-sha256-token"}),
            ),
            (
                "linux-cross-platform-io-platform-uuid",
                lambda p: p["host_scope"].update(
                    {
                        "derivation": {
                            "id": "urn:3leaps:identity-evidence:host-source:io-platform-uuid:v0",
                            "revision": p["host_scope"]["derivation"]["revision"],
                        },
                        "stability": "device",
                        "clone_behavior": "unknown",
                    }
                ),
            ),
            (
                "linux-weak-container-id",
                lambda p: p["host_scope"]["derivation"].update(
                    {"id": "urn:3leaps:identity-evidence:host-source:container-id:v0"}
                ),
            ),
            (
                "linux-reserved-smbios-uuid",
                lambda p: p["host_scope"].update(
                    {
                        "derivation": {
                            "id": "urn:3leaps:identity-evidence:host-source:smbios-uuid:v0",
                            "revision": p["host_scope"]["derivation"]["revision"],
                        },
                        "stability": "device",
                        "clone_behavior": "unknown",
                    }
                ),
            ),
            (
                "linux-reserved-machine-guid",
                lambda p: p["host_scope"]["derivation"].update(
                    {"id": "urn:3leaps:identity-evidence:host-source:machine-guid:v0"}
                ),
            ),
            (
                "linux-non-host-process-incarnation",
                lambda p: p["host_scope"]["derivation"].update(
                    {"id": "urn:3leaps:identity-evidence:process-incarnation:v0"}
                ),
            ),
            (
                "linux-non-host-host-declaration",
                lambda p: p["host_scope"]["derivation"].update(
                    {"id": "urn:3leaps:identity-evidence:host-declaration:v0"}
                ),
            ),
            (
                "linux-non-host-process-declaration",
                lambda p: p["host_scope"]["derivation"].update(
                    {"id": "urn:3leaps:identity-evidence:process-declaration:v0"}
                ),
            ),
        ):
            bad_hs = copy.deepcopy(pi_ex)
            mut_fn(bad_hs)
            require(
                admit_process_identifier_payload(bad_hs, pi_prof)
                == (False, "unestablished-host-scope"),
                f"{bad_name} must be refused as unestablished-host-scope",
            )
        inacc_pidns = copy.deepcopy(pi_ex)
        inacc_pidns["process"]["pid_numbering_namespace"] = {
            "status": "inaccessible",
            "reason": "permission-denied",
        }
        require(
            admit_process_identifier_payload(inacc_pidns, pi_prof)
            == (False, "missing-pid-namespace"),
            "inaccessible pid_numbering_namespace with identifier_ref must be refused",
        )
        missing_boot = copy.deepcopy(pi_ex)
        missing_boot["process"]["boot_id"] = {
            "status": "inaccessible",
            "reason": "proc-sys-masked",
        }
        require(
            admit_process_identifier_payload(missing_boot, pi_prof)
            == (False, "missing-boot-id"),
            "inaccessible boot_id with identifier_ref must be refused",
        )
        win_with_ref = copy.deepcopy(pi_ex)
        win_with_ref["observer"]["platform_family"] = "windows"
        require(
            admit_process_identifier_payload(win_with_ref, pi_prof)
            == (False, "windows-collector-not-qualified"),
            "Windows payload with identifier_ref must be refused",
        )
        decl_host = copy.deepcopy(pi_ex)
        decl_host["host_scope"]["stability"] = "unknown"
        require(
            admit_process_identifier_payload(decl_host, pi_prof)
            == (False, "unestablished-host-scope"),
            "unestablished host_scope stability with identifier_ref must be refused",
        )

    # 3. Verify host-identifier vectors.
    hi_prof = profiles["host-identifier"]
    hi_vecs = json.loads(
        (PROFILES_DIR / "host-identifier/vectors.json").read_text(encoding="utf-8")
    )
    by_id: dict[str, str] = {}
    vec_map: dict[str, dict] = {}
    for v in hi_vecs["derivation_vectors"]:
        ok_ns, _ = validate_namespace(v["namespace"])
        require(ok_ns, f"vector {v['id']}: invalid namespace")
        got = derive_host_source(
            v["namespace"], v["derivation_id"], v["source"], v["canonical_value"]
        )
        require(got == v["expected_value"], f"vector {v['id']}: digest mismatch")
        require(
            v["canonical_value"] not in got,
            f"vector {v['id']}: raw value leaked into derived token",
        )
        by_id[v["id"]] = got
        vec_map[v["id"]] = v
    require(
        by_id["linux-machine-id-basic"] != by_id["namespace-unlinkability"],
        "namespace unlinkability failed",
    )
    require(
        by_id["linux-dmi-product-uuid-basic"]
        != by_id["macos-io-platform-uuid-source-separation"],
        "source separation failed",
    )
    require(
        by_id["framing-adjacent-ab-c"] != by_id["framing-adjacent-a-bc"],
        "adjacent-field length-prefix framing separation failed",
    )
    # EPR-0002 mutation: omitting u32_be framing MUST make the adjacent pair collide!
    v_ab_c = vec_map["framing-adjacent-ab-c"]
    v_a_bc = vec_map["framing-adjacent-a-bc"]
    require(
        derive_host_source(
            v_ab_c["namespace"],
            v_ab_c["derivation_id"],
            v_ab_c["source"],
            v_ab_c["canonical_value"],
            unframed_mutation=True,
        )
        == derive_host_source(
            v_a_bc["namespace"],
            v_a_bc["derivation_id"],
            v_a_bc["source"],
            v_a_bc["canonical_value"],
            unframed_mutation=True,
        ),
        "mutation check failed: unframed concatenation did not collide on adjacent pair",
    )

    for v in hi_vecs["composite_vectors"]:
        emitted, res = derive_host_composite(
            hi_prof,
            v["namespace"],
            v["derivation_id"],
            v["platform_family"],
            v["observed_sources"],
        )
        require(
            emitted == v["expected_emitted"],
            f"composite {v['id']}: emitted mismatch",
        )
        if emitted:
            require(
                res["value"] == v["expected_value"],
                f"composite {v['id']}: value mismatch",
            )
            require(
                res["stability"] == v["expected_stability"],
                f"composite {v['id']}: stability mismatch",
            )
            require(
                res["clone_behavior"] == v["expected_clone_behavior"],
                f"composite {v['id']}: clone_behavior mismatch",
            )
        else:
            require(
                res["reason"] == v["expected_reason"],
                f"composite {v['id']}: reason mismatch",
            )

    for v in hi_vecs["uuid_v8_vectors"]:
        got = to_uuid_v8(v["sha256_value"])
        require(got == v["expected_uuid_v8"], f"uuid_v8 {v['id']}: mismatch")
        require(got[14] == "8", f"uuid_v8 {v['id']}: version nibble must be 8")
        require(
            got[19] in "89ab", f"uuid_v8 {v['id']}: variant nibble must be RFC 9562"
        )

    for v in hi_vecs["source_validation_vectors"]:
        ok, out = validate_source(hi_prof, v["source"], v["raw"], v["file_kind"])
        require(ok == v["expected_ok"], f"source_validation {v['id']}: ok mismatch")
        if ok:
            require(
                out == v["expected_canonical"],
                f"source_validation {v['id']}: canonical mismatch",
            )
        else:
            require(
                out == v["expected_reason"],
                f"source_validation {v['id']}: reason mismatch ({out})",
            )

    for v in hi_vecs["namespace_validation_vectors"]:
        ok, reason = validate_namespace(v["namespace"])
        require(
            ok == v["expected_ok"] and reason == v["expected_reason"],
            f"ns {v['id']}: mismatch",
        )

    # 4. Verify host-identifier comparison cases (including derivation.revision binding).
    cmp_cases = json.loads(
        (PROFILES_DIR / "host-identifier/comparison-cases.json").read_text(
            encoding="utf-8"
        )
    )
    cmp_by_id: dict[str, dict] = {}
    for c in cmp_cases["cases"]:
        cmp_by_id[c["id"]] = c
        outcome, code = compare_host_identifiers(
            c["baseline"], c["candidate"], c["policy"]
        )
        require(
            outcome == c["expected_outcome"] and code == c["expected_code"],
            f"comparison {c['id']}: expected {c['expected_outcome']}:{c['expected_code']}, got {outcome}:{code}",
        )

    # 5. Verify host-declaration vectors (RFC 8785 UTF-16 key order + reject-not-trim).
    hd_vecs = json.loads(
        (PROFILES_DIR / "host-declaration/vectors.json").read_text(encoding="utf-8")
    )
    for v in hd_vecs["derivation_vectors"]:
        ok, out = derive_host_declaration(
            v["namespace"], v["derivation_id"], v["declared_properties"]
        )
        require(ok == v["expected_ok"], f"host-declaration {v['id']}: ok mismatch")
        if ok:
            require(out == v["expected_value"], f"host-declaration {v['id']}: mismatch")
            if "expected_jcs" in v:
                require(
                    jcs_dumps(v["declared_properties"]) == v["expected_jcs"],
                    f"host-declaration {v['id']}: JCS UTF-16 ordering mismatch",
                )
                # EPR-0002 mutation: Python code-point ordering MUST diverge on U+E000 vs U+10000!
                _, mut_cp = derive_host_declaration(
                    v["namespace"],
                    v["derivation_id"],
                    v["declared_properties"],
                    codepoint_sort_mutation=True,
                )
                require(
                    mut_cp != out,
                    f"mutation check failed: code-point ordering did not diverge on {v['id']}",
                )
            rev_props = dict(reversed(list(v["declared_properties"].items())))
            _, rev_out = derive_host_declaration(
                v["namespace"], v["derivation_id"], rev_props
            )
            require(
                rev_out == out,
                f"host-declaration {v['id']}: JCS key-order invariance failed",
            )
        else:
            require(
                out == v["expected_reason"],
                f"host-declaration {v['id']}: reason mismatch ({out})",
            )

    # 6. Verify process-identifier vectors (time-namespace divergence + host-revision invariance).
    pi_vecs = json.loads(
        (PROFILES_DIR / "process-identifier/vectors.json").read_text(encoding="utf-8")
    )
    pi_tokens: dict[str, str] = {}
    pi_by_id: dict[str, dict] = {}
    for v in pi_vecs["derivation_vectors"]:
        pi_by_id[v["id"]] = v
        ok, out = derive_process_identifier(v)
        require(ok == v["expected_ok"], f"process-identifier {v['id']}: ok mismatch")
        if ok:
            require(
                out == v["expected_value"],
                f"process-identifier {v['id']}: value mismatch",
            )
            pi_tokens[v["id"]] = out
        else:
            require(
                out == v["expected_reason"],
                f"process-identifier {v['id']}: reason mismatch",
            )
    require(
        pi_tokens["linux-timens-a"] == pi_tokens["linux-host-revision-only-invariance"],
        "host-revision-only invariance failed: editorial host README revision changed process token",
    )
    require(
        len(
            {
                pi_tokens["linux-timens-a"],
                pi_tokens["linux-timens-b-divergence"],
                pi_tokens["linux-timens-not-present-host-boottime"],
            }
        )
        == 3,
        "time-namespace divergence failed: identical pid+ticks across timens collided",
    )

    # 7. Verify process-declaration vectors (RFC 8785 UTF-16 key order + reject-not-trim).
    pd_vecs = json.loads(
        (PROFILES_DIR / "process-declaration/vectors.json").read_text(encoding="utf-8")
    )
    pd_tokens: dict[str, str] = {}
    for v in pd_vecs["derivation_vectors"]:
        ok, out = derive_process_declaration(
            v["namespace"], v["derivation_id"], v["declared_properties"]
        )
        require(ok == v["expected_ok"], f"process-declaration {v['id']}: ok mismatch")
        if ok:
            require(
                out == v["expected_value"], f"process-declaration {v['id']}: mismatch"
            )
            pd_tokens[v["id"]] = out
            if "expected_jcs" in v:
                require(
                    jcs_dumps(v["declared_properties"]) == v["expected_jcs"],
                    f"process-declaration {v['id']}: JCS UTF-16 ordering mismatch",
                )
                _, mut_cp = derive_process_declaration(
                    v["namespace"],
                    v["derivation_id"],
                    v["declared_properties"],
                    codepoint_sort_mutation=True,
                )
                require(
                    mut_cp != out,
                    f"mutation check failed: code-point ordering did not diverge on {v['id']}",
                )
        else:
            require(
                out == v["expected_reason"],
                f"process-declaration {v['id']}: reason mismatch ({out})",
            )
    require(
        pd_tokens["process-declaration-incarnation-1"]
        != pd_tokens["process-declaration-incarnation-2-changed-input"],
        "process-declaration: changed incarnation_ref must produce distinct token",
    )

    # 8. Observation-only & method-confusion report binding controls.
    require(
        check_report_binding(
            "os-observation",
            "urn:3leaps:identity-evidence:host-identifier:v0",
            False,
            0,
        )
        == (True, None),
        "valid observation-only host-identifier binding refused",
    )
    require(
        check_report_binding(
            "os-observation",
            "urn:3leaps:identity-evidence:host-identifier:v0",
            True,
            0,
        )
        == (False, "not-observation-only"),
        "smuggled evaluator not refused",
    )
    require(
        check_report_binding(
            "os-observation",
            "urn:3leaps:identity-evidence:host-identifier:v0",
            False,
            1,
        )
        == (False, "not-observation-only"),
        "smuggled assessment not refused",
    )
    require(
        check_report_binding(
            "declaration", "urn:3leaps:identity-evidence:host-identifier:v0", False, 0
        )
        == (False, "method-profile-mismatch"),
        "declaration method under observed profile not refused",
    )
    require(
        check_report_binding(
            "os-observation",
            "urn:3leaps:identity-evidence:host-declaration:v0",
            False,
            0,
        )
        == (False, "method-profile-mismatch"),
        "observed method under declaration profile not refused",
    )

    # 9. EPR-0002 mutation controls.
    mut_ok, _ = validate_source(
        hi_prof, "machine-id", "0" * 32, "regular", skip_denylist=True
    )
    require(
        mut_ok, "mutation check failed: skipping deny-list did not flip all-zero reject"
    )

    _, mut_t1 = derive_process_identifier(
        pi_by_id["linux-timens-a"], skip_timens_projection=True
    )
    _, mut_t2 = derive_process_identifier(
        pi_by_id["linux-timens-b-divergence"], skip_timens_projection=True
    )
    require(
        mut_t1 == mut_t2,
        "mutation check failed: skipping time-namespace projection did not cause collision",
    )

    mut_hs_ok, _ = derive_process_identifier(
        pi_by_id["macos-kinfo-starttime-mismatched-host-scope"],
        skip_host_scope_normative=True,
    )
    require(
        mut_hs_ok,
        "mutation check failed: skipping host_scope normative check did not flip mismatched macOS host_scope reject",
    )

    c_pol = cmp_by_id["insufficient-missing-policy"]
    _, mut_code = compare_host_identifiers(
        c_pol["baseline"], c_pol["candidate"], c_pol["policy"], skip_policy_check=True
    )
    require(
        mut_code != "missing-policy",
        "mutation check failed: skipping policy check still returned missing-policy",
    )

    c_rev = cmp_by_id["insufficient-derivation-revision-mismatch"]
    mut_rev_out, _ = compare_host_identifiers(
        c_rev["baseline"], c_rev["candidate"], c_rev["policy"], skip_revision_check=True
    )
    require(
        mut_rev_out == "match",
        "mutation check failed: skipping derivation.revision check did not flip to match",
    )

    require(
        check_report_binding(
            "declaration",
            "urn:3leaps:identity-evidence:host-identifier:v0",
            False,
            0,
            skip_method_check=True,
        )
        == (True, None),
        "mutation check failed: skipping method check did not flip method-confusion reject",
    )
    require(
        check_report_binding(
            "os-observation",
            "urn:3leaps:identity-evidence:host-identifier:v0",
            True,
            1,
            skip_observation_only=True,
        )
        == (True, None),
        "mutation check failed: skipping observation-only check did not flip smuggled-evaluator reject",
    )

    print(
        "[ok] identity-evidence/v0 host & process identifier/declaration controls passed "
        "(4 profiles, pinned digests, schema disjointness, semantic admission, RFC 8785 UTF-16 JCS, "
        "derivation/composite/UUIDv8/deny-list/comparison/timens/host-revision vectors, and EPR-0002 mutations)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

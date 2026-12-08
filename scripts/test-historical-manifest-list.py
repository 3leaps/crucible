#!/usr/bin/env python3
"""Control suite for HISTORICAL-MANIFESTS.v1.ndjson (PDR-0008 §2.13)."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_PATH = (
    REPO_ROOT
    / "config"
    / "release"
    / "examples"
    / "historical-manifests-v1.golden.ndjson"
)
DOC_PATH = REPO_ROOT / "docs" / "standards" / "historical-manifest-list.md"

HEX40_RE = re.compile(r"\A[0-9a-f]{40}\Z")
HEX64_RE = re.compile(r"\A[0-9a-f]{64}\Z")
REPO_RE = re.compile(r"\A[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z")
DNS_HOST_RE = re.compile(
    r"\A(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}\Z"
)

MANIFEST_NAMES = ("SHA256SUMS", "SHA512SUMS")
CLOSED_REASONS = frozenset(
    {
        "release_withdrawn",
        "release_superseded",
        "manifest_absent",
        "signature_absent",
        "signature_invalid",
        "staged_mismatch",
    }
)
RELEASE_LEVEL_REASONS = frozenset({"release_withdrawn", "release_superseded"})
EVIDENCE_REQUIRED_REASONS = frozenset(
    {"release_withdrawn", "release_superseded", "staged_mismatch"}
)

HEADER_KEYS = (
    "record_type",
    "format_version",
    "repository",
    "adoption_tag",
    "adoption_commit",
    "prereleases_included",
    "inputs_evidence_ref",
    "pin_mapping",
    "record_count",
)
PIN_ENTRY_KEYS = ("pin_fingerprint", "pin_path", "tags")
INCLUDED_KEYS = (
    "record_type",
    "tag",
    "manifest",
    "disposition",
    "sha256",
    "ed25519_pin_fingerprint",
)
EXCLUDED_KEYS = (
    "record_type",
    "tag",
    "manifest",
    "disposition",
    "reason",
    "evidence_ref",
)


class ValidationError(ValueError):
    """Raised when a HISTORICAL-MANIFESTS.v1.ndjson payload violates the spec."""


def _parse_object_no_dups(raw_line: str) -> dict[str, Any]:
    def _reject_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValidationError(f"duplicate key: {k}")
            obj[k] = v
        return obj

    try:
        parsed = json.loads(raw_line, object_pairs_hook=_reject_dups)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValidationError("NDJSON line must be a JSON object")
    return parsed


def _check_canonical_line(raw_line: str, obj: dict[str, Any]) -> None:
    expected = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if raw_line != expected:
        raise ValidationError(
            "line is not in canonical compact deterministic JSON form"
        )


def _validate_https_uri(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValidationError(f"{field_name} must be a non-empty https:// URI")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValidationError(
            f"{field_name} contains whitespace or control characters: {value!r}"
        )
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValidationError(
            f"{field_name} has malformed URI authority or port: {value!r}"
        ) from exc
    if parts.scheme != "https":
        raise ValidationError(f"{field_name} must use https scheme: {value!r}")
    if parts.username is not None or parts.password is not None:
        raise ValidationError(f"{field_name} must not contain userinfo: {value!r}")
    if port is not None and not (1 <= port <= 65535):
        raise ValidationError(f"{field_name} has out-of-range port: {value!r}")
    if not parts.hostname or not DNS_HOST_RE.fullmatch(parts.hostname):
        raise ValidationError(f"{field_name} must have a valid DNS host: {value!r}")
    if not parts.path or parts.path == "/":
        raise ValidationError(
            f"{field_name} must include a non-root resource path: {value!r}"
        )
    return value


def _validate_pin_path(pin_path: Any) -> str:
    if not isinstance(pin_path, str) or not pin_path:
        raise ValidationError("pin_path must be a non-empty string")
    if pin_path.startswith("/") or "\\" in pin_path:
        raise ValidationError(f"pin_path must be repo-relative POSIX path: {pin_path}")
    parts = pin_path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValidationError(f"pin_path contains invalid segment: {pin_path}")
    return pin_path


def validate_historical_manifests(
    raw: bytes,
    *,
    expected_repository: str | None = None,
    expected_adoption_tag: str | None = None,
    expected_adoption_commit: str | None = None,
) -> dict[str, Any]:
    """Validate raw bytes against HISTORICAL-MANIFESTS.v1.ndjson rules."""
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValidationError("UTF-8 BOM is forbidden")
    if b"\r" in raw:
        raise ValidationError("CR bytes are forbidden; use LF only")
    if not raw.endswith(b"\n"):
        raise ValidationError("file must end with a single LF")
    if raw.endswith(b"\n\n"):
        raise ValidationError("trailing blank line is forbidden")

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError(f"invalid UTF-8: {exc}") from exc

    lines = text.split("\n")[:-1]
    if not lines:
        raise ValidationError("file must contain at least a header record")
    if any(line == "" for line in lines):
        raise ValidationError("blank lines are forbidden")

    # Line 1: header
    header = _parse_object_no_dups(lines[0])
    if tuple(header.keys()) != HEADER_KEYS:
        raise ValidationError(f"header keys mismatch: {tuple(header.keys())}")
    _check_canonical_line(lines[0], header)

    if header["record_type"] != "header":
        raise ValidationError("line 1 record_type must be 'header'")
    if type(header["format_version"]) is not int or header["format_version"] != 1:
        raise ValidationError("format_version must be integer 1")
    repo = header["repository"]
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo):
        raise ValidationError(f"invalid repository identifier: {repo!r}")
    adoption_tag = header["adoption_tag"]
    if not isinstance(adoption_tag, str) or not adoption_tag:
        raise ValidationError("adoption_tag must be non-empty string")
    adoption_commit = header["adoption_commit"]
    if not isinstance(adoption_commit, str) or not HEX40_RE.fullmatch(adoption_commit):
        raise ValidationError("adoption_commit must be 40 lowercase hex")
    if type(header["prereleases_included"]) is not bool:
        raise ValidationError("prereleases_included must be boolean")
    _validate_https_uri(header["inputs_evidence_ref"], "inputs_evidence_ref")

    if expected_repository is not None and repo != expected_repository:
        raise ValidationError("cross-repository substitution: repository mismatch")
    if expected_adoption_tag is not None and adoption_tag != expected_adoption_tag:
        raise ValidationError("cross-adoption-tag substitution: adoption_tag mismatch")
    if (
        expected_adoption_commit is not None
        and adoption_commit != expected_adoption_commit
    ):
        raise ValidationError("adoption_commit mismatch")

    pin_mapping = header["pin_mapping"]
    if not isinstance(pin_mapping, list):
        raise ValidationError("pin_mapping must be an array")
    tag_to_pin: dict[str, str] = {}
    seen_pin_paths: set[str] = set()
    prev_pin_sort_key: tuple[bytes, bytes, bytes] | None = None
    for entry in pin_mapping:
        if not isinstance(entry, dict) or tuple(entry.keys()) != PIN_ENTRY_KEYS:
            raise ValidationError("pin_mapping entry has invalid keys or order")
        fp = entry["pin_fingerprint"]
        if not isinstance(fp, str) or not HEX64_RE.fullmatch(fp):
            raise ValidationError(f"invalid pin_fingerprint: {fp!r}")
        pin_path = _validate_pin_path(entry["pin_path"])
        if pin_path in seen_pin_paths:
            raise ValidationError(f"duplicate pin_path: {pin_path}")
        seen_pin_paths.add(pin_path)

        tags = entry["tags"]
        if not isinstance(tags, list) or not tags:
            raise ValidationError("pin_mapping.tags must be a non-empty array")
        prev_tag_b: bytes | None = None
        for t in tags:
            if not isinstance(t, str) or not t:
                raise ValidationError(
                    "pin_mapping.tags entries must be non-empty strings"
                )
            if t == adoption_tag:
                raise ValidationError(
                    "adoption_tag cannot appear in historical pin_mapping"
                )
            tb = t.encode("utf-8")
            if prev_tag_b is not None and tb <= prev_tag_b:
                raise ValidationError(
                    "pin_mapping.tags must be strictly sorted bytewise without duplicates"
                )
            prev_tag_b = tb
            if t in tag_to_pin:
                raise ValidationError(
                    f"overlapping pin_mapping assignment for tag {t!r}"
                )
            tag_to_pin[t] = fp

        sort_key = (
            tags[0].encode("utf-8"),
            pin_path.encode("utf-8"),
            fp.encode("utf-8"),
        )
        if prev_pin_sort_key is not None and sort_key <= prev_pin_sort_key:
            raise ValidationError(
                "pin_mapping entries must be strictly sorted bytewise"
            )
        prev_pin_sort_key = sort_key

    record_count = header["record_count"]
    if type(record_count) is not int or record_count < 0 or record_count % 2 != 0:
        raise ValidationError("record_count must be an even non-negative integer")

    manifest_lines = lines[1:]
    if len(manifest_lines) != record_count:
        raise ValidationError(
            f"truncated or extra records: header record_count={record_count}, got {len(manifest_lines)}"
        )

    prev_key: tuple[bytes, bytes] | None = None
    tag_manifests: dict[str, set[str]] = {}
    tag_records: dict[str, list[dict[str, Any]]] = {}
    records: list[dict[str, Any]] = []

    for idx, line in enumerate(manifest_lines, start=2):
        rec = _parse_object_no_dups(line)
        if rec.get("record_type") != "manifest":
            raise ValidationError(f"line {idx}: record_type must be 'manifest'")
        disp = rec.get("disposition")
        if disp == "included":
            if tuple(rec.keys()) != INCLUDED_KEYS:
                raise ValidationError(
                    f"line {idx}: included keys mismatch: {tuple(rec.keys())}"
                )
        elif disp == "excluded":
            if tuple(rec.keys()) != EXCLUDED_KEYS:
                raise ValidationError(
                    f"line {idx}: excluded keys mismatch: {tuple(rec.keys())}"
                )
        else:
            raise ValidationError(f"line {idx}: invalid disposition {disp!r}")

        _check_canonical_line(line, rec)

        tag = rec["tag"]
        manifest = rec["manifest"]
        if not isinstance(tag, str) or not tag:
            raise ValidationError(f"line {idx}: tag must be non-empty string")
        if tag == adoption_tag:
            raise ValidationError(
                f"line {idx}: adoption_tag cannot appear as historical tag"
            )
        if manifest not in MANIFEST_NAMES:
            raise ValidationError(f"line {idx}: invalid manifest name {manifest!r}")

        sort_key = (tag.encode("utf-8"), manifest.encode("utf-8"))
        if prev_key is not None and sort_key <= prev_key:
            raise ValidationError(
                f"line {idx}: records must be strictly sorted bytewise by (tag, manifest)"
            )
        prev_key = sort_key
        tag_manifests.setdefault(tag, set()).add(manifest)
        tag_records.setdefault(tag, []).append(rec)

        if disp == "included":
            if not isinstance(rec["sha256"], str) or not HEX64_RE.fullmatch(
                rec["sha256"]
            ):
                raise ValidationError(f"line {idx}: invalid sha256")
            pin_fp = rec["ed25519_pin_fingerprint"]
            if not isinstance(pin_fp, str) or not HEX64_RE.fullmatch(pin_fp):
                raise ValidationError(f"line {idx}: invalid ed25519_pin_fingerprint")
            expected_pin = tag_to_pin.get(tag)
            if expected_pin is None:
                raise ValidationError(
                    f"line {idx}: tag {tag!r} has no assigned pin in header.pin_mapping"
                )
            if pin_fp != expected_pin:
                raise ValidationError(
                    f"line {idx}: ed25519_pin_fingerprint does not match pin_mapping for tag {tag!r}"
                )
        else:
            reason = rec["reason"]
            if reason not in CLOSED_REASONS:
                raise ValidationError(
                    f"line {idx}: unknown exclusion reason {reason!r}"
                )
            ev = rec["evidence_ref"]
            if reason in EVIDENCE_REQUIRED_REASONS:
                _validate_https_uri(ev, f"line {idx} evidence_ref")
            elif ev is not None:
                _validate_https_uri(ev, f"line {idx} evidence_ref")

        records.append(rec)

    # Every tag in pin_mapping must be a covered tag (no dangling assignments)
    dangling = set(tag_to_pin.keys()) - set(tag_manifests.keys())
    if dangling:
        raise ValidationError(
            f"pin_mapping references uncovered tags: {sorted(dangling)}"
        )

    # Every covered tag must have both SHA256SUMS and SHA512SUMS
    for tag, names in tag_manifests.items():
        if names != set(MANIFEST_NAMES):
            raise ValidationError(
                f"tag {tag!r} must have both SHA256SUMS and SHA512SUMS records"
            )

    # Release-level exclusions must apply identically to both sibling manifests
    for tag, recs in tag_records.items():
        release_reasons = {
            r["reason"]
            for r in recs
            if r["disposition"] == "excluded" and r["reason"] in RELEASE_LEVEL_REASONS
        }
        if release_reasons:
            if len(release_reasons) > 1 or any(
                r["disposition"] != "excluded" or r["reason"] not in release_reasons
                for r in recs
            ):
                raise ValidationError(
                    f"tag {tag!r} mixes release-level exclusion with incompatible sibling"
                )

    return {"header": header, "records": records}


_NEGATIVE_CONTROL_COUNT = 0


def _expect_reject(
    label: str, raw: bytes, *, match: str | None = None, **kwargs: Any
) -> None:
    global _NEGATIVE_CONTROL_COUNT
    try:
        validate_historical_manifests(raw, **kwargs)
    except ValidationError as exc:
        if match is not None and match not in str(exc):
            raise AssertionError(
                f"expected rejection for {label} matching {match!r}, got {str(exc)!r}"
            ) from exc
        _NEGATIVE_CONTROL_COUNT += 1
        return
    raise AssertionError(f"expected rejection for {label}, but validation passed")


def _extract_doc_ndjson_block() -> bytes:
    doc_text = DOC_PATH.read_text(encoding="utf-8")
    match = re.search(r"```ndjson\n(.*?)```", doc_text, flags=re.DOTALL)
    if not match:
        raise AssertionError(f"no ```ndjson block found in {DOC_PATH}")
    return match.group(1).encode("utf-8")


def _rebuild_golden_from_frozen_inputs() -> bytes:
    """Independently build HISTORICAL-MANIFESTS.v1.ndjson from frozen synthetic inputs."""
    repo = "example-org/example-tool"
    adoption_tag = "v0.3.0"
    adoption_commit = "1111111111111111111111111111111111111111"
    prereleases_included = False
    inputs_evidence_ref = (
        f"https://github.com/{repo}/blob/{adoption_commit}/docs/security/README.md"
    )

    # Frozen synthetic 42-byte Ed25519 minisign public blobs (alg[2] || key_id[8] || pubkey[32])
    pin_blobs = {
        "docs/security/example-tool-minisign-retired-1.pub": (
            b"Ed" + bytes([0x01] * 8) + bytes([0x11] * 32),
            ["v0.1.0", "v0.1.1"],
        ),
        "docs/security/example-tool-minisign.pub": (
            b"Ed" + bytes([0x02] * 8) + bytes([0x22] * 32),
            ["v0.2.0"],
        ),
    }

    pin_mapping = []
    tag_to_pin_fp: dict[str, str] = {}
    for pin_path, (blob, tags) in pin_blobs.items():
        fp = hashlib.sha256(blob).hexdigest()
        sorted_tags = sorted(tags, key=lambda s: s.encode("utf-8"))
        for t in sorted_tags:
            tag_to_pin_fp[t] = fp
        pin_mapping.append(
            {
                "pin_fingerprint": fp,
                "pin_path": pin_path,
                "tags": sorted_tags,
            }
        )
    pin_mapping.sort(
        key=lambda e: (
            e["tags"][0].encode("utf-8"),
            e["pin_path"].encode("utf-8"),
            e["pin_fingerprint"].encode("utf-8"),
        )
    )

    # Frozen synthetic release facts (raw manifest bytes, release-level dispositions, release pages)
    releases: dict[str, dict[str, Any]] = {
        "v0.1.0": {
            "release_url": f"https://github.com/{repo}/releases/tag/v0.1.0",
            "release_exclusion": None,
            "manifests": {
                "SHA256SUMS": b"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  example-tool-0.1.0-linux-amd64.tar.gz\n",
                "SHA512SUMS": None,
            },
        },
        "v0.1.1": {
            "release_url": f"https://github.com/{repo}/releases/tag/v0.1.1",
            "release_exclusion": (
                "release_withdrawn",
                f"https://github.com/{repo}/security/advisories/GHSA-0000-0000-0001",
            ),
            "manifests": {
                "SHA256SUMS": None,
                "SHA512SUMS": None,
            },
        },
        "v0.2.0": {
            "release_url": f"https://github.com/{repo}/releases/tag/v0.2.0",
            "release_exclusion": None,
            "manifests": {
                "SHA256SUMS": b"2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae  example-tool-0.2.0-linux-amd64.tar.gz\n",
                "SHA512SUMS": b"f7fbba6e0636f890e56fbbf3283e524c6fa3204ae298382d624741d0dc6638326e282c41be5e4254d8820772c5518a2c5a8c0c7f7eda19594a7eb539453e1ed7  example-tool-0.2.0-linux-amd64.tar.gz\n",
            },
        },
    }

    manifest_records: list[dict[str, Any]] = []
    for tag in sorted(releases.keys(), key=lambda s: s.encode("utf-8")):
        info = releases[tag]
        for manifest_name in sorted(MANIFEST_NAMES, key=lambda s: s.encode("utf-8")):
            if info["release_exclusion"] is not None:
                reason, ev_ref = info["release_exclusion"]
                manifest_records.append(
                    {
                        "record_type": "manifest",
                        "tag": tag,
                        "manifest": manifest_name,
                        "disposition": "excluded",
                        "reason": reason,
                        "evidence_ref": ev_ref,
                    }
                )
            else:
                raw_manifest = info["manifests"].get(manifest_name)
                if raw_manifest is None:
                    manifest_records.append(
                        {
                            "record_type": "manifest",
                            "tag": tag,
                            "manifest": manifest_name,
                            "disposition": "excluded",
                            "reason": "manifest_absent",
                            "evidence_ref": info["release_url"],
                        }
                    )
                else:
                    manifest_records.append(
                        {
                            "record_type": "manifest",
                            "tag": tag,
                            "manifest": manifest_name,
                            "disposition": "included",
                            "sha256": hashlib.sha256(raw_manifest).hexdigest(),
                            "ed25519_pin_fingerprint": tag_to_pin_fp[tag],
                        }
                    )

    header = {
        "record_type": "header",
        "format_version": 1,
        "repository": repo,
        "adoption_tag": adoption_tag,
        "adoption_commit": adoption_commit,
        "prereleases_included": prereleases_included,
        "inputs_evidence_ref": inputs_evidence_ref,
        "pin_mapping": pin_mapping,
        "record_count": len(manifest_records),
    }

    lines = [json.dumps(header, ensure_ascii=False, separators=(",", ":"))]
    lines.extend(
        json.dumps(rec, ensure_ascii=False, separators=(",", ":"))
        for rec in manifest_records
    )
    return ("\n".join(lines) + "\n").encode("utf-8")


def main() -> int:
    golden = GOLDEN_PATH.read_bytes()

    # 0. Independent rebuild from frozen inputs matches golden fixture byte-for-byte
    rebuilt = _rebuild_golden_from_frozen_inputs()
    assert rebuilt == golden, (
        "independent rebuild from frozen inputs drifted from golden"
    )

    # 1. Golden fixture passes with strict header binding
    parsed = validate_historical_manifests(
        golden,
        expected_repository="example-org/example-tool",
        expected_adoption_tag="v0.3.0",
        expected_adoption_commit="1111111111111111111111111111111111111111",
    )
    assert parsed["header"]["record_count"] == 6
    assert len(parsed["records"]) == 6

    # 2. Normative doc worked example matches golden fixture byte-for-byte
    doc_bytes = _extract_doc_ndjson_block()
    assert doc_bytes == golden, "doc worked example drifted from golden fixture"

    # 3. Negative controls
    _expect_reject("UTF-8 BOM", b"\xef\xbb\xbf" + golden)
    _expect_reject("CRLF endings", golden.replace(b"\n", b"\r\n"))
    _expect_reject("missing trailing LF", golden[:-1])
    _expect_reject("trailing blank line", golden + b"\n")
    _expect_reject("optional whitespace", golden.replace(b'":"', b'": "'))
    _expect_reject(
        "wrong repository", golden, expected_repository="other-org/other-tool"
    )
    _expect_reject("wrong adoption_tag", golden, expected_adoption_tag="v0.4.0")
    _expect_reject(
        "wrong adoption_commit",
        golden,
        expected_adoption_commit="2222222222222222222222222222222222222222",
    )

    lines = golden.decode("utf-8").splitlines()

    # Truncated list (drop last record without updating header)
    _expect_reject(
        "truncated list",
        ("\n".join(lines[:-1]) + "\n").encode("utf-8"),
        match="truncated or extra records",
    )

    # Reordered records (swap lines 1 and 2)
    swapped = [lines[0], lines[2], lines[1], *lines[3:]]
    _expect_reject(
        "reordered records",
        ("\n".join(swapped) + "\n").encode("utf-8"),
        match="strictly sorted bytewise",
    )

    # Unknown / free-text exclusion reason
    _expect_reject(
        "free-text exclusion reason",
        golden.replace(b'"release_withdrawn"', b'"network_timeout"'),
        match="unknown exclusion reason",
    )

    # Withdrawn release missing evidence_ref
    _expect_reject(
        "withdrawn without evidence_ref",
        golden.replace(
            b'"https://github.com/example-org/example-tool/security/advisories/GHSA-0000-0000-0001"',
            b"null",
            1,
        ),
        match="non-empty https:// URI",
    )

    # Malformed HTTPS URIs on both evidence_ref and inputs_evidence_ref
    for bad_uri in (
        "https:///notice",
        "https://#notice",
        "https://example.com:bad/notice",
        "https://exa%zz.mple/notice",
        "https://[broken/notice",
        "http://github.com/example-org/example-tool/releases/tag/v0.1.1",
        "https://github.com/",
    ):
        _expect_reject(
            f"malformed evidence_ref {bad_uri}",
            golden.replace(
                b"https://github.com/example-org/example-tool/security/advisories/GHSA-0000-0000-0001",
                bad_uri.encode("utf-8"),
                1,
            ),
        )
        _expect_reject(
            f"malformed inputs_evidence_ref {bad_uri}",
            golden.replace(
                b"https://github.com/example-org/example-tool/blob/1111111111111111111111111111111111111111/docs/security/README.md",
                bad_uri.encode("utf-8"),
                1,
            ),
        )

    # Excluded record leaking a sha256 field
    leaked = lines[2].replace(
        '"disposition":"excluded"',
        '"disposition":"excluded","sha256":"' + "0" * 64 + '"',
    )
    _expect_reject(
        "excluded digest leak",
        ("\n".join([lines[0], lines[1], leaked, *lines[3:]]) + "\n").encode("utf-8"),
        match="excluded keys mismatch",
    )

    # Release-level withdrawal leaving an included sibling
    mixed_withdrawn = [
        lines[0],
        lines[1],
        lines[2],
        '{"record_type":"manifest","tag":"v0.1.1","manifest":"SHA256SUMS","disposition":"included","sha256":"'
        + "a" * 64
        + '","ed25519_pin_fingerprint":"5261868e829ad8abfc9aef73f84ad209a1c14c7f3c8a0285ddfe17a59cce743d"}',
        lines[4],
        lines[5],
        lines[6],
    ]
    _expect_reject(
        "withdrawn release with included sibling",
        ("\n".join(mixed_withdrawn) + "\n").encode("utf-8"),
        match="release-level exclusion with incompatible sibling",
    )

    # Wrong pin assigned for tag (using v0.2.0's declared pin on v0.1.0)
    _expect_reject(
        "wrong declared pin for tag",
        golden.replace(
            b'"tag":"v0.1.0","manifest":"SHA256SUMS","disposition":"included","sha256":"4d68d6c80c1471a1cd807c206e0c97f79c4d3c47e1989bf14a9ad1ee6534478e","ed25519_pin_fingerprint":"5261868e829ad8abfc9aef73f84ad209a1c14c7f3c8a0285ddfe17a59cce743d"',
            b'"tag":"v0.1.0","manifest":"SHA256SUMS","disposition":"included","sha256":"4d68d6c80c1471a1cd807c206e0c97f79c4d3c47e1989bf14a9ad1ee6534478e","ed25519_pin_fingerprint":"62a1e40a9f5df193b8069d13e41e50b6ed78a7793650d5ce8ebd0773aec71ccb"',
        ),
        match="does not match pin_mapping for tag",
    )

    # Overlapping pin_mapping tags
    _expect_reject(
        "overlapping pin_mapping tags",
        golden.replace(b'"tags":["v0.2.0"]', b'"tags":["v0.1.1","v0.2.0"]'),
        match="overlapping pin_mapping assignment",
    )

    # Dangling tag in pin_mapping not present in manifest records
    _expect_reject(
        "dangling pin_mapping tag",
        golden.replace(b'"tags":["v0.2.0"]', b'"tags":["v0.2.0","v0.2.1"]'),
        match="uncovered tags",
    )

    # Escaped trailing newline in hex fields (guards against regex $ match)
    _expect_reject(
        "trailing newline in adoption_commit",
        golden.replace(
            b'"adoption_commit":"1111111111111111111111111111111111111111"',
            b'"adoption_commit":"1111111111111111111111111111111111111111\\n"',
        ),
        match="adoption_commit must be 40 lowercase hex",
    )
    _expect_reject(
        "trailing newline in sha256",
        golden.replace(
            b'"sha256":"4d68d6c80c1471a1cd807c206e0c97f79c4d3c47e1989bf14a9ad1ee6534478e"',
            b'"sha256":"4d68d6c80c1471a1cd807c206e0c97f79c4d3c47e1989bf14a9ad1ee6534478e\\n"',
        ),
        match="invalid sha256",
    )

    # Even-count incomplete sibling pairs (record_count=2: v0.1.0 SHA256SUMS + v0.2.0 SHA512SUMS)
    even_incomplete = [
        lines[0]
        .replace('"tags":["v0.1.0","v0.1.1"]', '"tags":["v0.1.0"]')
        .replace('"record_count":6', '"record_count":2'),
        lines[1],
        lines[6],
    ]
    _expect_reject(
        "even-count incomplete sibling pairs",
        ("\n".join(even_incomplete) + "\n").encode("utf-8"),
        match="must have both SHA256SUMS and SHA512SUMS records",
    )

    # Duplicate key
    dup_key = lines[1].replace('"tag":"v0.1.0"', '"tag":"v0.1.0","tag":"v0.1.0"')
    _expect_reject(
        "duplicate key",
        ("\n".join([lines[0], dup_key, *lines[2:]]) + "\n").encode("utf-8"),
        match="duplicate key",
    )

    print(
        f"ok: historical-manifests-v1 independent rebuild, golden fixture, doc parity, and {_NEGATIVE_CONTROL_COUNT} negative controls PASS"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

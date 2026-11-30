#!/usr/bin/env python3
"""Tag-only (assets: []) PDR-0010 release publication ceremony for 3leaps/crucible.

Subcommands:
  stage   - Verify signed tag, create/resume draft release, read back draft state,
            and write an exclusive external pre-publication verification record.
            Always reports STAGED_UNPUBLISHED (never complete).
  publish - Re-verify draft against the external pre-publication record, publish
            the exact checked release ID, verify immutable published state and
            forge attestation, and write a separate post-publication observation.
  verify  - Independently re-verify an already-published release against its
            original external pre-publication verification record.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any

EXPECTED_HOST = "github.com"
EXPECTED_REPO = "3leaps/crucible"
EXPECTED_REPO_QUALIFIED = f"{EXPECTED_HOST}/{EXPECTED_REPO}"
DEFINITION_PATH = "config/release/release-definition.json"
POST_CREATE_READBACK_DEFAULT_ATTEMPTS = 5
POST_CREATE_READBACK_MIN_ATTEMPTS = 1
POST_CREATE_READBACK_MAX_ATTEMPTS = 10
POST_CREATE_READBACK_DEFAULT_BACKOFF_MS = 500
POST_CREATE_READBACK_MIN_BACKOFF_MS = 0
POST_CREATE_READBACK_MAX_BACKOFF_MS = 5000
POST_CREATE_READBACK_MAX_SLEEP_MS = 4000
REQUIRED_DEFINITION_KEYS = {
    "schema_version",
    "profile",
    "repository",
    "tag_pattern",
    "companion_tags",
    "notes_path_template",
    "assets",
}
RETIRED_ENV_VARS = (
    "RELEASE_TAG",
    "CRUCIBLE_RELEASE_TAG",
    "CRUCIBLE_GPG_HOMEDIR",
    "CRUCIBLE_PGP_KEY_ID",
    "CRUCIBLE_TAGGER_NAME",
    "CRUCIBLE_TAGGER_EMAIL",
    "CRUCIBLE_ALLOW_NON_MAIN",
    "CRUCIBLE_REQUIRE_TAG",
    "THREELEAPS_CRUCIBLE_REQUIRE_TAG",
    "CRUCIBLE_DECERNOR_BIN",
    "DECERNOR_BIN",
)
SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
HTTP_STATUS_RE = re.compile(r"^HTTP/[0-9.]+ ([0-9]{3})\b")
SAFE_SEMVER_TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+$")
SAFE_RELEASE_URL_RE = re.compile(
    r"^https://github\.com/3leaps/crucible/releases/tag/(?:v[0-9]+\.[0-9]+\.[0-9]+|untagged-[0-9a-f]{1,40})$"
)


class CeremonyError(Exception):
    def __init__(self, outcome: str, message: str) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.message = message


def utc_now() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_bool_flag(raw: str) -> bool:
    if raw == "true":
        return True
    if raw == "false":
        return False
    raise argparse.ArgumentTypeError("expected explicit 'true' or 'false'")


def make_bounded_int_parser(min_val: int, max_val: int, label: str):
    def _parse(raw: str) -> int:
        try:
            value = int(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                f"{label} must be an integer between {min_val} and {max_val}"
            ) from exc
        if value < min_val or value > max_val:
            raise argparse.ArgumentTypeError(
                f"{label} must be between {min_val} and {max_val} (got {value})"
            )
        return value

    return _parse


def run_cmd(
    argv: list[str],
    *,
    cwd: pathlib.Path,
    binary: bool = False,
    stdin_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[Any]:
    if binary:
        return subprocess.run(
            argv,
            cwd=str(cwd),
            input=stdin_bytes,
            capture_output=True,
            check=False,
        )
    stdin_text = stdin_bytes.decode("utf-8") if stdin_bytes is not None else None
    return subprocess.run(
        argv,
        cwd=str(cwd),
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def check_environment() -> None:
    present = [name for name in RETIRED_ENV_VARS if name in os.environ]
    if present:
        raise CeremonyError(
            "REFUSED",
            f"retired or unprefixed release variable set: {' '.join(present)}",
        )
    gh_host = os.environ.get("GH_HOST", "")
    if gh_host and gh_host != EXPECTED_HOST:
        raise CeremonyError(
            "REFUSED",
            f"conflicting GH_HOST={gh_host!r}; this ceremony is pinned to {EXPECTED_HOST!r}",
        )
    if os.environ.get("GH_ENTERPRISE_TOKEN"):
        raise CeremonyError(
            "REFUSED",
            "GH_ENTERPRISE_TOKEN is set; unset enterprise overrides before running this ceremony",
        )


def repo_root(cwd: pathlib.Path) -> pathlib.Path:
    res = run_cmd(["git", "rev-parse", "--show-toplevel"], cwd=cwd)
    if res.returncode != 0 or not res.stdout.strip():
        raise CeremonyError("REFUSED", "not inside a git repository")
    return pathlib.Path(res.stdout.strip()).resolve()


def git_common_dir(root: pathlib.Path) -> pathlib.Path:
    res = run_cmd(["git", "rev-parse", "--git-common-dir"], cwd=root)
    if res.returncode != 0 or not res.stdout.strip():
        raise CeremonyError("REFUSED", "unable to resolve git common dir")
    raw = pathlib.Path(res.stdout.strip())
    if not raw.is_absolute():
        raw = root / raw
    return raw.resolve()


def open_validated_dir_fd(dir_path: pathlib.Path) -> tuple[int, pathlib.Path]:
    """Open dir_path component-by-component refusing symlinks along the chain.

    On macOS, permits only the standard OS root aliases /tmp -> /private/tmp
    and /var -> /private/var when they appear as the leading top-level segment.
    """
    if not dir_path.is_absolute():
        raise CeremonyError("REFUSED", f"path must be absolute: {dir_path}")

    parts = list(dir_path.parts)
    if not parts or parts[0] != os.sep:
        raise CeremonyError("REFUSED", f"path must start at root: {dir_path}")
    segments = parts[1:]

    # Permit only macOS system root aliases (/tmp -> /private/tmp, /var -> /private/var).
    if sys.platform == "darwin" and segments and segments[0] in ("tmp", "var"):
        top = pathlib.Path(os.sep) / segments[0]
        if top.is_symlink() and top.resolve() == pathlib.Path("/private") / segments[0]:
            segments = ["private", *segments]

    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW

    try:
        cur_fd = os.open(os.sep, flags)
    except OSError as exc:
        raise CeremonyError("REFUSED", f"unable to open root directory: {exc}") from exc

    walked = pathlib.Path(os.sep)
    try:
        for seg in segments:
            if seg in ("", "."):
                continue
            if seg == "..":
                raise CeremonyError(
                    "REFUSED", f"parent traversal '..' is not allowed in {dir_path}"
                )
            try:
                next_fd = os.open(seg, flags, dir_fd=cur_fd)
            except OSError as exc:
                raise CeremonyError(
                    "REFUSED",
                    f"directory component {walked / seg} is missing, not a directory, or a symlink: {exc}",
                ) from exc
            os.close(cur_fd)
            cur_fd = next_fd
            walked = walked / seg
        st = os.fstat(cur_fd)
        if not stat.S_ISDIR(st.st_mode):
            raise CeremonyError(
                "REFUSED", f"target parent is not a directory: {dir_path}"
            )
    except Exception:
        os.close(cur_fd)
        raise
    return cur_fd, walked


def open_external_record_parent(
    record_path: pathlib.Path, root: pathlib.Path
) -> tuple[int, str, pathlib.Path]:
    if not record_path.is_absolute():
        raise CeremonyError(
            "REFUSED",
            f"verification record path must be absolute: {record_path}",
        )
    filename = record_path.name
    if not filename or filename in (".", ".."):
        raise CeremonyError(
            "REFUSED", f"invalid verification record filename: {record_path}"
        )

    dir_fd, walked_parent = open_validated_dir_fd(record_path.parent)
    resolved_root = root.resolve()
    if walked_parent == resolved_root or resolved_root in walked_parent.parents:
        os.close(dir_fd)
        raise CeremonyError(
            "REFUSED",
            f"verification record must live outside the repository checkout: {record_path}",
        )
    return dir_fd, filename, walked_parent


class LocalLock:
    """Exclusive local lock keyed to canonical (host, repo, tag) in git common dir.

    Provides local exclusion across all invocations targeting the same
    repository/tag regardless of --record path. Remote forge write authority is
    an access-control boundary enforced separately.
    """

    def __init__(self, root: pathlib.Path, host: str, repo: str, tag: str) -> None:
        self.lock_dir = git_common_dir(root)
        key = hashlib.sha256(f"{host}/{repo}/{tag}".encode("utf-8")).hexdigest()[:24]
        self.lock_name = f"crucible-release-{key}.lock"
        self.dir_fd: int | None = None
        self.lock_ino: tuple[int, int] | None = None

    def __enter__(self) -> LocalLock:
        dir_fd, _walked = open_validated_dir_fd(self.lock_dir)
        self.dir_fd = dir_fd
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd: int | None = None
        created = False
        try:
            fd = os.open(self.lock_name, flags, 0o600, dir_fd=dir_fd)
            created = True
            st = os.fstat(fd)
            self.lock_ino = (st.st_dev, st.st_ino)
            payload = f"pid={os.getpid()} acquired_at={utc_now()}\n".encode("utf-8")
            os.write(fd, payload)
            os.fsync(fd)
            os.close(fd)
            fd = None
        except FileExistsError as exc:
            os.close(dir_fd)
            self.dir_fd = None
            raise CeremonyError(
                "LOCKED",
                f"local publication lock already exists for this repo/tag: {self.lock_dir / self.lock_name}",
            ) from exc
        except OSError as exc:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if created:
                try:
                    os.unlink(self.lock_name, dir_fd=dir_fd)
                except OSError:
                    pass
            os.close(dir_fd)
            self.dir_fd = None
            self.lock_ino = None
            raise CeremonyError(
                "REFUSED",
                f"unable to acquire local lock {self.lock_dir / self.lock_name}: {exc}",
            ) from exc
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        if self.dir_fd is None:
            return
        try:
            if self.lock_ino is not None:
                try:
                    st = os.lstat(self.lock_name, dir_fd=self.dir_fd)
                    if (st.st_dev, st.st_ino) == self.lock_ino:
                        os.unlink(self.lock_name, dir_fd=self.dir_fd)
                except OSError:
                    pass
        finally:
            os.close(self.dir_fd)
            self.dir_fd = None
            self.lock_ino = None


def write_json_exclusive_fd(
    dir_fd: int, filename: str, data: dict[str, Any], display_path: pathlib.Path
) -> None:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        fd = os.open(filename, flags, 0o600, dir_fd=dir_fd)
    except FileExistsError as exc:
        raise CeremonyError(
            "REFUSED",
            f"verification record already exists (never overwrite): {display_path}",
        ) from exc
    except OSError as exc:
        raise CeremonyError(
            "REFUSED",
            f"unable to create record exclusively at {display_path}: {exc}",
        ) from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.fsync(dir_fd)
    except OSError as exc:
        raise CeremonyError(
            "REFUSED", f"failed writing record {display_path}: {exc}"
        ) from exc


def read_json_nofollow_fd(
    dir_fd: int, filename: str, display_path: pathlib.Path
) -> dict[str, Any]:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(filename, flags, dir_fd=dir_fd)
    except OSError as exc:
        raise CeremonyError(
            "REFUSED",
            f"unable to open verification record {display_path}: {exc}",
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            raise CeremonyError(
                "REFUSED", f"verification record is not a regular file: {display_path}"
            )
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read()
        parsed = json.loads(raw.decode("utf-8"))
    except CeremonyError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CeremonyError(
            "REFUSED",
            f"invalid verification record {display_path}: {exc}",
        ) from exc
    if not isinstance(parsed, dict):
        raise CeremonyError(
            "REFUSED", f"verification record must be a JSON object: {display_path}"
        )
    return parsed


def load_and_validate_definition(
    root: pathlib.Path,
    commit_sha: str,
    repo: str,
    tag: str,
) -> tuple[dict[str, Any], str, str, str]:
    blob_sha_res = run_cmd(
        ["git", "rev-parse", "--verify", f"{commit_sha}:{DEFINITION_PATH}"],
        cwd=root,
    )
    if blob_sha_res.returncode != 0 or not SHA1_RE.match(blob_sha_res.stdout.strip()):
        raise CeremonyError(
            "REFUSED",
            f"missing committed release definition {DEFINITION_PATH} at {commit_sha}",
        )
    blob_sha = blob_sha_res.stdout.strip()

    raw_res = run_cmd(
        ["git", "show", f"{commit_sha}:{DEFINITION_PATH}"], cwd=root, binary=True
    )
    if raw_res.returncode != 0:
        raise CeremonyError(
            "REFUSED",
            f"failed reading committed {DEFINITION_PATH} at {commit_sha}",
        )
    raw_bytes: bytes = raw_res.stdout
    decl_sha256 = sha256_bytes(raw_bytes)
    try:
        decl = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CeremonyError(
            "REFUSED", f"invalid JSON in {DEFINITION_PATH}: {exc}"
        ) from exc

    if not isinstance(decl, dict):
        raise CeremonyError("REFUSED", f"{DEFINITION_PATH} must be a JSON object")
    if set(decl.keys()) != REQUIRED_DEFINITION_KEYS:
        extra = sorted(set(decl.keys()) - REQUIRED_DEFINITION_KEYS)
        missing = sorted(REQUIRED_DEFINITION_KEYS - set(decl.keys()))
        raise CeremonyError(
            "REFUSED",
            f"{DEFINITION_PATH} schema mismatch (missing={missing}, extra={extra})",
        )
    if decl["schema_version"] != "1":
        raise CeremonyError(
            "REFUSED", f"unsupported schema_version: {decl['schema_version']!r}"
        )
    if decl["profile"] != "PDR-0010":
        raise CeremonyError("REFUSED", f"unexpected profile: {decl['profile']!r}")
    if decl["repository"] != EXPECTED_REPO or decl["repository"] != repo:
        raise CeremonyError(
            "REFUSED",
            f"repository mismatch: arg={repo!r}, declaration={decl['repository']!r}",
        )
    if not isinstance(decl["tag_pattern"], str) or not re.match(
        decl["tag_pattern"], tag
    ):
        raise CeremonyError(
            "REFUSED",
            f"tag {tag!r} does not match committed tag_pattern {decl['tag_pattern']!r}",
        )
    if decl["companion_tags"] != []:
        raise CeremonyError("REFUSED", "tag-only ceremony requires companion_tags: []")
    if decl["assets"] != []:
        raise CeremonyError("REFUSED", "tag-only ceremony requires assets: []")
    tpl = decl["notes_path_template"]
    if not isinstance(tpl, str) or "{tag}" not in tpl:
        raise CeremonyError("REFUSED", "notes_path_template must contain '{tag}'")
    notes_rel = tpl.format(tag=tag)
    if notes_rel.startswith("/") or ".." in pathlib.PurePosixPath(notes_rel).parts:
        raise CeremonyError(
            "REFUSED", f"unsafe notes_path resolved from template: {notes_rel!r}"
        )

    return decl, blob_sha, decl_sha256, notes_rel


def read_tagged_notes(
    root: pathlib.Path, commit_sha: str, notes_rel: str
) -> tuple[str, str]:
    raw_res = run_cmd(
        ["git", "show", f"{commit_sha}:{notes_rel}"], cwd=root, binary=True
    )
    if raw_res.returncode != 0:
        raise CeremonyError(
            "REFUSED",
            f"release notes {notes_rel} not found at tagged commit {commit_sha}",
        )
    raw_bytes: bytes = raw_res.stdout
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CeremonyError(
            "REFUSED",
            f"release notes {notes_rel} is not valid UTF-8: {exc}",
        ) from exc
    return text, sha256_bytes(raw_bytes)


def verify_local_tag(root: pathlib.Path, tag: str) -> tuple[str, str]:
    # Capture immutable tag object SHA once, peel commit from that exact object,
    # verify pinned signature and ruleset attestation, and confirm ref did not move.
    tag_obj_res = run_cmd(
        ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{tag}}"], cwd=root
    )
    if tag_obj_res.returncode != 0 or not SHA1_RE.match(tag_obj_res.stdout.strip()):
        raise CeremonyError(
            "REFUSED",
            f"{tag} is not a local annotated tag (lightweight or missing tag refused)",
        )
    tag_object_sha = tag_obj_res.stdout.strip()

    commit_res = run_cmd(
        ["git", "rev-parse", "--verify", f"{tag_object_sha}^{{commit}}"], cwd=root
    )
    if commit_res.returncode != 0 or not SHA1_RE.match(commit_res.stdout.strip()):
        raise CeremonyError(
            "REFUSED", f"tag object {tag_object_sha} does not peel to a commit"
        )
    commit_sha = commit_res.stdout.strip()

    pin_res = run_cmd(
        ["bash", "./scripts/verify-pinned-tag.sh", tag, tag_object_sha], cwd=root
    )
    if pin_res.returncode != 0:
        raise CeremonyError(
            "REFUSED",
            f"pinned tag verification failed for {tag}: {pin_res.stderr.strip() or pin_res.stdout.strip()}",
        )

    att_res = run_cmd(
        [
            "bash",
            "./scripts/release-guard-tag-ruleset.sh",
            "--verify-tag-attestation",
            tag_object_sha,
        ],
        cwd=root,
    )
    if att_res.returncode != 0:
        raise CeremonyError(
            "REFUSED",
            f"tag ruleset attestation check failed for {tag}: {att_res.stderr.strip() or att_res.stdout.strip()}",
        )

    # Confirm the local ref did not move while verification ran.
    recheck_res = run_cmd(
        ["git", "rev-parse", "--verify", f"refs/tags/{tag}^{{tag}}"], cwd=root
    )
    if recheck_res.returncode != 0 or recheck_res.stdout.strip() != tag_object_sha:
        raise CeremonyError(
            "TAG_MISMATCH",
            f"local tag {tag} changed during verification (expected {tag_object_sha}, got {recheck_res.stdout.strip()!r})",
        )

    return tag_object_sha, commit_sha


def gh_api_json(
    root: pathlib.Path,
    endpoint: str,
    *,
    method: str | None = None,
    stdin_json: dict[str, Any] | None = None,
    extra_args: list[str] | None = None,
) -> Any:
    argv = ["gh", "api", "--hostname", EXPECTED_HOST]
    if method:
        argv.extend(["--method", method])
    if extra_args:
        argv.extend(extra_args)
    if stdin_json is not None:
        argv.extend(["--input", "-"])
    argv.append(endpoint)
    stdin_bytes = (
        json.dumps(stdin_json).encode("utf-8") if stdin_json is not None else None
    )
    res = run_cmd(argv, cwd=root, stdin_bytes=stdin_bytes)
    if res.returncode != 0:
        raise CeremonyError(
            "REMOTE_ERROR",
            f"gh api {endpoint} failed (rc={res.returncode}): {res.stderr.strip() or res.stdout.strip()}",
        )
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise CeremonyError(
            "REMOTE_ERROR",
            f"gh api {endpoint} returned invalid JSON: {exc}",
        ) from exc


def gh_api_latest_status(
    root: pathlib.Path, repo: str
) -> tuple[int | None, dict[str, Any] | None, str]:
    """Query repos/{repo}/releases/latest with -i so 404 is distinct from errors."""
    argv = [
        "gh",
        "api",
        "--hostname",
        EXPECTED_HOST,
        "-i",
        f"repos/{repo}/releases/latest",
    ]
    res = run_cmd(argv, cwd=root)
    combined = res.stdout
    # Split HTTP headers and body on first blank line (CRLF or LF).
    if "\r\n\r\n" in combined:
        head, body = combined.split("\r\n\r\n", 1)
    elif "\n\n" in combined:
        head, body = combined.split("\n\n", 1)
    else:
        head, body = "", combined

    status_code: int | None = None
    for line in head.splitlines():
        m = HTTP_STATUS_RE.match(line.strip())
        if m:
            status_code = int(m.group(1))
            break

    if res.returncode == 0:
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError as exc:
            return status_code, None, f"invalid JSON in releases/latest: {exc}"
        if not isinstance(parsed, dict):
            return status_code, None, "releases/latest response is not a JSON object"
        return status_code or 200, parsed, ""

    if status_code == 404:
        return 404, None, "no published latest release (HTTP 404)"
    detail = res.stderr.strip() or body.strip() or f"rc={res.returncode}"
    return (
        status_code,
        None,
        f"failed reading releases/latest (status={status_code}): {detail}",
    )


def verify_remote_tag(
    root: pathlib.Path,
    repo: str,
    tag: str,
    expected_tag_object_sha: str,
    expected_commit_sha: str,
) -> None:
    ref_obj = gh_api_json(root, f"repos/{repo}/git/ref/tags/{tag}")
    obj = ref_obj.get("object") if isinstance(ref_obj, dict) else None
    if (
        not isinstance(obj, dict)
        or obj.get("type") != "tag"
        or obj.get("sha") != expected_tag_object_sha
    ):
        raise CeremonyError(
            "TAG_MISMATCH",
            f"remote tag {tag} does not resolve to verified annotated tag object {expected_tag_object_sha} (got {obj!r})",
        )
    tag_meta = gh_api_json(root, f"repos/{repo}/git/tags/{expected_tag_object_sha}")
    verif = tag_meta.get("verification") if isinstance(tag_meta, dict) else None
    if not isinstance(verif, dict) or verif.get("verified") is not True:
        raise CeremonyError(
            "TAG_UNVERIFIED",
            f"GitHub does not report tag {tag} ({expected_tag_object_sha}) verified: {verif!r}",
        )
    target = tag_meta.get("object") if isinstance(tag_meta, dict) else None
    if (
        not isinstance(target, dict)
        or target.get("type") != "commit"
        or target.get("sha") != expected_commit_sha
    ):
        raise CeremonyError(
            "TAG_MISMATCH",
            f"remote tag object {expected_tag_object_sha} does not point to verified commit {expected_commit_sha} (got {target!r})",
        )


def list_remote_releases(root: pathlib.Path, repo: str) -> list[dict[str, Any]]:
    res = run_cmd(
        [
            "gh",
            "api",
            "--hostname",
            EXPECTED_HOST,
            "--paginate",
            "--slurp",
            f"repos/{repo}/releases?per_page=100",
        ],
        cwd=root,
    )
    if res.returncode != 0:
        raise CeremonyError(
            "REMOTE_ERROR",
            f"failed listing releases for {repo}: {res.stderr.strip() or res.stdout.strip()}",
        )
    try:
        pages = json.loads(res.stdout)
    except json.JSONDecodeError as exc:
        raise CeremonyError("REMOTE_ERROR", f"invalid releases JSON: {exc}") from exc
    if not isinstance(pages, list):
        raise CeremonyError(
            "REMOTE_ERROR",
            f"unexpected releases payload type: {type(pages).__name__} (expected JSON array of pages)",
        )
    releases: list[dict[str, Any]] = []
    for page in pages:
        if not isinstance(page, list):
            raise CeremonyError(
                "REMOTE_ERROR",
                f"unexpected releases page type: {type(page).__name__} (expected JSON array)",
            )
        for rel in page:
            if not isinstance(rel, dict):
                raise CeremonyError(
                    "REMOTE_ERROR",
                    f"unexpected release entry type: {type(rel).__name__} (expected JSON object)",
                )
            if not isinstance(rel.get("tag_name"), str) or not rel["tag_name"]:
                raise CeremonyError(
                    "REMOTE_ERROR",
                    f"release entry missing non-empty string tag_name (got {type(rel.get('tag_name')).__name__})",
                )
            releases.append(rel)
    return releases


def find_remote_releases_for_tag(
    root: pathlib.Path, repo: str, tag: str
) -> list[dict[str, Any]]:
    return [
        rel for rel in list_remote_releases(root, repo) if rel.get("tag_name") == tag
    ]


def format_diagnostic_id(val: Any) -> str:
    """Render a release ID only if it is a strict non-boolean integer."""
    if isinstance(val, int) and not isinstance(val, bool):
        return str(val)
    return "(non-int)"


def format_diagnostic_bool(val: Any) -> str:
    """Render a draft flag only if it is a strict boolean."""
    if val is True:
        return "true"
    if val is False:
        return "false"
    return "(non-bool)"


def format_diagnostic_tag(val: Any) -> str:
    """Render a tag only if it matches vMAJOR.MINOR.PATCH; omit all other text."""
    if val is None or val == "":
        return "(empty)"
    if isinstance(val, str) and SAFE_SEMVER_TAG_RE.fullmatch(val):
        return val
    return "(non-semver-tag omitted)"


def summarize_create_output(raw: str) -> str:
    """Validate create stdout as an expected release URL (vX.Y.Z or untagged-<hex>);
    never echo arbitrary output or credential-shaped suffixes."""
    if not raw:
        return "(empty)"
    if len(raw) <= 120 and SAFE_RELEASE_URL_RE.fullmatch(raw):
        return raw
    return f"(non-release output omitted, len={len(raw)})"


def probe_release_view_diagnostic(root: pathlib.Path, tag: str) -> dict[str, Any]:
    """Read-only diagnostic probe via gh release view (GraphQL) to distinguish
    REST /releases eventual consistency from a genuinely missing draft.

    Never returns raw child stderr/stdout so untrusted or credential-bearing
    output cannot be reflected into logs.
    """
    res = run_cmd(
        [
            "gh",
            "release",
            "view",
            tag,
            "--repo",
            EXPECTED_REPO_QUALIFIED,
            "--json",
            "databaseId,isDraft,tagName,url",
        ],
        cwd=root,
    )
    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip()
        lowered = detail.lower()
        if "release not found" in lowered or "not found" in lowered or "404" in lowered:
            return {"status": "not_found", "reason": f"rc={res.returncode}"}
        return {"status": "error", "reason": f"rc={res.returncode}"}
    try:
        parsed = json.loads(res.stdout)
    except json.JSONDecodeError:
        return {"status": "error", "reason": "invalid_json"}
    if not isinstance(parsed, dict):
        return {
            "status": "error",
            "reason": f"unexpected_json_type:{type(parsed).__name__}",
        }
    db_id = parsed.get("databaseId")
    is_draft = parsed.get("isDraft")
    tag_name = parsed.get("tagName")
    return {
        "status": "found",
        "database_id": db_id
        if isinstance(db_id, int) and not isinstance(db_id, bool)
        else None,
        "is_draft": is_draft if isinstance(is_draft, bool) else None,
        "tag_name": tag_name if isinstance(tag_name, str) else None,
    }


def diagnose_missing_post_create_draft(
    *,
    root: pathlib.Path,
    repo: str,
    tag: str,
    attempts: int,
    elapsed_seconds: float,
    create_stdout: str,
    last_releases: list[dict[str, Any]],
) -> str:
    total_visible = len(last_releases)
    drafts = [rel for rel in last_releases if rel.get("draft") is True]
    draft_sample = [
        f"id={format_diagnostic_id(rel.get('id'))} "
        f"tag={format_diagnostic_tag(rel.get('tag_name'))}"
        for rel in drafts[:5]
    ]
    create_summary = summarize_create_output(create_stdout)
    view = probe_release_view_diagnostic(root, tag)

    if (
        view["status"] == "found"
        and view.get("is_draft") is True
        and view.get("tag_name") == tag
    ):
        diagnosis = "EVENTUAL_CONSISTENCY_LAG"
        db_id_str = format_diagnostic_id(view.get("database_id"))
        summary = (
            f"draft exists via 'gh release view' "
            f"(databaseId={db_id_str}, isDraft=true) "
            f"but REST /releases did not list {tag!r} after {attempts} attempt(s) "
            f"over {elapsed_seconds:.2f}s"
        )
        next_step = (
            f"wait for REST visibility and confirm 'gh api --hostname {EXPECTED_HOST} "
            f"repos/{repo}/releases' lists exactly one draft for {tag!r} "
            f"(matching databaseId={db_id_str}) before re-running 'stage'; "
            "re-running 'stage' while REST still lags would create a duplicate draft"
        )
    elif view["status"] == "found" and view.get("is_draft") is False:
        diagnosis = "UNEXPECTED_PUBLISHED_RELEASE"
        db_id_str = format_diagnostic_id(view.get("database_id"))
        summary = (
            f"'gh release view' reports a published (non-draft) release for {tag!r} "
            f"(databaseId={db_id_str})"
        )
        next_step = (
            "inspect remote releases manually; never re-stage a published release"
        )
    elif view["status"] == "found":
        diagnosis = "RELEASE_VIEW_MISMATCH"
        safe_tag = format_diagnostic_tag(view.get("tag_name"))
        summary = (
            f"'gh release view' returned an unexpected release object for {tag!r} "
            f"(tagName={safe_tag}, isDraft={format_diagnostic_bool(view.get('is_draft'))}, "
            f"databaseId={format_diagnostic_id(view.get('database_id'))})"
        )
        next_step = "inspect remote releases manually before retrying"
    elif create_stdout:
        diagnosis = "DRAFT_NOT_VISIBLE"
        summary = (
            f"'gh release create --draft' exited 0 with non-empty output "
            f"but neither REST /releases (after {attempts} attempt(s) over {elapsed_seconds:.2f}s) "
            f"nor 'gh release view' ({view['status']}) located a draft for {tag!r}"
        )
        next_step = (
            f"check 'gh api --hostname {EXPECTED_HOST} repos/{repo}/releases' and "
            f"'gh release list --repo {EXPECTED_REPO_QUALIFIED}' for eventual consistency, "
            "concurrent deletion, or token visibility before retrying so you do not create a duplicate draft"
        )
    else:
        diagnosis = "MISSING_DRAFT"
        summary = (
            f"'gh release create --draft' exited 0 with empty output and neither REST /releases "
            f"(after {attempts} attempt(s) over {elapsed_seconds:.2f}s) "
            f"nor 'gh release view' ({view['status']}) located a draft for {tag!r}"
        )
        next_step = (
            f"inspect remote releases manually via 'gh api --hostname {EXPECTED_HOST} "
            f"repos/{repo}/releases' before retrying"
        )

    if view["status"] == "found":
        safe_view_tag = format_diagnostic_tag(view.get("tag_name"))
        view_summary = (
            f"found (databaseId={format_diagnostic_id(view.get('database_id'))}, "
            f"isDraft={format_diagnostic_bool(view.get('is_draft'))}, "
            f"tagName={safe_view_tag})"
        )
    else:
        view_summary = f"{view['status']} ({view.get('reason', '')})"

    lines = [
        f"expected exactly 1 draft release after create for {tag}, found 0 after {attempts} attempt(s) ({elapsed_seconds:.2f}s)",
        f"doctor: diagnosis={diagnosis}",
        f"doctor: summary={summary}",
        f"doctor: rest_releases_visible={total_visible} (drafts={len(drafts)}, sample={draft_sample})",
        f"doctor: create_output={create_summary}",
        f"doctor: release_view={view_summary}",
        f"doctor: next={next_step}",
    ]
    return "\n".join(lines)


def wait_for_post_create_draft(
    *,
    root: pathlib.Path,
    repo: str,
    tag: str,
    attempts: int,
    backoff_ms: int,
    create_stdout: str,
) -> tuple[dict[str, Any], int]:
    """Bounded readback retry after gh release create --draft.

    Retries only when REST /releases returns 0 matching releases (GitHub
    eventual consistency). Fails closed immediately on duplicates (>1) or
    API errors. Emits doctor-style diagnostics if retries exhaust with 0 matches.
    """
    started = time.monotonic()
    last_releases: list[dict[str, Any]] = []
    for attempt in range(1, attempts + 1):
        last_releases = list_remote_releases(root, repo)
        matches = [rel for rel in last_releases if rel.get("tag_name") == tag]
        if len(matches) == 1:
            return matches[0], attempt
        if len(matches) > 1:
            found_summary = [
                f"id={format_diagnostic_id(rel.get('id'))} "
                f"draft={format_diagnostic_bool(rel.get('draft'))}"
                for rel in matches
            ]
            raise CeremonyError(
                "STAGE_FAILED",
                f"expected exactly 1 draft release after create for {tag}, "
                f"found {len(matches)} ({', '.join(found_summary)}); "
                "explicit manual cleanup required before retrying",
            )
        if attempt < attempts:
            delay_ms = min(
                backoff_ms * (2 ** (attempt - 1)), POST_CREATE_READBACK_MAX_SLEEP_MS
            )
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)

    elapsed = time.monotonic() - started
    diag = diagnose_missing_post_create_draft(
        root=root,
        repo=repo,
        tag=tag,
        attempts=attempts,
        elapsed_seconds=elapsed,
        create_stdout=create_stdout,
        last_releases=last_releases,
    )
    raise CeremonyError("STAGE_FAILED", diag)


def validate_intent(latest: bool, prerelease: bool) -> None:
    if latest and prerelease:
        raise CeremonyError(
            "REFUSED",
            "invalid release intent: --latest=true and --prerelease=true cannot both be true",
        )


def check_notes_and_zero_assets(
    rel: dict[str, Any],
    *,
    expected_tag: str,
    expected_notes_sha256: str,
    expected_prerelease: bool,
    context_label: str,
    outcome_on_fail: str,
) -> None:
    if rel.get("tag_name") != expected_tag:
        raise CeremonyError(
            outcome_on_fail,
            f"{context_label}: tag_name mismatch (want {expected_tag!r}, got {rel.get('tag_name')!r})",
        )
    assets = rel.get("assets")
    if not isinstance(assets, list) or len(assets) != 0:
        names = [a.get("name") for a in assets] if isinstance(assets, list) else assets
        raise CeremonyError(
            outcome_on_fail,
            f"{context_label}: tag-only release must have zero attached assets (found {names!r})",
        )
    body = rel.get("body")
    if not isinstance(body, str):
        raise CeremonyError(
            outcome_on_fail, f"{context_label}: release body missing or non-string"
        )
    body_sha = sha256_bytes(body.encode("utf-8"))
    if body_sha != expected_notes_sha256:
        raise CeremonyError(
            outcome_on_fail,
            f"{context_label}: release notes digest mismatch (want {expected_notes_sha256}, got {body_sha})",
        )
    if rel.get("prerelease") is not expected_prerelease:
        raise CeremonyError(
            outcome_on_fail,
            f"{context_label}: prerelease mismatch (want {expected_prerelease}, got {rel.get('prerelease')!r})",
        )


def cmd_stage(args: argparse.Namespace) -> int:
    check_environment()
    validate_intent(args.latest, args.prerelease)
    if args.repo != EXPECTED_REPO:
        raise CeremonyError(
            "REFUSED",
            f"unsupported repository {args.repo!r}; expected {EXPECTED_REPO!r}",
        )
    env_tag = os.environ.get("THREELEAPS_CRUCIBLE_RELEASE_TAG", "")
    if env_tag and env_tag != args.tag:
        raise CeremonyError(
            "REFUSED",
            f"--tag {args.tag!r} does not match THREELEAPS_CRUCIBLE_RELEASE_TAG {env_tag!r}",
        )

    root = repo_root(pathlib.Path.cwd())
    record_path = pathlib.Path(args.record)
    dir_fd, record_name, walked_parent = open_external_record_parent(record_path, root)
    try:
        try:
            os.lstat(record_name, dir_fd=dir_fd)
            raise CeremonyError(
                "REFUSED",
                f"verification record already exists (never overwrite baseline): {walked_parent / record_name}",
            )
        except FileNotFoundError:
            pass

        with LocalLock(root, EXPECTED_HOST, args.repo, args.tag):
            tag_object_sha, commit_sha = verify_local_tag(root, args.tag)
            _decl, decl_blob_sha, decl_sha256, notes_rel = load_and_validate_definition(
                root, commit_sha, args.repo, args.tag
            )
            notes_text, notes_sha256 = read_tagged_notes(root, commit_sha, notes_rel)
            verify_remote_tag(root, args.repo, args.tag, tag_object_sha, commit_sha)

            matches = find_remote_releases_for_tag(root, args.repo, args.tag)
            if len(matches) > 1:
                raise CeremonyError(
                    "REFUSED",
                    f"multiple remote releases found for tag {args.tag}; explicit recovery required",
                )

            readback_attempts = 1
            if len(matches) == 1:
                existing = matches[0]
                if existing.get("draft") is not True:
                    raise CeremonyError(
                        "REFUSED",
                        f"release {args.tag} (id={existing.get('id')}) is already published; never re-stage",
                    )
                check_notes_and_zero_assets(
                    existing,
                    expected_tag=args.tag,
                    expected_notes_sha256=notes_sha256,
                    expected_prerelease=args.prerelease,
                    context_label="existing draft resume",
                    outcome_on_fail="REFUSED",
                )
                if existing.get("name") != args.tag:
                    raise CeremonyError(
                        "REFUSED",
                        f"existing draft name mismatch (want {args.tag!r}, got {existing.get('name')!r})",
                    )
                release_id = existing.get("id")
            else:
                with tempfile.NamedTemporaryFile(
                    mode="wb", prefix="crucible-notes-", suffix=".md", delete=False
                ) as tmp:
                    tmp.write(notes_text.encode("utf-8"))
                    notes_tmp = pathlib.Path(tmp.name)
                try:
                    create_cmd = [
                        "gh",
                        "release",
                        "create",
                        args.tag,
                        "--repo",
                        EXPECTED_REPO_QUALIFIED,
                        "--draft",
                        "--verify-tag",
                        "--title",
                        args.tag,
                        "--notes-file",
                        str(notes_tmp),
                    ]
                    if args.prerelease:
                        create_cmd.append("--prerelease")
                    create_res = run_cmd(create_cmd, cwd=root)
                    if create_res.returncode != 0:
                        raise CeremonyError(
                            "STAGE_FAILED",
                            f"gh release create --draft failed: {create_res.stderr.strip() or create_res.stdout.strip()}",
                        )
                    create_stdout = create_res.stdout.strip()
                finally:
                    notes_tmp.unlink(missing_ok=True)

                created_rel, readback_attempts = wait_for_post_create_draft(
                    root=root,
                    repo=args.repo,
                    tag=args.tag,
                    attempts=args.readback_attempts,
                    backoff_ms=args.readback_backoff_ms,
                    create_stdout=create_stdout,
                )
                release_id = created_rel.get("id")

            if not isinstance(release_id, int):
                raise CeremonyError(
                    "STAGE_FAILED", f"missing stable integer release id: {release_id!r}"
                )

            draft_obj = gh_api_json(root, f"repos/{args.repo}/releases/{release_id}")
            if draft_obj.get("draft") is not True:
                raise CeremonyError(
                    "STAGE_FAILED",
                    f"expected draft=true on readback for id={release_id}, got {draft_obj.get('draft')!r}",
                )
            check_notes_and_zero_assets(
                draft_obj,
                expected_tag=args.tag,
                expected_notes_sha256=notes_sha256,
                expected_prerelease=args.prerelease,
                context_label="draft readback",
                outcome_on_fail="STAGE_FAILED",
            )
            verify_remote_tag(root, args.repo, args.tag, tag_object_sha, commit_sha)

            record = {
                "schema_version": "1",
                "profile": "PDR-0010",
                "mode": "tag-only",
                "host": EXPECTED_HOST,
                "repository": args.repo,
                "tag": args.tag,
                "tag_object_sha": tag_object_sha,
                "commit_sha": commit_sha,
                "declaration_path": DEFINITION_PATH,
                "declaration_blob_sha": decl_blob_sha,
                "declaration_sha256": decl_sha256,
                "release_id": release_id,
                "notes_path": notes_rel,
                "notes_sha256": notes_sha256,
                "assets": [],
                "intent": {
                    "latest": args.latest,
                    "prerelease": args.prerelease,
                },
                "pre_publish_verified_at": utc_now(),
            }
            write_json_exclusive_fd(
                dir_fd, record_name, record, walked_parent / record_name
            )
    finally:
        os.close(dir_fd)

    print("OUTCOME: STAGED_UNPUBLISHED")
    print(f"tag: {args.tag} (object {tag_object_sha} -> commit {commit_sha})")
    print(f"release_id: {release_id} (draft=true, assets=0)")
    if readback_attempts > 1:
        print(
            f"readback_attempts: {readback_attempts} (resolved after eventual-consistency retry)"
        )
    print(f"record: {walked_parent / record_name}")
    print(
        "next: run 'publish' with the exact same --record, --latest, and --prerelease arguments"
    )
    return 0


def validate_record_matches_args(
    record: dict[str, Any],
    *,
    repo: str,
    tag: str,
    latest: bool,
    prerelease: bool,
) -> None:
    if record.get("schema_version") != "1":
        raise CeremonyError(
            "REFUSED",
            f"unsupported record schema_version: {record.get('schema_version')!r}",
        )
    if record.get("profile") != "PDR-0010" or record.get("mode") != "tag-only":
        raise CeremonyError(
            "REFUSED", "verification record is not a tag-only PDR-0010 record"
        )
    if record.get("host") != EXPECTED_HOST:
        raise CeremonyError(
            "REFUSED",
            f"record host {record.get('host')!r} does not match {EXPECTED_HOST!r}",
        )
    if record.get("repository") != repo or record.get("repository") != EXPECTED_REPO:
        raise CeremonyError(
            "REFUSED",
            f"record repository {record.get('repository')!r} does not match {repo!r}",
        )
    if record.get("tag") != tag:
        raise CeremonyError(
            "REFUSED",
            f"record tag {record.get('tag')!r} does not match --tag {tag!r}",
        )
    if record.get("assets") != []:
        raise CeremonyError("REFUSED", "record assets must be [] for tag-only ceremony")
    if not isinstance(record.get("release_id"), int):
        raise CeremonyError("REFUSED", "record missing integer release_id")
    if not isinstance(record.get("tag_object_sha"), str) or not SHA1_RE.match(
        record["tag_object_sha"]
    ):
        raise CeremonyError("REFUSED", "record missing valid tag_object_sha")
    if not isinstance(record.get("commit_sha"), str) or not SHA1_RE.match(
        record["commit_sha"]
    ):
        raise CeremonyError("REFUSED", "record missing valid commit_sha")
    if record.get("declaration_path") != DEFINITION_PATH:
        raise CeremonyError(
            "REFUSED",
            f"record declaration_path {record.get('declaration_path')!r} does not match {DEFINITION_PATH!r}",
        )
    if not isinstance(record.get("declaration_blob_sha"), str) or not SHA1_RE.match(
        record["declaration_blob_sha"]
    ):
        raise CeremonyError("REFUSED", "record missing valid declaration_blob_sha")
    if (
        not isinstance(record.get("declaration_sha256"), str)
        or len(record["declaration_sha256"]) != 64
    ):
        raise CeremonyError("REFUSED", "record missing valid declaration_sha256")
    if not isinstance(record.get("notes_path"), str) or not record["notes_path"]:
        raise CeremonyError("REFUSED", "record missing valid notes_path")
    if (
        not isinstance(record.get("notes_sha256"), str)
        or len(record["notes_sha256"]) != 64
    ):
        raise CeremonyError("REFUSED", "record missing valid notes_sha256")
    intent = record.get("intent")
    if not isinstance(intent, dict):
        raise CeremonyError("REFUSED", "record missing intent object")
    if intent.get("latest") is not latest or intent.get("prerelease") is not prerelease:
        raise CeremonyError(
            "REFUSED",
            f"intent mismatch: record={intent!r}, args={{'latest': {latest}, 'prerelease': {prerelease}}}",
        )


def verify_record_commit_binding(root: pathlib.Path, record: dict[str, Any]) -> None:
    """Re-verify baseline declaration and tagged notes against the recorded commit."""
    commit_sha = record["commit_sha"]
    repo = record["repository"]
    tag = record["tag"]
    _decl, blob_sha, decl_sha256, notes_rel = load_and_validate_definition(
        root, commit_sha, repo, tag
    )
    if (
        blob_sha != record["declaration_blob_sha"]
        or decl_sha256 != record["declaration_sha256"]
    ):
        raise CeremonyError(
            "REFUSED",
            f"record declaration binding does not match commit {commit_sha} "
            f"(blob {record['declaration_blob_sha']} vs {blob_sha}, sha256 {record['declaration_sha256']} vs {decl_sha256})",
        )
    if notes_rel != record["notes_path"]:
        raise CeremonyError(
            "REFUSED",
            f"record notes_path {record['notes_path']!r} does not match committed template path {notes_rel!r}",
        )
    _notes_text, notes_sha256 = read_tagged_notes(root, commit_sha, notes_rel)
    if notes_sha256 != record["notes_sha256"]:
        raise CeremonyError(
            "REFUSED",
            f"record notes_sha256 {record['notes_sha256']} does not match committed {notes_rel} ({notes_sha256})",
        )


def classify_release_object(obj: Any, expected_id: int) -> tuple[str, str | None]:
    """Validate release readback shape, exact ID, and boolean draft state.

    Returns (state, error_reason) where state is 'draft', 'published', or 'unknown'.
    """
    if not isinstance(obj, dict):
        return (
            "unknown",
            f"release readback is not a JSON object (got {type(obj).__name__})",
        )
    if obj.get("id") != expected_id:
        return (
            "unknown",
            f"release readback id mismatch (want {expected_id}, got {obj.get('id')!r})",
        )
    draft_val = obj.get("draft")
    if draft_val is True:
        return "draft", None
    if draft_val is False:
        return "published", None
    return "unknown", f"release readback draft field is not boolean (got {draft_val!r})"


def verify_attestation_statement(
    raw_json: str,
    *,
    repo: str,
    tag: str,
    release_id: int,
    tag_object_sha: str,
) -> list[str]:
    """Validate gh release verify --format json statement against baseline."""
    errs: list[str] = []
    try:
        doc = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return [f"attestation: invalid JSON output from gh release verify: {exc}"]
    if not isinstance(doc, dict):
        return ["attestation: gh release verify output is not a JSON object"]

    vr = doc.get("verificationResult")
    stmt = vr.get("statement") if isinstance(vr, dict) else None
    if not isinstance(stmt, dict):
        return [
            "attestation: missing verificationResult.statement in gh release verify output"
        ]

    expected_purl = f"pkg:github/{repo}@{tag}"
    pred_type = stmt.get("predicateType")
    if pred_type != "https://in-toto.io/attestation/release/v0.2":
        errs.append(f"attestation: unexpected predicateType {pred_type!r}")

    pred = stmt.get("predicate")
    if not isinstance(pred, dict):
        errs.append("attestation: missing statement.predicate object")
    else:
        if pred.get("repository") != repo:
            errs.append(
                f"attestation: predicate.repository mismatch (want {repo!r}, got {pred.get('repository')!r})"
            )
        if pred.get("tag") != tag:
            errs.append(
                f"attestation: predicate.tag mismatch (want {tag!r}, got {pred.get('tag')!r})"
            )
        if pred.get("purl") != expected_purl:
            errs.append(
                f"attestation: predicate.purl mismatch (want {expected_purl!r}, got {pred.get('purl')!r})"
            )
        if str(pred.get("databaseId", "")) != str(release_id):
            errs.append(
                f"attestation: predicate.databaseId mismatch (want {str(release_id)!r}, got {pred.get('databaseId')!r})"
            )

    subjects = stmt.get("subject")
    if not isinstance(subjects, list) or len(subjects) != 1:
        errs.append(
            f"attestation: tag-only release must have exactly 1 release subject and 0 asset subjects (got {len(subjects) if isinstance(subjects, list) else type(subjects).__name__})"
        )
    else:
        subj = subjects[0]
        if not isinstance(subj, dict):
            errs.append("attestation: statement.subject[0] is not an object")
        else:
            if "name" in subj:
                errs.append(
                    f"attestation: unexpected asset subject name {subj.get('name')!r} in tag-only release"
                )
            if subj.get("uri") != expected_purl:
                errs.append(
                    f"attestation: subject.uri mismatch (want {expected_purl!r}, got {subj.get('uri')!r})"
                )
            digest = subj.get("digest")
            sha1 = digest.get("sha1") if isinstance(digest, dict) else None
            if sha1 != tag_object_sha:
                errs.append(
                    f"attestation: subject.digest.sha1 mismatch (want {tag_object_sha!r}, got {sha1!r})"
                )
    return errs


def verify_published_state(
    root: pathlib.Path,
    record: dict[str, Any],
    dir_fd: int,
    record_name: str,
    walked_parent: pathlib.Path,
) -> tuple[str, list[str], pathlib.Path | None]:
    repo = record["repository"]
    tag = record["tag"]
    release_id = record["release_id"]
    tag_object_sha = record["tag_object_sha"]
    commit_sha = record["commit_sha"]
    notes_sha256 = record["notes_sha256"]
    want_latest = record["intent"]["latest"]
    want_prerelease = record["intent"]["prerelease"]

    failures: list[str] = []
    published_state = "unknown"  # "published" | "draft" | "unknown"
    obs: dict[str, Any] = {
        "schema_version": "1",
        "profile": "PDR-0010",
        "host": EXPECTED_HOST,
        "repository": repo,
        "tag": tag,
        "release_id": release_id,
        "baseline_record": str(walked_parent / record_name),
        "verified_at": utc_now(),
        "checks": {},
    }

    # 1. Remote tag still resolves to verified annotated tag object and commit.
    try:
        verify_remote_tag(root, repo, tag, tag_object_sha, commit_sha)
        obs["checks"]["remote_tag"] = "pass"
    except CeremonyError as exc:
        failures.append(f"remote_tag: {exc.message}")
        obs["checks"]["remote_tag"] = f"fail: {exc.message}"

    # 2. Published release object by ID and by tag.
    try:
        rel_by_id = gh_api_json(root, f"repos/{repo}/releases/{release_id}")
        published_state, state_err = classify_release_object(rel_by_id, release_id)
        if state_err is not None:
            failures.append(f"release_object: {state_err}")
            obs["checks"]["release_object"] = f"fail: {state_err}"
        else:
            if published_state == "draft":
                failures.append("draft: expected false, got True")
            elif published_state == "published":
                rel_by_tag = gh_api_json(root, f"repos/{repo}/releases/tags/{tag}")
                if (
                    not isinstance(rel_by_tag, dict)
                    or rel_by_tag.get("id") != release_id
                ):
                    got_id = (
                        rel_by_tag.get("id")
                        if isinstance(rel_by_tag, dict)
                        else type(rel_by_tag).__name__
                    )
                    failures.append(
                        f"release_id: releases/tags/{tag} returned id={got_id!r}, expected {release_id}"
                    )
            if rel_by_id.get("immutable") is not True:
                failures.append(
                    f"immutable: expected true from release object, got {rel_by_id.get('immutable')!r}"
                )
            try:
                check_notes_and_zero_assets(
                    rel_by_id,
                    expected_tag=tag,
                    expected_notes_sha256=notes_sha256,
                    expected_prerelease=want_prerelease,
                    context_label="post-publish",
                    outcome_on_fail="PUBLISHED_VERIFICATION_FAILED",
                )
            except CeremonyError as exc:
                failures.append(exc.message)
            obs["checks"]["release_object"] = {
                "id": rel_by_id.get("id"),
                "draft": rel_by_id.get("draft"),
                "immutable": rel_by_id.get("immutable"),
                "prerelease": rel_by_id.get("prerelease"),
                "asset_count": len(rel_by_id.get("assets", []))
                if isinstance(rel_by_id.get("assets"), list)
                else None,
            }
    except CeremonyError as exc:
        failures.append(f"release_object: {exc.message}")
        obs["checks"]["release_object"] = f"fail: {exc.message}"

    # 3. Latest flag observation (strictly fail-closed on unreadable/malformed responses).
    latest_status, latest_obj, latest_err = gh_api_latest_status(root, repo)
    if latest_obj is not None:
        latest_tag = latest_obj.get("tag_name")
        if not isinstance(latest_tag, str) or not latest_tag:
            failures.append(
                "latest: releases/latest response missing valid string tag_name"
            )
            obs["checks"]["latest_tag"] = "malformed"
        else:
            if want_latest and latest_tag != tag:
                failures.append(
                    f"latest: expected releases/latest={tag!r}, got {latest_tag!r}"
                )
            elif not want_latest and latest_tag == tag:
                failures.append(
                    f"latest: expected releases/latest!={tag!r}, but it points to {tag!r}"
                )
            obs["checks"]["latest_tag"] = latest_tag
    elif latest_status == 404 and not want_latest:
        obs["checks"]["latest_tag"] = "none (HTTP 404)"
    else:
        failures.append(f"latest: {latest_err}")
        obs["checks"]["latest_tag"] = f"fail: {latest_err}"

    # 4. Forge release attestation verification (statement checked against baseline; zero asset subjects).
    ver_res = run_cmd(
        [
            "gh",
            "release",
            "verify",
            tag,
            "--repo",
            EXPECTED_REPO_QUALIFIED,
            "--format",
            "json",
        ],
        cwd=root,
    )
    if ver_res.returncode != 0:
        failures.append(
            f"attestation: gh release verify failed (rc={ver_res.returncode}): "
            f"{ver_res.stderr.strip() or ver_res.stdout.strip()}"
        )
        obs["checks"]["attestation"] = "fail"
    else:
        stmt_errs = verify_attestation_statement(
            ver_res.stdout,
            repo=repo,
            tag=tag,
            release_id=release_id,
            tag_object_sha=tag_object_sha,
        )
        if stmt_errs:
            failures.extend(stmt_errs)
            obs["checks"]["attestation"] = f"fail: {'; '.join(stmt_errs)}"
        else:
            obs["checks"]["attestation"] = "pass"

    if published_state == "draft":
        outcome = "PUBLICATION_FAILED"
    elif published_state != "published":
        outcome = "PUBLICATION_UNRESOLVED"
    elif not failures:
        outcome = "PUBLISHED_VERIFIED"
    else:
        outcome = "PUBLISHED_VERIFICATION_FAILED"

    obs["failures"] = failures
    obs["outcome"] = outcome

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    obs_name = f"{record_name}.post-{stamp}.json"
    obs_path: pathlib.Path | None = walked_parent / obs_name
    try:
        write_json_exclusive_fd(dir_fd, obs_name, obs, obs_path)
    except CeremonyError as exc:
        failures.append(f"observation_persistence: {exc.message}")
        obs_path = None
        if outcome == "PUBLISHED_VERIFIED":
            outcome = "PUBLISHED_VERIFICATION_FAILED"
    return outcome, failures, obs_path


def cmd_publish(args: argparse.Namespace) -> int:
    check_environment()
    validate_intent(args.latest, args.prerelease)
    if args.repo != EXPECTED_REPO:
        raise CeremonyError(
            "REFUSED",
            f"unsupported repository {args.repo!r}; expected {EXPECTED_REPO!r}",
        )
    env_tag = os.environ.get("THREELEAPS_CRUCIBLE_RELEASE_TAG", "")
    if env_tag and env_tag != args.tag:
        raise CeremonyError(
            "REFUSED",
            f"--tag {args.tag!r} does not match THREELEAPS_CRUCIBLE_RELEASE_TAG {env_tag!r}",
        )

    root = repo_root(pathlib.Path.cwd())
    record_path = pathlib.Path(args.record)
    dir_fd, record_name, walked_parent = open_external_record_parent(record_path, root)
    try:
        with LocalLock(root, EXPECTED_HOST, args.repo, args.tag):
            record = read_json_nofollow_fd(
                dir_fd, record_name, walked_parent / record_name
            )
            validate_record_matches_args(
                record,
                repo=args.repo,
                tag=args.tag,
                latest=args.latest,
                prerelease=args.prerelease,
            )
            verify_record_commit_binding(root, record)

            verify_remote_tag(
                root,
                args.repo,
                args.tag,
                record["tag_object_sha"],
                record["commit_sha"],
            )

            # Confirm no competing release exists for this tag before mutating.
            matches = find_remote_releases_for_tag(root, args.repo, args.tag)
            if len(matches) != 1 or matches[0].get("id") != record["release_id"]:
                found_ids = [m.get("id") for m in matches]
                raise CeremonyError(
                    "PRE_PUBLISH_MISMATCH",
                    f"expected sole release id={record['release_id']} for {args.tag}, found {found_ids!r}",
                )

            rel = gh_api_json(
                root, f"repos/{args.repo}/releases/{record['release_id']}"
            )
            pre_state, pre_err = classify_release_object(rel, record["release_id"])
            if pre_state == "unknown":
                raise CeremonyError(
                    "PUBLICATION_UNRESOLVED",
                    f"pre-publish release readback inconclusive: {pre_err}",
                )
            if pre_state == "draft":
                check_notes_and_zero_assets(
                    rel,
                    expected_tag=args.tag,
                    expected_notes_sha256=record["notes_sha256"],
                    expected_prerelease=args.prerelease,
                    context_label="pre-publish recheck",
                    outcome_on_fail="PRE_PUBLISH_MISMATCH",
                )
                patch_body = {
                    "draft": False,
                    "prerelease": args.prerelease,
                    "make_latest": "true" if args.latest else "false",
                }
                try:
                    gh_api_json(
                        root,
                        f"repos/{args.repo}/releases/{record['release_id']}",
                        method="PATCH",
                        stdin_json=patch_body,
                    )
                except CeremonyError as patch_exc:
                    # Re-read actual state before deciding outcome (PDR-0010 §3).
                    try:
                        after = gh_api_json(
                            root, f"repos/{args.repo}/releases/{record['release_id']}"
                        )
                    except CeremonyError as read_exc:
                        raise CeremonyError(
                            "PUBLICATION_UNRESOLVED",
                            f"publish request failed ({patch_exc.message}) and follow-up state read also failed ({read_exc.message}); "
                            "inspect remote release state manually before retrying",
                        ) from read_exc
                    after_state, after_err = classify_release_object(
                        after, record["release_id"]
                    )
                    if after_state == "draft":
                        raise CeremonyError(
                            "PUBLICATION_FAILED",
                            f"publish PATCH failed and release remains draft: {patch_exc.message}",
                        ) from patch_exc
                    if after_state != "published":
                        raise CeremonyError(
                            "PUBLICATION_UNRESOLVED",
                            f"publish PATCH failed ({patch_exc.message}) and follow-up readback was inconclusive ({after_err})",
                        ) from patch_exc

            outcome, failures, obs_path = verify_published_state(
                root, record, dir_fd, record_name, walked_parent
            )
            if outcome != "PUBLISHED_VERIFIED":
                print(f"OUTCOME: {outcome}", file=sys.stderr)
                print(
                    f"observation: {obs_path or 'FAILED_TO_PERSIST'}", file=sys.stderr
                )
                for item in failures:
                    print(f"  - {item}", file=sys.stderr)
                return 1
    finally:
        os.close(dir_fd)

    print("OUTCOME: PUBLISHED_VERIFIED")
    print(
        f"tag: {args.tag} (release_id={record['release_id']}, immutable=true, assets=0)"
    )
    print(f"baseline_record: {walked_parent / record_name}")
    print(f"observation: {obs_path}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    check_environment()
    validate_intent(args.latest, args.prerelease)
    if args.repo != EXPECTED_REPO:
        raise CeremonyError(
            "REFUSED",
            f"unsupported repository {args.repo!r}; expected {EXPECTED_REPO!r}",
        )
    root = repo_root(pathlib.Path.cwd())
    record_path = pathlib.Path(args.record)
    dir_fd, record_name, walked_parent = open_external_record_parent(record_path, root)
    try:
        record = read_json_nofollow_fd(dir_fd, record_name, walked_parent / record_name)
        validate_record_matches_args(
            record,
            repo=args.repo,
            tag=args.tag,
            latest=args.latest,
            prerelease=args.prerelease,
        )
        verify_record_commit_binding(root, record)
        outcome, failures, obs_path = verify_published_state(
            root, record, dir_fd, record_name, walked_parent
        )
        if outcome != "PUBLISHED_VERIFIED":
            print(f"OUTCOME: {outcome}", file=sys.stderr)
            print(f"observation: {obs_path or 'FAILED_TO_PERSIST'}", file=sys.stderr)
            for item in failures:
                print(f"  - {item}", file=sys.stderr)
            return 1
    finally:
        os.close(dir_fd)

    print("OUTCOME: PUBLISHED_VERIFIED")
    print(
        f"tag: {args.tag} (release_id={record['release_id']}, immutable=true, assets=0)"
    )
    print(f"baseline_record: {walked_parent / record_name}")
    print(f"observation: {obs_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Tag-only PDR-0010 release publication ceremony for 3leaps/crucible",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("stage", "publish", "verify"):
        p = sub.add_parser(name)
        p.add_argument(
            "--repo", required=True, help="Explicit owner/repo (3leaps/crucible)"
        )
        p.add_argument(
            "--tag", required=True, help="Explicit release tag (vMAJOR.MINOR.PATCH)"
        )
        p.add_argument(
            "--record",
            required=True,
            help="Absolute path outside checkout for the pre-publication verification record",
        )
        p.add_argument(
            "--latest",
            required=True,
            type=parse_bool_flag,
            help="Explicit boolean latest intent (true|false)",
        )
        p.add_argument(
            "--prerelease",
            required=True,
            type=parse_bool_flag,
            help="Explicit boolean prerelease intent (true|false)",
        )
        if name == "stage":
            p.add_argument(
                "--readback-attempts",
                default=POST_CREATE_READBACK_DEFAULT_ATTEMPTS,
                type=make_bounded_int_parser(
                    POST_CREATE_READBACK_MIN_ATTEMPTS,
                    POST_CREATE_READBACK_MAX_ATTEMPTS,
                    "--readback-attempts",
                ),
                help=(
                    "Bounded post-create REST /releases readback attempts "
                    f"({POST_CREATE_READBACK_MIN_ATTEMPTS}-{POST_CREATE_READBACK_MAX_ATTEMPTS}, "
                    f"default {POST_CREATE_READBACK_DEFAULT_ATTEMPTS})"
                ),
            )
            p.add_argument(
                "--readback-backoff-ms",
                default=POST_CREATE_READBACK_DEFAULT_BACKOFF_MS,
                type=make_bounded_int_parser(
                    POST_CREATE_READBACK_MIN_BACKOFF_MS,
                    POST_CREATE_READBACK_MAX_BACKOFF_MS,
                    "--readback-backoff-ms",
                ),
                help=(
                    "Initial exponential backoff in milliseconds between post-create readback retries "
                    f"({POST_CREATE_READBACK_MIN_BACKOFF_MS}-{POST_CREATE_READBACK_MAX_BACKOFF_MS}, "
                    f"default {POST_CREATE_READBACK_DEFAULT_BACKOFF_MS})"
                ),
            )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "stage":
            return cmd_stage(args)
        if args.command == "publish":
            return cmd_publish(args)
        if args.command == "verify":
            return cmd_verify(args)
        raise CeremonyError("REFUSED", f"unknown command: {args.command}")
    except CeremonyError as exc:
        print(f"OUTCOME: {exc.outcome}", file=sys.stderr)
        print(f"error: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

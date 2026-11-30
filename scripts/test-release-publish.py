#!/usr/bin/env python3
"""Offline EPR-0002 positive and negative controls for scripts/release-publish.py."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
PUBLISH_SCRIPT = REPO_ROOT / "scripts" / "release-publish.py"
COMMITTED_DEF = REPO_ROOT / "config" / "release" / "release-definition.json"

FAKE_GH = r"""#!/usr/bin/env python3
import json
import os
import pathlib
import sys

state_path = pathlib.Path(os.environ["FAKE_GH_STATE"])
state = json.loads(state_path.read_text(encoding="utf-8"))
args = sys.argv[1:]

def save():
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

if args[:1] == ["api"]:
    method = "GET"
    include_headers = False
    has_input = False
    hostname = None
    i = 1
    endpoint = None
    while i < len(args):
        a = args[i]
        if a in ("--paginate", "--slurp"):
            i += 1
        elif a == "-i":
            include_headers = True
            i += 1
        elif a == "--hostname":
            hostname = args[i + 1]
            i += 2
        elif a == "--method":
            method = args[i + 1]
            i += 2
        elif a == "--input":
            has_input = True
            i += 2
        else:
            endpoint = a
            i += 1
    if hostname != "github.com":
        sys.stderr.write(f"expected --hostname github.com, got {hostname!r}\n")
        sys.exit(2)
    if endpoint.startswith("repos/3leaps/crucible/git/ref/tags/"):
        tag = endpoint.rsplit("/", 1)[-1]
        print(json.dumps(state["tag_refs"][tag]))
        sys.exit(0)
    if endpoint.startswith("repos/3leaps/crucible/git/tags/"):
        sha = endpoint.rsplit("/", 1)[-1]
        print(json.dumps(state["tag_objects"][sha]))
        sys.exit(0)
    if endpoint.startswith("repos/3leaps/crucible/releases?"):
        state["list_releases_calls"] = state.get("list_releases_calls", 0) + 1
        call_num = state["list_releases_calls"]
        raw_override_map = state.get("list_releases_raw_by_call", {})
        if str(call_num) in raw_override_map:
            save()
            print(raw_override_map[str(call_num)])
            sys.exit(0)
        releases = state["releases"]
        created_id = state.get("created_draft_id")
        hide_left = state.get("hide_created_draft_reads", 0)
        if created_id is not None and hide_left > 0:
            state["hide_created_draft_reads"] = hide_left - 1
            releases = [r for r in releases if r.get("id") != created_id]
        save()
        print(json.dumps([releases]))
        sys.exit(0)
    if endpoint == "repos/3leaps/crucible/releases/latest":
        mode = state.get("latest_mode", "ok")
        if mode == "http500":
            if include_headers:
                print("HTTP/2.0 500 Internal Server Error\r\n\r\n{\"message\":\"boom\"}")
            sys.stderr.write("HTTP 500\n")
            sys.exit(1)
        if mode == "badjson":
            if include_headers:
                print("HTTP/2.0 200 OK\r\n\r\nnot-json")
            else:
                print("not-json")
            sys.exit(0)
        if mode == "missing_tag":
            if include_headers:
                print("HTTP/2.0 200 OK\r\n\r\n{}")
            else:
                print("{}")
            sys.exit(0)
        latest = state.get("latest")
        if latest is None:
            if include_headers:
                print("HTTP/2.0 404 Not Found\r\n\r\n{\"message\":\"Not Found\"}")
            sys.stderr.write("HTTP 404\n")
            sys.exit(1)
        body = json.dumps({"tag_name": latest})
        if include_headers:
            print(f"HTTP/2.0 200 OK\r\n\r\n{body}")
        else:
            print(body)
        sys.exit(0)
    if endpoint.startswith("repos/3leaps/crucible/releases/tags/"):
        tag = endpoint.rsplit("/", 1)[-1]
        for r in state["releases"]:
            if r["tag_name"] == tag and not r["draft"]:
                print(json.dumps(r))
                sys.exit(0)
        sys.stderr.write("404 Not Found\n")
        sys.exit(1)
    if endpoint.startswith("repos/3leaps/crucible/releases/"):
        rid = int(endpoint.rsplit("/", 1)[-1])
        if method == "PATCH":
            payload = json.loads(sys.stdin.read()) if has_input else {}
            state["patch_calls"] = state.get("patch_calls", 0) + 1
            if state.get("fail_patch"):
                save()
                sys.stderr.write("simulated patch error\n")
                sys.exit(1)
            for r in state["releases"]:
                if r["id"] == rid:
                    if not state.get("keep_draft_on_edit"):
                        r["draft"] = payload.get("draft", False)
                    r["prerelease"] = payload.get("prerelease", False)
                    r["immutable"] = not state.get("non_immutable_after_publish", False)
                    if state.get("inject_published_asset"):
                        r["assets"] = [{"id": 777, "name": "rogue.bin"}]
                    if state.get("corrupt_published_body"):
                        r["body"] = r["body"] + "\npost-tamper\n"
                    if payload.get("make_latest") == "true" and not state.get("suppress_latest_update"):
                        state["latest"] = r["tag_name"]
                    save()
                    print(json.dumps(r))
                    sys.exit(0)
            sys.stderr.write("release not found\n")
            sys.exit(1)
        if state.get("fail_release_read_after_patch") and state.get("patch_calls", 0) > 0:
            sys.stderr.write("simulated follow-up read error\n")
            sys.exit(1)
        if state.get("non_object_readback_after_patch") and state.get("patch_calls", 0) > 0:
            print("[]")
            sys.exit(0)
        if state.get("wrong_id_readback_after_patch") and state.get("patch_calls", 0) > 0:
            print(json.dumps({"id": rid + 999, "draft": False}))
            sys.exit(0)
        for r in state["releases"]:
            if r["id"] == rid:
                print(json.dumps(r))
                sys.exit(0)
        sys.stderr.write("404 Not Found\n")
        sys.exit(1)
    sys.stderr.write(f"unexpected api endpoint: {endpoint}\n")
    sys.exit(2)

if args[:2] == ["release", "create"]:
    state["create_calls"] = state.get("create_calls", 0) + 1
    tag = args[2]
    repo_arg = args[args.index("--repo") + 1]
    if repo_arg != "github.com/3leaps/crucible":
        sys.stderr.write(f"expected host-qualified repo, got {repo_arg!r}\n")
        sys.exit(2)
    notes_file = args[args.index("--notes-file") + 1]
    body = pathlib.Path(notes_file).read_text(encoding="utf-8")
    prerelease = "--prerelease" in args
    assets = [{"id": 999, "name": "unexpected.tar.gz"}] if state.get("inject_draft_asset") else []
    if state.get("corrupt_draft_body"):
        body = body + "\ntampered\n"
    rid = state.get("next_id", 100)
    state["next_id"] = rid + 1
    if not state.get("drop_created_draft"):
        state["created_draft_id"] = rid
        state["releases"].append({
            "id": rid,
            "tag_name": tag,
            "name": tag,
            "body": body,
            "draft": True,
            "prerelease": prerelease,
            "immutable": False,
            "assets": assets,
        })
        if state.get("duplicate_created_draft"):
            rid2 = state.get("duplicate_second_id", state["next_id"])
            if not isinstance(state.get("duplicate_second_id"), str):
                state["next_id"] = state["next_id"] + 1
            dup_draft = state.get("duplicate_second_draft", True)
            state["releases"].append({
                "id": rid2,
                "tag_name": tag,
                "name": tag,
                "body": body,
                "draft": dup_draft,
                "prerelease": prerelease,
                "immutable": False,
                "assets": assets,
            })
    save()
    if state.get("create_stdout"):
        print(state["create_stdout"])
    sys.exit(0)

if args[:2] == ["release", "view"]:
    tag = args[2]
    repo_arg = args[args.index("--repo") + 1]
    if repo_arg != "github.com/3leaps/crucible":
        sys.stderr.write(f"expected host-qualified repo, got {repo_arg!r}\n")
        sys.exit(2)
    state["view_calls"] = state.get("view_calls", 0) + 1
    save()
    if state.get("view_error"):
        msg = state.get("view_error_text", "simulated gh release view error\n")
        sys.stderr.write(msg)
        sys.exit(1)
    for r in state["releases"]:
        if r["tag_name"] == tag:
            is_draft = (
                state["view_override_is_draft"]
                if "view_override_is_draft" in state
                else r["draft"]
            )
            tag_name = state.get("view_override_tag_name", r["tag_name"])
            print(json.dumps({
                "databaseId": r["id"],
                "isDraft": is_draft,
                "tagName": tag_name,
                "url": f"https://github.com/3leaps/crucible/releases/tag/{tag}",
            }))
            sys.exit(0)
    sys.stderr.write("release not found\n")
    sys.exit(1)

if args[:2] == ["release", "verify"]:
    tag = args[2]
    repo_arg = args[args.index("--repo") + 1]
    if repo_arg != "github.com/3leaps/crucible":
        sys.stderr.write(f"expected host-qualified repo, got {repo_arg!r}\n")
        sys.exit(2)
    if "--format" not in args or args[args.index("--format") + 1] != "json":
        sys.stderr.write("expected --format json on gh release verify\n")
        sys.exit(2)
    state["verify_calls"] = state.get("verify_calls", 0) + 1
    save()
    if state.get("fail_attestation"):
        sys.stderr.write("attestation verification failed\n")
        sys.exit(1)
    tag_sha = state["tag_refs"][tag]["object"]["sha"]
    rel_id = state["releases"][0]["id"] if state["releases"] else 100
    purl = f"pkg:github/3leaps/crucible@{tag}"
    subjects = [{"uri": purl, "digest": {"sha1": "f" * 40 if state.get("attestation_wrong_sha") else tag_sha}}]
    if state.get("attestation_extra_asset"):
        subjects.append({"name": "rogue.tar.gz", "digest": {"sha256": "a" * 64}})
    stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": subjects,
        "predicateType": "https://in-toto.io/attestation/release/v0.2",
        "predicate": {
            "databaseId": str(rel_id),
            "purl": purl,
            "repository": "other/repo" if state.get("attestation_wrong_repo") else "3leaps/crucible",
            "tag": tag,
        },
    }
    print(json.dumps({"verificationResult": {"statement": stmt}}))
    sys.exit(0)

sys.stderr.write(f"unexpected gh invocation: {args}\n")
sys.exit(2)
"""


def make_executable(path: pathlib.Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def setup_fixture_repo(
    base: pathlib.Path, *, tag: str = "v0.2.15", lightweight: bool = False
) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path, str]:
    repo = base / "repo"
    repo.mkdir()
    bin_dir = base / "bin"
    bin_dir.mkdir()
    state_path = base / "gh-state.json"

    make_executable(bin_dir / "gh", FAKE_GH)

    def git(*args: str) -> str:
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        return res.stdout.strip()

    git("init", "-b", "main")
    git("config", "user.name", "Test Maintainer")
    git("config", "user.email", "test@example.com")

    (repo / "config" / "release").mkdir(parents=True)
    shutil.copy2(COMMITTED_DEF, repo / "config" / "release" / "release-definition.json")
    (repo / "docs" / "releases").mkdir(parents=True)
    (repo / "docs" / "releases" / f"{tag}.md").write_text(
        f"# Release {tag}\n\nTag-only release notes.\n", encoding="utf-8"
    )
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(PUBLISH_SCRIPT, repo / "scripts" / "release-publish.py")
    make_executable(
        repo / "scripts" / "verify-pinned-tag.sh",
        '#!/bin/sh\n[ "$#" -eq 2 ] || { echo "expected TAG and TAG_OBJECT_SHA" >&2; exit 1; }\nexit 0\n',
    )
    make_executable(
        repo / "scripts" / "release-guard-tag-ruleset.sh", "#!/bin/sh\nexit 0\n"
    )

    git("add", ".")
    git("commit", "-m", "initial fixture")
    commit_sha = git("rev-parse", "HEAD")
    if lightweight:
        git("tag", tag)
        tag_obj_sha = ""
    else:
        git("tag", "-a", tag, "-m", f"Release {tag}")
        tag_obj_sha = git("rev-parse", f"refs/tags/{tag}^{{tag}}")

    state = {
        "tag_refs": {tag: {"object": {"type": "tag", "sha": tag_obj_sha}}},
        "tag_objects": {
            tag_obj_sha: {
                "object": {"type": "commit", "sha": commit_sha},
                "verification": {"verified": True},
            }
        },
        "releases": [],
        "latest": "v0.2.14",
        "next_id": 100,
        "patch_calls": 0,
        "verify_calls": 0,
    }
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return repo, bin_dir, state_path, tag_obj_sha


def run_ceremony(
    repo: pathlib.Path,
    bin_dir: pathlib.Path,
    state_path: pathlib.Path,
    argv: list[str],
    *,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key in list(env):
        if key in (
            "RELEASE_TAG",
            "DECERNOR_BIN",
            "THREELEAPS_CRUCIBLE_REQUIRE_TAG",
            "THREELEAPS_CRUCIBLE_RELEASE_TAG",
            "GH_HOST",
            "GH_ENTERPRISE_TOKEN",
        ) or key.startswith("CRUCIBLE_"):
            env.pop(key, None)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["FAKE_GH_STATE"] = str(state_path)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [sys.executable, str(repo / "scripts" / "release-publish.py"), *argv],
        cwd=str(repo),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out_b, err_b = proc.communicate()
    return subprocess.CompletedProcess(
        args=argv,
        returncode=proc.returncode,
        stdout=out_b.decode("utf-8", errors="replace"),
        stderr=err_b.decode("utf-8", errors="replace"),
    )


def assert_fail(res: subprocess.CompletedProcess[str], needle: str, label: str) -> None:
    if res.returncode == 0:
        raise AssertionError(f"[{label}] unexpectedly succeeded:\n{res.stdout}")
    combined = res.stdout + "\n" + res.stderr
    if needle not in combined:
        raise AssertionError(
            f"[{label}] missing expected message {needle!r}; got:\n{combined}"
        )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="crucible-pdr0010-test-") as tmp:
        base = pathlib.Path(tmp).resolve()

        # 1. Happy path: stage -> STAGED_UNPUBLISHED -> publish -> PUBLISHED_VERIFIED + idempotent retry + verify
        t1 = base / "t1"
        t1.mkdir()
        repo, bin_dir, state_path, _sha = setup_fixture_repo(t1)
        out_dir = t1 / "records"
        out_dir.mkdir()
        rec = out_dir / "v0.2.15.record.json"

        r_stage = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert r_stage.returncode == 0, r_stage.stderr
        assert "OUTCOME: STAGED_UNPUBLISHED" in r_stage.stdout
        assert rec.exists()
        baseline_bytes = rec.read_bytes()

        # Refuses overwriting existing record on re-stage.
        r_restage = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_restage, "already exists", "no-overwrite-record")

        r_pub = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert r_pub.returncode == 0, r_pub.stderr
        assert "OUTCOME: PUBLISHED_VERIFIED" in r_pub.stdout
        assert rec.read_bytes() == baseline_bytes, (
            "baseline record must never be mutated"
        )
        st = json.loads(state_path.read_text(encoding="utf-8"))
        assert st["patch_calls"] == 1 and st["verify_calls"] == 1

        # Idempotent retry on already-published release does not call PATCH again.
        r_pub2 = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert r_pub2.returncode == 0, r_pub2.stderr
        st2 = json.loads(state_path.read_text(encoding="utf-8"))
        assert st2["patch_calls"] == 1 and st2["verify_calls"] == 2

        # Standalone verify passes.
        r_ver = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "verify",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert r_ver.returncode == 0, r_ver.stderr

        # 2. Refuses latest=true and prerelease=true together.
        r_both = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(out_dir / "both.json"),
                "--latest=true",
                "--prerelease=true",
            ],
        )
        assert_fail(r_both, "cannot both be true", "latest-and-prerelease")

        # 3. Refuses record inside checkout, immediate symlink parent, AND intermediate ancestor symlink.
        r_inside = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(repo / "inside.json"),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(
            r_inside, "outside the repository checkout", "record-inside-checkout"
        )

        sub_dir = out_dir / "nested"
        sub_dir.mkdir()
        sym_dir = t1 / "symdir"
        sym_dir.symlink_to(out_dir)
        r_sym_parent = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(sym_dir / "x.json"),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_sym_parent, "symlink", "symlink-parent")

        r_sym_ancestor = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(sym_dir / "nested" / "x.json"),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_sym_ancestor, "symlink", "symlink-ancestor")

        # 4. Refuses conflicting GH_HOST and retired env variables.
        r_host = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "verify",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
            extra_env={"GH_HOST": "ghe.example.com"},
        )
        assert_fail(r_host, "conflicting GH_HOST", "conflicting-gh-host")

        r_ret = run_ceremony(
            repo,
            bin_dir,
            state_path,
            [
                "verify",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec),
                "--latest=true",
                "--prerelease=false",
            ],
            extra_env={"RELEASE_TAG": "v0.2.15"},
        )
        assert_fail(r_ret, "retired or unprefixed release variable set", "retired-env")

        # 5. Canonical (host, repo, tag) lock contention across different --record paths.
        t_lock = base / "t_lock"
        t_lock.mkdir()
        repo_lk, bin_lk, state_lk, _ = setup_fixture_repo(t_lock)
        import hashlib as _hl

        lk_key = _hl.sha256(b"github.com/3leaps/crucible/v0.2.15").hexdigest()[:24]
        lk_file = repo_lk / ".git" / f"crucible-release-{lk_key}.lock"
        lk_file.write_text("held\n", encoding="utf-8")
        r_lk = run_ceremony(
            repo_lk,
            bin_lk,
            state_lk,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(t_lock / "other-record.json"),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_lk, "OUTCOME: LOCKED", "canonical-target-lock-contention")
        lk_file.unlink()

        # 6. Refuses lightweight tag.
        t_lw = base / "t_lw"
        t_lw.mkdir()
        repo_lw, bin_lw, state_lw, _ = setup_fixture_repo(t_lw, lightweight=True)
        r_lw = run_ceremony(
            repo_lw,
            bin_lw,
            state_lw,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(t_lw / "rec.json"),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_lw, "not a local annotated tag", "lightweight-tag")

        # 7. Rejects unexpected attached asset on draft readback.
        t_da = base / "t_da"
        t_da.mkdir()
        repo_da, bin_da, state_da, _ = setup_fixture_repo(t_da)
        s = json.loads(state_da.read_text(encoding="utf-8"))
        s["inject_draft_asset"] = True
        state_da.write_text(json.dumps(s), encoding="utf-8")
        r_da = run_ceremony(
            repo_da,
            bin_da,
            state_da,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(t_da / "rec.json"),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_da, "zero attached assets", "unexpected-draft-asset")

        # 8. Rejects altered draft body before publish (PRE_PUBLISH_MISMATCH).
        t_tb = base / "t_tb"
        t_tb.mkdir()
        repo_tb, bin_tb, state_tb, _ = setup_fixture_repo(t_tb)
        rec_tb = t_tb / "rec.json"
        assert (
            run_ceremony(
                repo_tb,
                bin_tb,
                state_tb,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rec_tb),
                    "--latest=true",
                    "--prerelease=false",
                ],
            ).returncode
            == 0
        )
        s = json.loads(state_tb.read_text(encoding="utf-8"))
        s["releases"][0]["body"] += "\ntampered-before-publish\n"
        state_tb.write_text(json.dumps(s), encoding="utf-8")
        r_tb = run_ceremony(
            repo_tb,
            bin_tb,
            state_tb,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec_tb),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(
            r_tb, "OUTCOME: PRE_PUBLISH_MISMATCH", "tampered-body-before-publish"
        )
        assert json.loads(state_tb.read_text(encoding="utf-8"))["patch_calls"] == 0

        # 9. Rejects changed tag object SHA before publish.
        t_tc = base / "t_tc"
        t_tc.mkdir()
        repo_tc, bin_tc, state_tc, _ = setup_fixture_repo(t_tc)
        rec_tc = t_tc / "rec.json"
        assert (
            run_ceremony(
                repo_tc,
                bin_tc,
                state_tc,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rec_tc),
                    "--latest=true",
                    "--prerelease=false",
                ],
            ).returncode
            == 0
        )
        s = json.loads(state_tc.read_text(encoding="utf-8"))
        s["tag_refs"]["v0.2.15"]["object"]["sha"] = "0" * 40
        state_tc.write_text(json.dumps(s), encoding="utf-8")
        r_tc = run_ceremony(
            repo_tc,
            bin_tc,
            state_tc,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rec_tc),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(r_tc, "OUTCOME: TAG_MISMATCH", "changed-tag-binding")

        # 10. Rejects remained-draft (PUBLICATION_FAILED), unreadable post-readback (PUBLICATION_UNRESOLVED),
        #     and confirmed-published verification failures (PUBLISHED_VERIFICATION_FAILED).
        for label, flag, want_outcome, needle in (
            (
                "remained-draft",
                "keep_draft_on_edit",
                "OUTCOME: PUBLICATION_FAILED",
                "draft: expected false",
            ),
            (
                "unreadable-post-readback",
                "fail_release_read_after_patch",
                "OUTCOME: PUBLICATION_UNRESOLVED",
                "release_object:",
            ),
            (
                "non-object-post-readback",
                "non_object_readback_after_patch",
                "OUTCOME: PUBLICATION_UNRESOLVED",
                "not a JSON object",
            ),
            (
                "wrong-id-post-readback",
                "wrong_id_readback_after_patch",
                "OUTCOME: PUBLICATION_UNRESOLVED",
                "id mismatch",
            ),
            (
                "non-immutable",
                "non_immutable_after_publish",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "immutable: expected true",
            ),
            (
                "unexpected-published-asset",
                "inject_published_asset",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "zero attached assets",
            ),
            (
                "failed-attestation",
                "fail_attestation",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "attestation: gh release verify failed",
            ),
            (
                "attestation-wrong-repo",
                "attestation_wrong_repo",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "predicate.repository mismatch",
            ),
            (
                "attestation-wrong-sha",
                "attestation_wrong_sha",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "subject.digest.sha1 mismatch",
            ),
            (
                "attestation-extra-asset",
                "attestation_extra_asset",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "0 asset subjects",
            ),
            (
                "latest-mismatch",
                "suppress_latest_update",
                "OUTCOME: PUBLISHED_VERIFICATION_FAILED",
                "latest: expected releases/latest=",
            ),
        ):
            td = base / f"t_{label}"
            td.mkdir()
            rp, bd, sp, _ = setup_fixture_repo(td)
            rc = td / "rec.json"
            assert (
                run_ceremony(
                    rp,
                    bd,
                    sp,
                    [
                        "stage",
                        "--repo",
                        "3leaps/crucible",
                        "--tag",
                        "v0.2.15",
                        "--record",
                        str(rc),
                        "--latest=true",
                        "--prerelease=false",
                    ],
                ).returncode
                == 0
            )
            s = json.loads(sp.read_text(encoding="utf-8"))
            s[flag] = True
            sp.write_text(json.dumps(s), encoding="utf-8")
            res = run_ceremony(
                rp,
                bd,
                sp,
                [
                    "publish",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                ],
            )
            assert_fail(res, want_outcome, label)
            assert_fail(res, needle, label)

        # 10b. Rejects missing or mismatched declaration binding before PATCH (zero PATCH calls).
        for label, mutate, needle in (
            (
                "missing-decl-sha256",
                lambda d: d.pop("declaration_sha256", None),
                "missing valid declaration_sha256",
            ),
            (
                "mismatched-decl-blob",
                lambda d: d.__setitem__("declaration_blob_sha", "0" * 40),
                "declaration binding does not match commit",
            ),
        ):
            td = base / f"t_{label}"
            td.mkdir()
            rp, bd, sp, _ = setup_fixture_repo(td)
            rc = td / "rec.json"
            assert (
                run_ceremony(
                    rp,
                    bd,
                    sp,
                    [
                        "stage",
                        "--repo",
                        "3leaps/crucible",
                        "--tag",
                        "v0.2.15",
                        "--record",
                        str(rc),
                        "--latest=true",
                        "--prerelease=false",
                    ],
                ).returncode
                == 0
            )
            rec_obj = json.loads(rc.read_text(encoding="utf-8"))
            mutate(rec_obj)
            rc.write_text(json.dumps(rec_obj, indent=2), encoding="utf-8")
            res = run_ceremony(
                rp,
                bd,
                sp,
                [
                    "publish",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                ],
            )
            assert_fail(res, "OUTCOME: REFUSED", label)
            assert_fail(res, needle, label)
            assert json.loads(sp.read_text(encoding="utf-8"))["patch_calls"] == 0, (
                f"[{label}] must not PATCH"
            )

        # 11. latest=false fails closed on HTTP 500, bad JSON, missing tag_name; accepts confirmed HTTP 404.
        for mode, needle in (
            ("http500", "failed reading releases/latest"),
            ("badjson", "invalid JSON in releases/latest"),
            ("missing_tag", "missing valid string tag_name"),
        ):
            tl = base / f"t_latest_{mode}"
            tl.mkdir()
            rp, bd, sp, _ = setup_fixture_repo(tl)
            rc = tl / "rec.json"
            assert (
                run_ceremony(
                    rp,
                    bd,
                    sp,
                    [
                        "stage",
                        "--repo",
                        "3leaps/crucible",
                        "--tag",
                        "v0.2.15",
                        "--record",
                        str(rc),
                        "--latest=false",
                        "--prerelease=true",
                    ],
                ).returncode
                == 0
            )
            s = json.loads(sp.read_text(encoding="utf-8"))
            s["latest_mode"] = mode
            sp.write_text(json.dumps(s), encoding="utf-8")
            res = run_ceremony(
                rp,
                bd,
                sp,
                [
                    "publish",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=false",
                    "--prerelease=true",
                ],
            )
            assert_fail(
                res, "OUTCOME: PUBLISHED_VERIFICATION_FAILED", f"latest-false-{mode}"
            )
            assert_fail(res, needle, f"latest-false-{mode}")

        t_l404 = base / "t_latest_404"
        t_l404.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_l404)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["latest"] = None
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_l404 / "rec.json"
        assert (
            run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=false",
                    "--prerelease=true",
                ],
            ).returncode
            == 0
        )
        r_404 = run_ceremony(
            rp,
            bd,
            sp,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=false",
                "--prerelease=true",
            ],
        )
        assert r_404.returncode == 0, r_404.stderr
        assert "OUTCOME: PUBLISHED_VERIFIED" in r_404.stdout

        # 12. PATCH error + follow-up read error reports PUBLICATION_UNRESOLVED.
        t_unres = base / "t_unres"
        t_unres.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_unres)
        rc = t_unres / "rec.json"
        assert (
            run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                ],
            ).returncode
            == 0
        )
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["fail_patch"] = True
        s["fail_release_read_after_patch"] = True
        sp.write_text(json.dumps(s), encoding="utf-8")
        r_unres = run_ceremony(
            rp,
            bd,
            sp,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(
            r_unres, "OUTCOME: PUBLICATION_UNRESOLVED", "publication-unresolved"
        )

        # 12b. PATCH error + non-object follow-up readback reports PUBLICATION_UNRESOLVED.
        t_unres2 = base / "t_unres2"
        t_unres2.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_unres2)
        rc = t_unres2 / "rec.json"
        assert (
            run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                ],
            ).returncode
            == 0
        )
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["fail_patch"] = True
        s["non_object_readback_after_patch"] = True
        sp.write_text(json.dumps(s), encoding="utf-8")
        r_unres2 = run_ceremony(
            rp,
            bd,
            sp,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(
            r_unres2,
            "OUTCOME: PUBLICATION_UNRESOLVED",
            "patch-error-non-object-readback",
        )

        # 12c. Untyped draft on pre-PATCH read reports PUBLICATION_UNRESOLVED (zero PATCH calls).
        t_untyped = base / "t_untyped"
        t_untyped.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_untyped)
        rc = t_untyped / "rec.json"
        assert (
            run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                ],
            ).returncode
            == 0
        )
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["releases"][0]["draft"] = "false"
        sp.write_text(json.dumps(s), encoding="utf-8")
        r_untyped = run_ceremony(
            rp,
            bd,
            sp,
            [
                "publish",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
            ],
        )
        assert_fail(
            r_untyped, "OUTCOME: PUBLICATION_UNRESOLVED", "pre-patch-untyped-draft"
        )
        assert json.loads(sp.read_text(encoding="utf-8"))["patch_calls"] == 0

        # 13a. Post-create eventual-consistency lag resolves within bounded retries.
        t_lag_ok = base / "t_lag_ok"
        t_lag_ok.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_lag_ok)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["hide_created_draft_reads"] = 2
        s["create_stdout"] = (
            "https://github.com/3leaps/crucible/releases/tag/untagged-abc123"
        )
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_lag_ok / "rec.json"
        r_lag_ok = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "4",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert r_lag_ok.returncode == 0, r_lag_ok.stderr
        assert "OUTCOME: STAGED_UNPUBLISHED" in r_lag_ok.stdout
        assert "readback_attempts: 3" in r_lag_ok.stdout
        assert rc.exists()
        st = json.loads(sp.read_text(encoding="utf-8"))
        # 1 pre-create list + 3 post-create reads
        assert st["list_releases_calls"] == 4, st["list_releases_calls"]

        # 13b. Persistent REST /releases lag emits EVENTUAL_CONSISTENCY_LAG doctor diagnosis and fails closed.
        t_lag_fail = base / "t_lag_fail"
        t_lag_fail.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_lag_fail)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["hide_created_draft_reads"] = 99
        s["create_stdout"] = (
            "https://github.com/3leaps/crucible/releases/tag/untagged-lag123"
        )
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_lag_fail / "rec.json"
        r_lag_fail = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "3",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(r_lag_fail, "OUTCOME: STAGE_FAILED", "lag-exhausted-outcome")
        assert_fail(
            r_lag_fail,
            "doctor: diagnosis=EVENTUAL_CONSISTENCY_LAG",
            "lag-exhausted-diagnosis",
        )
        assert_fail(r_lag_fail, "databaseId=100", "lag-exhausted-dbid")
        assert_fail(
            r_lag_fail,
            "re-running 'stage' while REST still lags would create a duplicate draft",
            "lag-exhausted-no-unconditional-rerun",
        )
        assert "without creating a duplicate" not in (
            r_lag_fail.stdout + r_lag_fail.stderr
        )
        assert not rc.exists()
        st = json.loads(sp.read_text(encoding="utf-8"))
        # 1 pre-create list + 3 post-create reads
        assert st["list_releases_calls"] == 4, st["list_releases_calls"]
        assert st["view_calls"] == 1, st["view_calls"]

        # 13c. Genuinely missing draft with create stdout emits DRAFT_NOT_VISIBLE.
        t_miss_url = base / "t_miss_url"
        t_miss_url.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_miss_url)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["drop_created_draft"] = True
        s["create_stdout"] = (
            "https://github.com/3leaps/crucible/releases/tag/untagged-0123456789abcdef"
        )
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_miss_url / "rec.json"
        r_miss_url = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "2",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(
            r_miss_url, "doctor: diagnosis=DRAFT_NOT_VISIBLE", "missing-draft-with-url"
        )
        assert_fail(
            r_miss_url, "untagged-0123456789abcdef", "missing-draft-url-printed"
        )
        assert not rc.exists()

        # 13d. Genuinely missing draft with empty create stdout emits MISSING_DRAFT.
        t_miss = base / "t_miss"
        t_miss.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_miss)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["drop_created_draft"] = True
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_miss / "rec.json"
        r_miss = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "2",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(r_miss, "doctor: diagnosis=MISSING_DRAFT", "missing-draft-empty")
        assert not rc.exists()

        # 13e. Unexpected published release reported by gh release view emits UNEXPECTED_PUBLISHED_RELEASE.
        t_unexp_pub = base / "t_unexp_pub"
        t_unexp_pub.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_unexp_pub)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["hide_created_draft_reads"] = 99
        s["view_override_is_draft"] = False
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_unexp_pub / "rec.json"
        r_unexp_pub = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "2",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(
            r_unexp_pub,
            "doctor: diagnosis=UNEXPECTED_PUBLISHED_RELEASE",
            "unexpected-published-release",
        )
        assert not rc.exists()

        # 13f. Duplicate drafts after create fail closed immediately on attempt 1 (no retry).
        t_dup = base / "t_dup"
        t_dup.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_dup)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["duplicate_created_draft"] = True
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_dup / "rec.json"
        r_dup = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "5",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(r_dup, "OUTCOME: STAGE_FAILED", "duplicate-post-create-outcome")
        assert_fail(r_dup, "found 2", "duplicate-post-create-count")
        assert not rc.exists()
        st = json.loads(sp.read_text(encoding="utf-8"))
        # 1 pre-create list + exactly 1 post-create read (no retries on duplicates)
        assert st["list_releases_calls"] == 2, st["list_releases_calls"]

        # 13g. Out-of-bounds readback retry CLI flags are rejected.
        for bad_flag in (
            ["--readback-attempts", "0"],
            ["--readback-attempts", "11"],
            ["--readback-backoff-ms", "-1"],
            ["--readback-backoff-ms", "5001"],
        ):
            r_bad = run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(t_dup / "bad.json"),
                    "--latest=true",
                    "--prerelease=false",
                    *bad_flag,
                ],
            )
            assert_fail(r_bad, "must be between", f"bad-flag-{' '.join(bad_flag)}")

        # 13h. Diagnostics omit/sanitize arbitrary create stdout and release-view error detail (no secret/control/outcome injection).
        t_san = base / "t_san"
        t_san.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_san)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["drop_created_draft"] = True
        s["create_stdout"] = (
            "token=ghp_TESTSECRET123456\nOUTCOME: STAGED_UNPUBLISHED\n\x1b[31mFAKE\x1b[0m"
        )
        s["view_error"] = True
        s["view_error_text"] = (
            "Authorization: Bearer gho_VIEWSECRET999\nOUTCOME: PUBLISHED_VERIFIED\n\x1b[32mOK\x1b[0m\n"
        )
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_san / "rec.json"
        r_san = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "1",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(r_san, "OUTCOME: STAGE_FAILED", "sanitize-outcome")
        assert_fail(r_san, "doctor: diagnosis=DRAFT_NOT_VISIBLE", "sanitize-diagnosis")
        assert_fail(
            r_san,
            "doctor: create_output=(non-release output omitted",
            "sanitize-create-output-omitted",
        )
        assert_fail(
            r_san, "doctor: release_view=error (rc=1)", "sanitize-view-error-closed"
        )
        combined_san = r_san.stdout + "\n" + r_san.stderr
        for forbidden in (
            "ghp_TESTSECRET123456",
            "gho_VIEWSECRET999",
            "STAGED_UNPUBLISHED",
            "PUBLISHED_VERIFIED",
            "\x1b",
        ):
            assert forbidden not in combined_san, (
                f"forbidden token {forbidden!r} leaked into diagnostic output:\n{combined_san}"
            )
        assert not rc.exists()

        # 13i. Strict allowlist omits credential-bearing tagName (successful view), REST draft_sample tag, and URL suffix.
        t_allow = base / "t_allow"
        t_allow.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_allow)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["hide_created_draft_reads"] = 99
        s["create_stdout"] = (
            "https://github.com/3leaps/crucible/releases/tag/ghp_URL_SUFFIX_SECRET"
        )
        s["view_override_tag_name"] = "Authorization: Bearer gho_VIEW_TAG_SECRET"
        s["releases"].append(
            {
                "id": 99,
                "tag_name": "ghp_DRAFT_SAMPLE_SECRET",
                "name": "other",
                "body": "",
                "draft": True,
                "prerelease": False,
                "immutable": False,
                "assets": [],
            }
        )
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_allow / "rec.json"
        r_allow = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "1",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(r_allow, "OUTCOME: STAGE_FAILED", "allowlist-outcome")
        assert_fail(
            r_allow, "doctor: diagnosis=RELEASE_VIEW_MISMATCH", "allowlist-diagnosis"
        )
        assert_fail(r_allow, "(non-semver-tag omitted)", "allowlist-tag-omitted")
        assert_fail(
            r_allow,
            "doctor: create_output=(non-release output omitted",
            "allowlist-url-suffix-omitted",
        )
        combined_allow = r_allow.stdout + "\n" + r_allow.stderr
        for forbidden in (
            "ghp_URL_SUFFIX_SECRET",
            "gho_VIEW_TAG_SECRET",
            "ghp_DRAFT_SAMPLE_SECRET",
        ):
            assert forbidden not in combined_allow, (
                f"credential token {forbidden!r} leaked:\n{combined_allow}"
            )
        assert not rc.exists()

        # 13j. Duplicate-release diagnostic validates id/draft types and blocks control/OUTCOME/credential injection.
        t_dup_inj = base / "t_dup_inj"
        t_dup_inj.mkdir()
        rp, bd, sp, _ = setup_fixture_repo(t_dup_inj)
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["duplicate_created_draft"] = True
        s["duplicate_second_id"] = (
            "ghp_DUP_SECRET\nOUTCOME: STAGED_UNPUBLISHED\n\x1b[31mFAKE\x1b[0m"
        )
        s["duplicate_second_draft"] = "not-a-bool"
        sp.write_text(json.dumps(s), encoding="utf-8")
        rc = t_dup_inj / "rec.json"
        r_dup_inj = run_ceremony(
            rp,
            bd,
            sp,
            [
                "stage",
                "--repo",
                "3leaps/crucible",
                "--tag",
                "v0.2.15",
                "--record",
                str(rc),
                "--latest=true",
                "--prerelease=false",
                "--readback-attempts",
                "2",
                "--readback-backoff-ms",
                "0",
            ],
        )
        assert_fail(r_dup_inj, "OUTCOME: STAGE_FAILED", "dup-inj-outcome")
        assert_fail(r_dup_inj, "id=(non-int) draft=(non-bool)", "dup-inj-closed")
        combined_dup = r_dup_inj.stdout + "\n" + r_dup_inj.stderr
        for forbidden in ("ghp_DUP_SECRET", "STAGED_UNPUBLISHED", "\x1b"):
            assert forbidden not in combined_dup, (
                f"duplicate diagnostic leaked {forbidden!r}:\n{combined_dup}"
            )
        assert not rc.exists()

        # 13k. Malformed preflight release-list payload ({} / [[null]] / missing, null, non-string, or empty tag_name) fails closed as REMOTE_ERROR with zero creates.
        for idx, bad_payload in enumerate(
            (
                "{}",
                "[[null]]",
                '["not-a-page"]',
                "[[{}]]",
                '[[{"id": 50, "tag_name": null}]]',
                '[[{"id": 50, "tag_name": 123}]]',
                '[[{"id": 50, "tag_name": ""}]]',
            )
        ):
            t_bad_pre = base / f"t_bad_pre_{idx}"
            t_bad_pre.mkdir()
            rp, bd, sp, _ = setup_fixture_repo(t_bad_pre)
            s = json.loads(sp.read_text(encoding="utf-8"))
            s["list_releases_raw_by_call"] = {"1": bad_payload}
            sp.write_text(json.dumps(s), encoding="utf-8")
            rc = t_bad_pre / "rec.json"
            r_bad_pre = run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                    "--readback-attempts",
                    "3",
                    "--readback-backoff-ms",
                    "0",
                ],
            )
            assert_fail(r_bad_pre, "OUTCOME: REMOTE_ERROR", f"malformed-pre-{idx}")
            assert not rc.exists()
            st = json.loads(sp.read_text(encoding="utf-8"))
            assert st.get("create_calls", 0) == 0, st
            assert st["list_releases_calls"] == 1, st

        # 13l. Malformed post-create readback release-list payload ({} / [[null]] / missing, null, non-string, or empty tag_name) fails closed immediately as REMOTE_ERROR (zero retries, no record).
        for idx, bad_payload in enumerate(
            (
                "{}",
                "[[null]]",
                "[[{}]]",
                '[[{"id": 50, "tag_name": null}]]',
                '[[{"id": 50, "tag_name": 123}]]',
                '[[{"id": 50, "tag_name": ""}]]',
            )
        ):
            t_bad_post = base / f"t_bad_post_{idx}"
            t_bad_post.mkdir()
            rp, bd, sp, _ = setup_fixture_repo(t_bad_post)
            s = json.loads(sp.read_text(encoding="utf-8"))
            s["list_releases_raw_by_call"] = {"2": bad_payload}
            sp.write_text(json.dumps(s), encoding="utf-8")
            rc = t_bad_post / "rec.json"
            r_bad_post = run_ceremony(
                rp,
                bd,
                sp,
                [
                    "stage",
                    "--repo",
                    "3leaps/crucible",
                    "--tag",
                    "v0.2.15",
                    "--record",
                    str(rc),
                    "--latest=true",
                    "--prerelease=false",
                    "--readback-attempts",
                    "4",
                    "--readback-backoff-ms",
                    "0",
                ],
            )
            assert_fail(r_bad_post, "OUTCOME: REMOTE_ERROR", f"malformed-post-{idx}")
            assert not rc.exists()
            st = json.loads(sp.read_text(encoding="utf-8"))
            assert st.get("create_calls", 0) == 1, st
            # 1 preflight + exactly 1 post-create read (no retries on malformed payload)
            assert st["list_releases_calls"] == 2, st

    print("[ok] PDR-0010 tag-only release publication controls passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

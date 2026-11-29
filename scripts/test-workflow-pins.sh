#!/usr/bin/env bash
# Validate GitHub Actions workflow supply-chain pins and permission boundaries:
#   1. Parse every *.yml and *.yaml workflow structurally via yq (fail-closed on
#      parse errors or missing yq) so quoted/escaped keys, explicit YAML keys,
#      anchors/aliases, and flow mappings/sequences cannot bypass validation.
#   2. Every non-local `uses:` pin uses a 40-hex commit SHA and carries an
#      inline `# v...` version comment in the source file.
#   3. Every `container:` image pin carries an immutable `@sha256:<64-hex>` digest.
#   4. Workflow and job `permissions:` blocks stay strictly read-only
#      (no `write` permissions anywhere, including `release.yml`, per PDR-0010).
#   5. Includes EPR-0002 negative controls covering all structural and syntax
#      variants.

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
workflows_dir="${repo_root}/.github/workflows"

command -v yq >/dev/null 2>&1 || {
    echo "error: yq is required to structurally validate GitHub Actions workflows" >&2
    exit 1
}

check_workflows_dir() {
    local target_dir="$1"
    python3 - "${target_dir}" <<'PY'
import json
import pathlib
import re
import subprocess
import sys
from typing import Any

USES_PIN_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
USES_COMMENT_RE = re.compile(r"^#?\s*v[0-9A-Za-z._-]+(?:\s.*)?$")
IMAGE_DIGEST_RE = re.compile(r"^[^\s#]+@sha256:[0-9a-f]{64}$")
ALLOWED_READ_SCOPES = {"contents", "pull-requests", "actions"}


def load_yaml_structural(path: pathlib.Path) -> tuple[Any, list[dict[str, Any]]]:
    res = subprocess.run(
        ["yq", "-o=json", "explode(.)", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        raise ValueError(f"yq failed parsing {path.name}: {res.stderr.strip() or res.stdout.strip()}")
    doc = json.loads(res.stdout)
    # Extract every job/step `uses` scalar node with its exact YAML line_comment.
    uses_res = subprocess.run(
        [
            "yq",
            "-o=json",
            'explode(.) | [.. | select(tag == "!!map" and has("uses")) | .uses | {"value": ., "comment": line_comment, "line": line}]',
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if uses_res.returncode != 0:
        raise ValueError(f"yq failed inspecting uses comments in {path.name}: {uses_res.stderr.strip()}")
    uses_nodes = json.loads(uses_res.stdout) if uses_res.stdout.strip() else []
    return doc, uses_nodes


def check_permissions_obj(path: pathlib.Path, perms: Any, ctx: str, errors: list[str]) -> None:
    if not isinstance(perms, dict) or not perms:
        errors.append(f"{path.name}: {ctx} permissions must be a non-empty mapping, got {perms!r}")
        return
    for scope, level in perms.items():
        if not isinstance(scope, str) or not isinstance(level, str):
            errors.append(f"{path.name}: {ctx} invalid permission entry {scope!r}: {level!r}")
            continue
        if level == "write":
            errors.append(f"{path.name}: forbidden write permission '{scope}: {level}' in {ctx}")
        elif level in ("read", "none"):
            if scope not in ALLOWED_READ_SCOPES:
                errors.append(f"{path.name}: unexpected permission scope '{scope}: {level}' in {ctx}")
        else:
            errors.append(f"{path.name}: invalid permission level '{scope}: {level}' in {ctx}")


def check_uses_value(path: pathlib.Path, uses_val: Any, ctx: str, errors: list[str]) -> None:
    if not isinstance(uses_val, str) or not uses_val.strip():
        errors.append(f"{path.name}: {ctx} uses must be a non-empty string")
        return
    if uses_val.startswith("./"):
        return
    if not USES_PIN_RE.match(uses_val):
        errors.append(
            f"{path.name}: action '{uses_val}' in {ctx} must be pinned to a 40-hex commit SHA with '# v...' comment"
        )


def check_container_obj(path: pathlib.Path, container: Any, ctx: str, errors: list[str]) -> None:
    if isinstance(container, str):
        img = container.strip()
    elif isinstance(container, dict):
        img = container.get("image")
        if not isinstance(img, str) or not img.strip():
            errors.append(f"{path.name}: {ctx} container block missing digest-pinned image")
            return
        img = img.strip()
    else:
        errors.append(f"{path.name}: {ctx} container must be a string or mapping")
        return
    if not IMAGE_DIGEST_RE.match(img):
        errors.append(
            f"{path.name}: container image '{img}' in {ctx} must be pinned by @sha256:<64-hex>"
        )


def check_workflow(path: pathlib.Path) -> list[str]:
    errors: list[str] = []
    try:
        doc, uses_nodes = load_yaml_structural(path)
    except (ValueError, json.JSONDecodeError) as exc:
        return [str(exc)]

    if not isinstance(doc, dict):
        return [f"{path.name}: workflow document must be a YAML mapping"]

    if "permissions" not in doc:
        errors.append(f"{path.name}: missing top-level permissions block")
    else:
        check_permissions_obj(path, doc["permissions"], "workflow top-level", errors)

    jobs = doc.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{path.name}: missing or non-mapping jobs block")
        return errors

    for job_name, job_cfg in jobs.items():
        ctx = f"job '{job_name}'"
        if not isinstance(job_cfg, dict):
            errors.append(f"{path.name}: {ctx} must be a mapping")
            continue
        if "permissions" in job_cfg:
            check_permissions_obj(path, job_cfg["permissions"], ctx, errors)
        if "uses" in job_cfg:
            check_uses_value(path, job_cfg["uses"], ctx, errors)
        if "container" in job_cfg:
            check_container_obj(path, job_cfg["container"], ctx, errors)
        if "services" in job_cfg:
            services = job_cfg["services"]
            if not isinstance(services, dict):
                errors.append(
                    f"{path.name}: {ctx} services must be a static mapping (expressions/non-mappings refused)"
                )
            else:
                for svc_name, svc_cfg in services.items():
                    check_container_obj(path, svc_cfg, f"{ctx} service '{svc_name}'", errors)
        steps = job_cfg.get("steps")
        if steps is not None:
            if not isinstance(steps, list):
                errors.append(f"{path.name}: {ctx} steps must be a list")
            else:
                for idx, step in enumerate(steps, start=1):
                    if isinstance(step, dict) and "uses" in step:
                        check_uses_value(path, step["uses"], f"{ctx} step {idx}", errors)

    for node in uses_nodes:
        val = node.get("value")
        if isinstance(val, str) and not val.startswith("./") and USES_PIN_RE.match(val):
            comment = node.get("comment") or ""
            if not USES_COMMENT_RE.search(comment):
                errors.append(
                    f"{path.name}:{node.get('line', '?')}: action '{val}' must carry a '# v...' version comment"
                )

    return errors


target = pathlib.Path(sys.argv[1])
files = sorted(list(target.glob("*.yml")) + list(target.glob("*.yaml")))
if not files:
    sys.stderr.write(f"error: no workflow .yml/.yaml files found in {target}\n")
    sys.exit(1)

all_errors: list[str] = []
for wf in files:
    all_errors.extend(check_workflow(wf))

if all_errors:
    for err in all_errors:
        sys.stderr.write(f"error: {err}\n")
    sys.exit(1)
PY
}

# 1. Verify committed repository workflows.
check_workflows_dir "${workflows_dir}"

# 2. EPR-0002 negative controls: synthetic violations must fail closed.
tmp_dir="$(mktemp -d)"
trap 'rm -rf "${tmp_dir}"' EXIT

expect_reject() {
    local label="$1"
    local file="$2"
    local pattern="$3"
    local err_out
    if err_out="$(check_workflows_dir "${file}" 2>&1)"; then
        echo "error: negative control '${label}' unexpectedly passed" >&2
        exit 1
    fi
    if ! grep -Fq "${pattern}" <<<"${err_out}"; then
        echo "error: negative control '${label}' failed without expected message '${pattern}':" >&2
        echo "${err_out}" >&2
        exit 1
    fi
}

mkdir -p "${tmp_dir}/tag-pin"
cat >"${tmp_dir}/tag-pin/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
EOF
expect_reject "tag-pinned action" "${tmp_dir}/tag-pin" "must be pinned to a 40-hex commit SHA"

mkdir -p "${tmp_dir}/yaml-ext"
cat >"${tmp_dir}/yaml-ext/ci.yaml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
EOF
expect_reject ".yaml workflow extension with tag-pinned action" "${tmp_dir}/yaml-ext" "ci.yaml: action 'actions/checkout@v4'"

mkdir -p "${tmp_dir}/no-comment"
cat >"${tmp_dir}/no-comment/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd
EOF
expect_reject "SHA pin without version comment" "${tmp_dir}/no-comment" "must carry a '# v...' version comment"

mkdir -p "${tmp_dir}/digestless-container"
cat >"${tmp_dir}/digestless-container/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    container:
      image: alpine:3.21
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd  # v5.0.1
EOF
expect_reject "digestless container image" "${tmp_dir}/digestless-container" "must be pinned by @sha256:<64-hex>"

mkdir -p "${tmp_dir}/broad-perms"
cat >"${tmp_dir}/broad-perms/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: write
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd  # v5.0.1
EOF
expect_reject "broadened workflow permissions" "${tmp_dir}/broad-perms" "forbidden write permission 'contents: write'"

mkdir -p "${tmp_dir}/release-write"
cat >"${tmp_dir}/release-write/release.yml" <<'EOF'
name: Release
on:
  push:
    tags: ["v*"]
permissions:
  contents: read
jobs:
  create-release:
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd  # v5.0.1
EOF
expect_reject "release.yml create-release write permission" "${tmp_dir}/release-write" "forbidden write permission 'contents: write' in job 'create-release'"

mkdir -p "${tmp_dir}/quoted-escaped-perms"
cat >"${tmp_dir}/quoted-escaped-perms/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    "per\x6dissions" :
      "contents" : write
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd  # v5.0.1
EOF
expect_reject "escaped quoted permissions with space before colon" "${tmp_dir}/quoted-escaped-perms" "forbidden write permission 'contents: write' in job 'build'"

mkdir -p "${tmp_dir}/explicit-key-flow"
cat >"${tmp_dir}/explicit-key-flow/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build: &b { runs-on: ubuntu-latest, permissions: { contents: write }, steps: [{ uses: actions/checkout@v4 }] }
EOF
expect_reject "anchored flow job with write permissions and tag pin" "${tmp_dir}/explicit-key-flow" "forbidden write permission 'contents: write' in job 'build'"

mkdir -p "${tmp_dir}/space-colon-uses"
cat >"${tmp_dir}/space-colon-uses/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    container :
      image : ubuntu:latest
    steps:
      - uses : actions/checkout@v4
EOF
expect_reject "space-before-colon uses and container" "${tmp_dir}/space-colon-uses" "must be pinned by @sha256:<64-hex>"

mkdir -p "${tmp_dir}/expr-services"
cat >"${tmp_dir}/expr-services/ci.yml" <<'EOF'
name: CI
on: [push]
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    services: ${{ fromJSON('{"db":{"image":"postgres:latest"}}') }}
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd  # v5.0.1
EOF
expect_reject "expression-valued services map" "${tmp_dir}/expr-services" "services must be a static mapping"

mkdir -p "${tmp_dir}/decoy-comment"
cat >"${tmp_dir}/decoy-comment/ci.yml" <<'EOF'
name: CI
on: [push]
# decoy: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd # v5.0.1
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@93cb6efe18208431cddfb8368fd83d5badbf9bfd
EOF
expect_reject "decoy version comment on unrelated line" "${tmp_dir}/decoy-comment" "must carry a '# v...' version comment"

echo "[ok] workflow SHA pins, container digests, and permission boundaries verified"

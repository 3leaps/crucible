#!/usr/bin/env bash
# ci-fetch-canondocs.sh - Install digest-pinned canondocs for CI JCS cross-tests
#
# Downloads the canondocs release binary for one platform, requires its SHA-256
# to equal the single matching line in config/release/canondocs-ci-sha256.txt,
# verifies its reported version, and prints the installed binary path for
# THREELEAPS_CRUCIBLE_CANONDOCS_BIN.
#
# Usage: ci-fetch-canondocs.sh OS-ARCH DEST_DIR
#   OS-ARCH is e.g. linux-amd64, darwin-arm64, or windows-amd64.
#   DEST_DIR must be an existing, empty directory.

set -euo pipefail

die() {
    echo "error: $*" >&2
    exit 1
}

[[ $# -eq 2 ]] || die "usage: ci-fetch-canondocs.sh OS-ARCH DEST_DIR"
platform="$1"
dest="$2"
[[ "$platform" =~ ^[a-z0-9]+-[a-z0-9]+$ ]] || die "invalid platform '$platform'"
[[ -d "$dest" && ! -L "$dest" ]] || die "destination $dest must exist"
[[ -z "$(ls -A "$dest")" ]] || die "destination $dest must be empty"
dest="$(cd "$dest" && pwd -P)"

exe_ext=""
if [[ "$platform" == windows-* ]]; then
    exe_ext=".exe"
fi

root="$(git rev-parse --show-toplevel)"
pins="$root/config/release/canondocs-ci-sha256.txt"
[[ -f "$pins" && ! -L "$pins" ]] || die "missing $pins"

suffix="/canondocs-${platform}${exe_ext}"
matches="$(awk -v suffix="$suffix" 'substr($2, length($2) - length(suffix) + 1) == suffix' "$pins")"
[[ -n "$matches" && "$matches" != *$'\n'* ]] || die "expected exactly one pinned binary for $platform"
read -r digest ref <<<"$matches"
[[ "$digest" =~ ^[0-9a-f]{64}$ ]] || die "malformed digest for $ref"
[[ "$ref" =~ ^v((0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*))/(canondocs-[a-z0-9-]+(\.exe)?)$ ]] ||
    die "malformed release ref '$ref'"
version="${BASH_REMATCH[1]}"
asset="${BASH_REMATCH[5]}"
out_bin="$dest/canondocs${exe_ext}"

curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location \
    "https://github.com/3leaps/canondocs/releases/download/v${version}/${asset}" \
    --output "$out_bin"
if command -v sha256sum >/dev/null 2>&1; then
    actual="$(sha256sum "$out_bin" | awk '{print $1}')"
else
    actual="$(shasum -a 256 "$out_bin" | awk '{print $1}')"
fi
[[ "$actual" == "$digest" ]] || die "$asset digest $actual does not match pinned $digest"

chmod 755 "$out_bin"
[[ -f "$out_bin" && ! -L "$out_bin" ]] || die "download did not yield a regular canondocs binary"
"$out_bin" version | tr -d '\r' | grep -Fqx "canondocs ${version}" ||
    die "installed canondocs does not report ${version}"
printf '%s\n' "$out_bin"

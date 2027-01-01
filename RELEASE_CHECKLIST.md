# Release Checklist (3leaps/crucible)

3leaps/crucible is a standards repository: releases are **signed git tags** (`vX.Y.Z`) that mark
stable snapshots of documentation, schemas, and configuration. No binaries are shipped.

## Variables (Quick Reference)

Three groups. Set **Required** on every tag step. Set **Optional** only for
the behavior that line names. Every **Refused** name must be unset.

Required:

- `THREELEAPS_CRUCIBLE_RELEASE_TAG`: the release tag (e.g., `v0.2.1`), for every tag step
  (guard, tag, verify, push). Never derived from `VERSION`, `git describe`, or the branch.
- `THREELEAPS_CRUCIBLE_DECERNOR_BIN`: absolute path to the checker, decernor 0.1.8
  or newer, for every step that reads a committed pin or anchor (tag, verify, push,
  `release-stage`, `release-check-anchors`). The version guard does not need it. Must be a regular,
  executable, non-symlink file; there is no `PATH` fallback.
  See [`docs/security/README.md`](docs/security/README.md).
- `THREELEAPS_CRUCIBLE_GPG_HOMEDIR`: the signing keyring, for `release-tag`. An
  absolute path to a dedicated, non-symlink directory. The default GPG keyring is
  never used: an unset value, a path that resolves to the default keyring, or an
  inherited `GNUPGHOME` naming a different directory is refused. The default
  keyring is resolved two ways, compared as physical paths: `gpgconf`'s homedir
  and the `.gnupg` under the account home from the user database (`dscl` on
  macOS, `getent` elsewhere), not from `HOME`. If either cannot be resolved,
  the step stops. Use a throwaway keyring holding only the signing key, and
  remove it afterwards.
- `THREELEAPS_CRUCIBLE_PGP_KEY_ID`: the exact uppercase 40-hex signing subkey
  fingerprint with trailing `!` (`^[0-9A-F]{40}!$`), for `release-tag`. Must
  match the signing subkey in `docs/security/release-signing-keys.asc`; the
  default GPG key is never used.
- `THREELEAPS_CRUCIBLE_TAGGER_NAME`: tagger name stamped on signed tag objects,
  for `release-tag`. Never derived from `git config`; together with
  `THREELEAPS_CRUCIBLE_TAGGER_EMAIL`, `${THREELEAPS_CRUCIBLE_TAGGER_NAME} <${THREELEAPS_CRUCIBLE_TAGGER_EMAIL}>`
  must match `config/release/tagger-identity.txt` before signing.
- `THREELEAPS_CRUCIBLE_TAGGER_EMAIL`: tagger email stamped on signed tag objects,
  for `release-tag`. Never derived from `git config`; must match the email in
  `config/release/tagger-identity.txt` and a User ID email on
  `docs/security/release-signing-keys.asc` before signing.

Required for publication steps (`release-stage`, `release-publish`,
`release-verify-published` — ephemeral per-release shell variables, not required
by `release-tag`):

- `THREELEAPS_CRUCIBLE_RELEASE_RECORD`: absolute **file path outside** the
  repository checkout where `release-stage` writes the JSON pre-publication
  verification receipt (non-symlink; a writable file path, not a git SHA) and
  which `release-publish` and `release-verify-published` read back
  ([PDR-0010](docs/decisions/PDR-0010-verified-immutable-release-publication.md)).
  Place it inside a durable, operator-owned private (`0700`) directory outside
  shared world- or group-writable trees such as `/tmp` (the traversal walk
  rewrites macOS top-level `/tmp` and `/var` OS symlinks for OS-managed paths,
  not as a recommended shared receipt location). Every parent directory
  component must already exist as a real non-symlink directory, while the
  target JSON file itself must **not** exist before `make release-stage`
  (created exclusively with `O_CREAT | O_EXCL`).
- `THREELEAPS_CRUCIBLE_RELEASE_LATEST`: explicit `true` or `false` (no default).
- `THREELEAPS_CRUCIBLE_RELEASE_PRERELEASE`: explicit `true` or `false` (no default;
  cannot be `true` when `THREELEAPS_CRUCIBLE_RELEASE_LATEST=true`; `false` while
  `config/release/release-definition.json` `tag_pattern` admits only `vX.Y.Z`).

Optional:

- `THREELEAPS_CRUCIBLE_ALLOW_NON_MAIN`: set to `1` to allow tagging from non-main branch

Refused (unset every one of these; if any is set, even empty, every tag step
fails before it signs or pushes):

- `RELEASE_TAG`
- `THREELEAPS_CRUCIBLE_REQUIRE_TAG`
- `DECERNOR_BIN`
- Retired unprefixed aliases: `CRUCIBLE_RELEASE_TAG`, `CRUCIBLE_GPG_HOMEDIR`,
  `CRUCIBLE_PGP_KEY_ID`, `CRUCIBLE_TAGGER_NAME`, `CRUCIBLE_TAGGER_EMAIL`,
  `CRUCIBLE_ALLOW_NON_MAIN`, `CRUCIBLE_REQUIRE_TAG`, `CRUCIBLE_DECERNOR_BIN`

There is no precedence among these names. A refused name does not fall through
to a required one
([PDR-0008](docs/decisions/PDR-0008-release-public-identity-in-tree.md) §2.4).

The `THREELEAPS_CRUCIBLE_` prefix is the name of this repository's release
environment. These variables are not secrets and typically are not stored in
encrypted env bundles.

Install the checker from the digest pin rather than pointing at a copy found on `PATH`
(use `darwin_arm64` or `linux_amd64` to match the host; both are pinned):

```bash
decernor_dir="$(mktemp -d)"
export THREELEAPS_CRUCIBLE_DECERNOR_BIN="$(./scripts/release-fetch-decernor.sh darwin_arm64 "$decernor_dir")"
export THREELEAPS_CRUCIBLE_RELEASE_TAG="vX.Y.Z"   # type the intended tag
```

Type the tag rather than computing it: the guard then checks the stated intent against `VERSION`.

## Pre-Release

- [ ] `git status` is clean
- [ ] Quality gates pass: `make check`
- [ ] `CHANGELOG.md` updated (Unreleased → new section with date)
- [ ] CHANGELOG footer links synced (`make version-set V=X.Y.Z` updates `[unreleased]` and adds `[X.Y.Z]`)
- [ ] `docs/releases/vX.Y.Z.md` created
- [ ] `RELEASE_NOTES.md` updated (keep only latest 3 entries)
- [ ] `VERSION` matches the intended tag
- [ ] `package.json` `version` and the README version badge match VERSION
      (`make version-set V=X.Y.Z` writes both and fails when `jq` is missing;
      `make release-guard-release-surfaces` rejects a stale value)
- [ ] All changes committed and pushed to main
- [ ] CI is green on main **for the exact commit you will tag**. Take the
      commit from `git rev-parse HEAD` on an up-to-date `main` and require a
      completed, successful `Check` push run for that commit. An empty result
      means the run has not started or finished: the step stays pending.
  ```bash
  sha="$(git rev-parse HEAD)"
  gh run list --workflow check.yml --branch main --event push --commit "${sha}" \
    --json status,conclusion,headSha \
    --jq '.[] | select(.status == "completed" and .conclusion == "success")'
  ```
- [ ] The live version-tag ruleset matches the **full** publication policy,
      including bypass actors (run with the maintainer credential used for
      release administration), and record the result. The release workflow
      cannot see bypass actors, so this run is the bypass-actors check:
  ```bash
  make release-guard-tag-ruleset
  ```
  If this step, or `make release-tag`, reports that it could not read the
  ruleset from GitHub, the credential `gh` is using was rejected or lacks
  access; the ruleset itself was not checked. `gh` uses `GH_TOKEN` or
  `GITHUB_TOKEN` when either is set, and its stored login otherwise. A token
  can be set without your noticing, for example by a per-directory environment
  such as a direnv `.envrc`. Check with `gh auth status` in the same
  environment. To use the stored login for one
  command without changing your shell:
  ```bash
  env -u GH_TOKEN -u GITHUB_TOKEN make release-guard-tag-ruleset
  ```
- [ ] No retired release variable is exported in the release shell (any one, even
      empty, fails every tag step):
  ```bash
  env | grep -E '^(RELEASE_TAG|DECERNOR_BIN|CRUCIBLE_[A-Z_]+|THREELEAPS_CRUCIBLE_REQUIRE_TAG)=' \
    && echo "unset the variables above" || echo "[ok] no retired variables"
  ```
- [ ] The committed anchors match the committed public exports under the checker:
  ```bash
  make release-check-anchors
  ```
- [ ] Guard: immutable releases are enabled on `3leaps/crucible` (pre-tag
      read-only guard so a disabled setting is caught before tagging; this
      setting is a guard, not adoption evidence — `release-publish` verifies
      `.immutable == true` on the published release object):
  ```bash
  gh api repos/3leaps/crucible/immutable-releases --jq .enabled
  ```
- [ ] Remote-authority evidence (PDR-0010 §§2 and 5): retain evidence of which
      actors and credentials can mutate drafts or publish releases on
      `3leaps/crucible` during the ceremony (including any automation credentials
      with residual release-write capability) and confirm no concurrent publisher
      is running.
- [ ] Guard: the explicit tag matches `VERSION`:
  ```bash
  make release-guard-tag-version   # requires THREELEAPS_CRUCIBLE_RELEASE_TAG
  ```
- [ ] Dry ceremony, before anything is signed. Run each command below. Each
      command must **fail**, and the failure text must include the quoted
      string on that line. If a command succeeds, stop. That success is a
      defect:
  ```bash
  env -u THREELEAPS_CRUCIBLE_RELEASE_TAG make release-tag        # "THREELEAPS_CRUCIBLE_RELEASE_TAG is required"
  RELEASE_TAG="${THREELEAPS_CRUCIBLE_RELEASE_TAG}" make release-tag   # "retired or unprefixed release variable set"
  THREELEAPS_CRUCIBLE_DECERNOR_BIN=decernor make release-tag    # "must be an absolute path"
  ```

### Release surfaces

The aggregated notes, the detailed note, and the changelog are hand-maintained
and can each fall behind `VERSION` without any other check failing. This guard
asserts they moved together, and runs as part of `make check`:

```bash
make release-guard-release-surfaces
```

It checks that `RELEASE_NOTES.md` leads with the current version, that
`docs/releases/vX.Y.Z.md` exists, that `CHANGELOG.md` carries the version's
section, defines its compare link, and points `[unreleased]` at it, that
`package.json` carries the version, and that the README badge names it.

What stays a manual review: **which** entries `RELEASE_NOTES.md` retains, and the
content of what is kept. The guard asserts the surface is current, not that its
contents are right.

## Tagging (Signed Tag Required)

### 1. Set up GPG environment

```bash
# Enable pinentry prompts
export GPG_TTY="$(tty)"
gpg-connect-agent updatestartuptty /bye

# Point to the dedicated signing keyring and explicit signing identity (required; never derived)
export THREELEAPS_CRUCIBLE_GPG_HOMEDIR="/absolute/path/to/throwaway-signing-keyring"
export THREELEAPS_CRUCIBLE_PGP_KEY_ID="DAB70DD758911B26BB45A08C3B75AC591449DEBE!"
export THREELEAPS_CRUCIBLE_TAGGER_NAME="3 Leaps Infosec Team"
export THREELEAPS_CRUCIBLE_TAGGER_EMAIL="infosec@3leaps.net"

# Verify key is available
GNUPGHOME="${THREELEAPS_CRUCIBLE_GPG_HOMEDIR}" gpg --list-secret-keys --keyid-format=long
```

### 2. Create the signed tag (with safety checks)

```bash
make release-tag
```

The script performs these safety checks before creating the tag:

- Explicit inputs: `THREELEAPS_CRUCIBLE_RELEASE_TAG` and `THREELEAPS_CRUCIBLE_DECERNOR_BIN` are
  set and valid, the tag matches `VERSION`, and no retired variable is set
- The signing keyring is dedicated (see Variables)
- Signing uses OpenPGP through the `gpg` on `PATH`: the signing command pins
  `gpg.format`, `gpg.program` and `gpg.openpgp.program`, so a configured value
  such as a global `gpg.program` wrapper is reported and overridden, not
  refused. The step stops only if the pin would not take effect
- The committed pins at `HEAD` match their anchors under the designated checker
- Live `Tag Publish Protection` ruleset matches the required policy
- Canonical publication-policy fingerprint is embedded in the signed tag
- Tag format validation (`vMAJOR.MINOR.PATCH`)
- Clean working tree required
- Must be on `main` branch (set `THREELEAPS_CRUCIBLE_ALLOW_NON_MAIN=1` to override)
- Tag must not already exist
- GPG signing key availability verified
- Automatic signature verification after creation

### 3. Verify the signed tag (optional manual check)

```bash
make release-verify-tag
# or:
git tag -v "${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
```

Expected output includes:

- `gpg: Signature made ...`
- `gpg: Good signature from ...`

The annotated tag must also carry the policy fingerprint produced by the full
pre-tag guard:

```bash
git cat-file tag "${THREELEAPS_CRUCIBLE_RELEASE_TAG}" | grep '^Tag-Publish-Policy-SHA256: '
```

### 4. Push

The release commit is already on `main`. Push only the tag:

```bash
make release-push-tag
```

This verifies the local signature, requires the tagged commit to be on `main`
and the remote tag to be absent, pushes the tag ref, and confirms the remote tag
object (and GitHub's verified flag, when `gh` is available).

**Transport.** Every remote call (fetch, tag check, push, confirm) uses
`https://github.com/3leaps/crucible.git`, never `origin`, so the tag ref lands
under the identity CI verifies. The only credential is the `GH_TOKEN` that
direnv loads from the `.envrc` above the repository, passed through
`gh auth git-credential`; every other credential helper is cleared, and an
inherited `GH_TOKEN` or `GITHUB_TOKEN` is dropped first. git runs with an empty
home directory and no global or system configuration, so a `.netrc`, a stored
credential or a global username is never sent, and without proxy variables
(`https_proxy`, `all_proxy` and the rest, any case), `GIT_SSL_*`, `GIT_PROXY_*`
or curl tracing in its environment. The push stops before
contacting GitHub when no `.envrc` above the repository loads, when it sets no
token, or when the remaining configuration (repository, or `GIT_CONFIG_*` in
the environment) carries a `url.*.insteadOf`, `url.*.pushInsteadOf`,
`http.*.extraHeader`, `http.*.cookieFile`, `http.*.proxy`,
`http.*.proxyAuthMethod`, `http.*.sslVerify`, `http.*.sslCAInfo`,
`http.*.sslCAPath`, `http.*.sslCert`, `http.*.sslKey`, `http.*.sslBackend` or
`credential.*.username` setting; the refusal names only the kind of setting
and its scope. A failed fetch or remote read is an error. Do not retry over
`origin`, SSH or a stored `gh` login.

**Expect a bypass notice.** After `make release-push-tag`, read the output
before you treat the tag as pushed.

The notice is present when the push output reports bypassed rule violations
for the tag ref ("creations being restricted"). Tag creation is restricted by
the `Tag Publish Protection` ruleset. The maintainer
push uses the organization-admin bypass
([PDR-0004](docs/decisions/PDR-0004-release-publication-gate.md)), so the
notice is the expected result.

The notice is absent when the push prints no bypass line. The ruleset did
not apply. Stop, and check the ruleset before the release proceeds.

## Post-Release (PDR-0010 Tag-Only Publication Ceremony)

Starting with `v0.2.15`, `3leaps/crucible` uses the tag-only (`assets: []`)
[PDR-0010](docs/decisions/PDR-0010-verified-immutable-release-publication.md)
publication ceremony (`config/release/release-definition.json`). `.github/workflows/release.yml`
is strictly **read-only** (`verify` and `verify-signature` only); it does not
publish the release. Releases through `v0.2.14` were published under
[PDR-0004](docs/decisions/PDR-0004-release-publication-gate.md).

### 1. Confirm the read-only Release verification run succeeded

Confirm that `release.yml` started for the pushed tag and that both read-only
jobs (`verify` and `verify-signature`) completed with `success`. Filter by tag
at the API (`--branch`) and treat a non-zero exit as a query error rather than
"no run":

```bash
if runs="$(gh run list --workflow release.yml --event push \
  --branch "${THREELEAPS_CRUCIBLE_RELEASE_TAG}" \
  --json databaseId,headBranch,status,conclusion,url)"; then
  printf '%s\n' "$runs" | jq '.'
  run_id="$(printf '%s\n' "$runs" | jq -r '.[0].databaseId // empty')"
  if [ -n "$run_id" ]; then
    gh run view "$run_id" --json jobs \
      --jq '.jobs[] | {name, status, conclusion}'
  else
    echo "no release.yml run found for ${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
  fi
else
  echo "release.yml query failed (inspect gh error above; do not treat as no run)" >&2
fi
```

Expected jobs: `verify` and `verify-signature`, each with `status: "completed"`
and `conclusion: "success"`.

### 2. Stage and verify the draft release (`STAGED_UNPUBLISHED`)

Confirm `gh` is authenticated with the maintainer credential that holds
release-write (`contents: write`) access to `github.com/3leaps/crucible`
(`gh auth status`; ensure no conflicting `GH_HOST` or `GH_ENTERPRISE_TOKEN` is
set).

Before running `make release-stage`, export the ephemeral per-release
publication variables in the same shell alongside
`THREELEAPS_CRUCIBLE_RELEASE_TAG` and `THREELEAPS_CRUCIBLE_DECERNOR_BIN`
(`make release-stage` runs `scripts/verify-pinned-tag.sh`, so re-export
`THREELEAPS_CRUCIBLE_DECERNOR_BIN` via `./scripts/release-fetch-decernor.sh` as
shown under `Variables` if starting from a new shell).
`THREELEAPS_CRUCIBLE_RELEASE_RECORD` is an absolute **output file path outside
the repository checkout** where `release-stage` writes the JSON baseline receipt
(not a git SHA). Create a fresh, private (`0700`) per-release directory for it
under an existing, durable, operator-owned non-symlink parent directory (off
shared world- or group-writable trees such as `/tmp`), verifying physical
non-symlink resolution before `mkdir -m 0700` and chaining `&&` so an
interactive paste stops immediately if parent validation or fresh directory
creation fails (if resuming a failed stage before the JSON receipt was written,
verify that same operator-owned `0700` directory and run `make release-stage`
without re-running `mkdir`). Do **not** `touch` or pre-create the JSON file
itself (`release-stage` creates it exclusively and refuses an existing file).
Keep the exact same values exported for `make release-publish` and
`make release-verify-published`:

```bash
# Keep THREELEAPS_CRUCIBLE_DECERNOR_BIN exported from Tagging (see Variables to re-fetch in a new shell)
export THREELEAPS_CRUCIBLE_RELEASE_TAG="vX.Y.Z"
record_parent="/absolute/operator-owned/parent"
record_dir="${record_parent}/crucible-${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
export THREELEAPS_CRUCIBLE_RELEASE_RECORD="${record_dir}/crucible-${THREELEAPS_CRUCIBLE_RELEASE_TAG}.record.json"
export THREELEAPS_CRUCIBLE_RELEASE_LATEST="true"       # false for backport
export THREELEAPS_CRUCIBLE_RELEASE_PRERELEASE="false"  # tag_pattern admits vX.Y.Z only
[ -d "${record_parent}" ] && [ ! -L "${record_parent}" ] && \
  [ "$(cd -P -- "${record_parent}" && pwd)" = "${record_parent}" ] && \
  mkdir -m 0700 "${record_dir}" && \
  make release-stage
```

`make release-stage` verifies the local and remote annotated tag, loads
`config/release/release-definition.json` (`assets: []`) and
`docs/releases/${THREELEAPS_CRUCIBLE_RELEASE_TAG}.md` from the tagged commit,
creates (or safely resumes) a draft release with `--verify-tag`, reads back the
draft to assert zero attached assets and exact release-notes bytes, writes the
baseline verification record exclusively, and reports `OUTCOME: STAGED_UNPUBLISHED`.

### 3. Publish and verify immutable state (`PUBLISHED_VERIFIED`)

With the exact same environment variables (and baseline record path), publish:

```bash
make release-publish
```

`make release-publish` re-checks the draft and tag binding against the baseline
record, publishes the release with explicit `--latest` and `--prerelease`, then
verifies `draft: false`, `immutable: true`, zero attached assets, exact notes
digest, `releases/latest`, and `gh release verify` attestation (zero
`verify-asset` calls). It writes a separate post-publication observation file
beside the baseline record without mutating the baseline.

- [ ] Verify tag appears on GitHub: https://github.com/3leaps/crucible/tags
- [ ] Verify the read-only `release.yml` run for `${THREELEAPS_CRUCIBLE_RELEASE_TAG}`
      succeeded across `verify` and `verify-signature`
- [ ] Verify `make release-stage` reported `OUTCOME: STAGED_UNPUBLISHED` and wrote
      the external baseline record
- [ ] Verify `make release-publish` reported `OUTCOME: PUBLISHED_VERIFIED`
      (`draft: false`, `immutable: true`, `assets: 0`, `gh release verify` PASS)
- [ ] Verify the published release is reachable and its notes render correctly:
      `https://github.com/3leaps/crucible/releases/tag/${THREELEAPS_CRUCIBLE_RELEASE_TAG}`

### Triage: ceremony outcomes and workflow failures

- **No `release.yml` run started**: confirm the tag ref exists on GitHub via the
  repository-qualified API (`gh api "repos/3leaps/crucible/git/ref/tags/${THREELEAPS_CRUCIBLE_RELEASE_TAG}" --jq '{ref: .ref, type: .object.type, sha: .object.sha}'`),
  matches `v*`, and GitHub Actions is enabled.
- **Failed `release.yml` run (`verify` or `verify-signature`)**: inspect logs
  (`gh run view "$run_id" --log-failed`). Do not stage or publish until the
  underlying defect is resolved.
- **`STAGED_UNPUBLISHED`**: normal output of `make release-stage`, not a
  completed release. Proceed with `make release-publish`.
- **`PRE_PUBLISH_MISMATCH`**: the draft or tag binding changed after staging.
  Nothing was published; investigate the discrepancy before taking explicit
  recovery action. Never overwrite the baseline verification record.
- **`PUBLICATION_FAILED`**: publish failed or readback confirmed the release
  remains `draft: true`. Nothing was published; inspect the error and remote
  draft state before retrying.
- **`PUBLICATION_UNRESOLVED`**: a publish request or state readback failed or
  returned inconclusive data, so the ceremony cannot confirm whether the release
  is published or still a draft (on early unresolved paths an observation file
  may not be written). A named maintainer owns recovery: inspect the exact
  release ID (`gh api repos/3leaps/crucible/releases/<release_id>`) and any
  retained observation file before taking action. If published, run
  `make release-verify-published` against the original baseline record; if still
  draft, inspect and retry `make release-publish`.
- **`PUBLISHED_VERIFICATION_FAILED`**: the release is confirmed published
  (`draft: false`), but one or more post-publication checks failed (for example,
  `immutable != true`, unexpected asset, or unavailable/invalid `gh release
verify` attestation). Inspect the retained post-publication observation file.
  If attestation verification failed only due to a transient GitHub outage,
  re-run `make release-verify-published` against the same baseline record. Never
  delete and recreate the release as a routine repair.

### Verify tag signature (optional manual check)

The read-only release workflow verifies this on tag push; these commands are for
local diagnosis.

**Local git** (most reliable):

```bash
git fetch https://github.com/3leaps/crucible.git 'refs/tags/*:refs/tags/*'
git tag -v "${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
# needs THREELEAPS_CRUCIBLE_DECERNOR_BIN (see Variables)
./scripts/verify-pinned-tag.sh "${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
```

Tags up to and including `v0.2.0` predate the current pin layout; verify one of
those with the `scripts/verify-pinned-tag.sh` from that tag's own commit.

**GitHub API** (CI-friendly):

```bash
TAG_SHA=$(gh api "repos/3leaps/crucible/git/ref/tags/${THREELEAPS_CRUCIBLE_RELEASE_TAG}" --jq .object.sha)
gh api repos/3leaps/crucible/git/tags/$TAG_SHA --jq .verification
```

**GitHub Web UI note**: A green "Verified" badge only appears if:

1. The signing public key is uploaded to the GitHub account
2. The tagger email matches a verified email on that account

Otherwise GitHub may show "Unverified" even though `git tag -v` succeeds locally.

## Release-key rotation

The release workflow verifies only tags that `scripts/verify-pinned-tag.sh`
accepts (PDR-0008, PDR-0010); publication is performed separately by the
maintainer ceremony. It reads these files from the tagged commit, not the
working tree, and verifies the anchors with the digest-pinned designated checker:

| File                                     | Holds                                                                  |
| ---------------------------------------- | ---------------------------------------------------------------------- |
| `docs/security/release-signing-keys.asc` | Public primary plus exactly one signing subkey                         |
| `docs/security/crucible-minisign.pub`    | Minisign public pin (shared 3leaps key; signs no crucible asset today) |
| `keys/expected-fingerprints.txt`         | `gpg <primary fingerprint>` then `minisign <sha256 of key blob>`       |
| `keys/expected-fingerprints.ndjson`      | The checker's fingerprint records for the same two keys                |
| `config/release/tagger-identity.txt`     | Required tagger name and email                                         |
| `config/release/decernor-ci-sha256.txt`  | Digest of each checker archive CI or the ceremony downloads            |

The tag must carry one good, unexpired signature by the pinned signing subkey.
`make release-verify-tag` runs the same check locally. The key exports are the
same bytes across 3leaps repositories; copy them from a sibling rather than
re-exporting. The anchors are never copied or typed: derive them from the
committed exports with the checker. When the release key rotates:

- [ ] Replace the exports, delete both anchor files, and re-derive them with
      `./scripts/release-derive-anchors.sh --write` (it derives twice and refuses
      to overwrite), all in one reviewed PR merged **before** pushing the first
      tag signed by the new key (a stale pin fails closed: the release stays
      unpublished and `verify-signature` is red)
- [ ] Upload the new public key to the maintainer GitHub account (keeps the
      secondary account-linkage assertion and the Verified badge green)
- [ ] The verifier accepts exactly one signing subkey, so the pin switches
      in the same PR; tags already pushed under the old key are unaffected
- [ ] Keep the retired minisign pin committed under a retired name with the tag
      range it signed (PDR-0008 §2.8)

### Checker upgrade

The checker archive is pinned by digest in `config/release/decernor-ci-sha256.txt`,
one line per platform. To move to a newer decernor release, verify the release's
`SHA256SUMS` with its minisign signature against `docs/security/crucible-minisign.pub`,
then replace the lines (same version on every line) in a reviewed PR.
`scripts/release-fetch-decernor.sh` installs exactly one pinned archive per
platform and refuses any digest mismatch before extraction
(`scripts/test-release-fetch-decernor.sh` proves it, offline, in `make test`).

**Expiry is rotation you did not schedule.** A pinned key that passes its
expiration date fails verification exactly as a missing pin does — the release
stays unpublished and the job is red — but nothing prompts it first. Check the
remaining life of the pinned material periodically, and refresh the pin before
it lapses rather than after a release blocks:

```bash
gpg --show-keys docs/security/release-signing-keys.asc | grep -E "^(pub|sub)"
```

Each line ends with `[expires: YYYY-MM-DD]` where an expiry is set. The signing
subkey — the one marked `[S]` — is what gates publication.

## Rollback

Version tags are protected against deletion and update, and a published release
is immutable: its tag is not moved, deleted or reused. Roll back by publishing a
corrective release (a new patch version) that reverts the change:

```bash
git revert <commit-hash>
```

Remote-tag and draft cleanup applies **only** after the named maintainer
confirms the exact release ID is still `draft: true` and publication never
occurred. If the release is published (even if `immutable: false`) or
`PUBLICATION_UNRESOLVED`, preserve the release and tag and reconcile state
before any destructive action (PDR-0010 §4). When cleaning up a confirmed
unpublished draft and tag, delete the leftover draft **before** deleting the
tag (the delete command resolves the draft by tag):

```bash
gh release delete "${THREELEAPS_CRUCIBLE_RELEASE_TAG}" --repo github.com/3leaps/crucible --yes
```

Remote-tag deletion needs an organization administrator to exercise the protected-tag bypass
explicitly, and, like every remote call here, uses the explicit repository URL,
never `origin`:

```bash
git push https://github.com/3leaps/crucible.git --delete "refs/tags/${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
git tag -d "${THREELEAPS_CRUCIBLE_RELEASE_TAG}"
```

## Release Tooling Reference

### Make Targets

| Target                                | Purpose                                             |
| ------------------------------------- | --------------------------------------------------- |
| `make release-tag`                    | Create signed git tag with all safety checks        |
| `make release-verify-tag`             | Verify an existing signed tag and its anchors       |
| `make release-push-tag`               | Verify, push and confirm the signed version tag     |
| `make release-stage`                  | Stage and verify tag-only draft release (PDR-0010)  |
| `make release-publish`                | Publish verified draft and verify immutable state   |
| `make release-verify-published`       | Re-verify published release against baseline record |
| `make release-check-anchors`          | Re-derive anchors with the checker and compare      |
| `make release-guard-tag-version`      | Verify the explicit tag matches VERSION             |
| `make test-release-identity`          | End-to-end identity controls (gpg + checker)        |
| `make release-guard-tag-ruleset`      | Verify live version-tag publication policy          |
| `make release-guard-release-surfaces` | Verify release notes and changelog match VERSION    |

### Scripts

All scripts are in `scripts/` and can be run directly if needed.

**`scripts/release-tag.sh`** - The primary release script. Safety checks:

1. Refuses retired variables; requires the explicit tag and checker
2. Validates tag format (`vMAJOR.MINOR.PATCH`) and that it matches `VERSION`
3. Ensures working tree is clean (no uncommitted changes)
4. Ensures on `main` branch (override with `THREELEAPS_CRUCIBLE_ALLOW_NON_MAIN=1`)
5. Ensures tag doesn't already exist
6. Verifies the committed pins at `HEAD` against their anchors with the checker
7. Validates the complete live ruleset, including bypass actors
8. Embeds the canonical policy fingerprint in the tag message
9. Verifies GPG signing key is available
10. Creates signed annotated tag
11. Automatically verifies signature after creation

**`scripts/release-guard-tag-version.sh`** - Version consistency check:

- Requires `THREELEAPS_CRUCIBLE_RELEASE_TAG` and compares it against the `VERSION` file
- Never falls back to `git describe`; a missing tag is an error
- Exits 0 if match, exits 1 if mismatch

**`scripts/release-env.sh`** - Explicit release inputs, sourced by every tag step:

- Refuses retired and unprefixed variables
- Requires the canonical tag from `THREELEAPS_CRUCIBLE_RELEASE_TAG`
- Binds the checker from `THREELEAPS_CRUCIBLE_DECERNOR_BIN` with identity and
  minimum-version checks; no `PATH` fallback
- Requires a dedicated signing keyring, refusing the default keyring by
  either resolution
- Refuses a non-OpenPGP or non-`gpg` signing configuration
- Requires explicit `THREELEAPS_CRUCIBLE_TAGGER_NAME`,
  `THREELEAPS_CRUCIBLE_TAGGER_EMAIL`, and `THREELEAPS_CRUCIBLE_PGP_KEY_ID`
  (`^[0-9A-F]{40}!$`) matching `config/release/tagger-identity.txt` and the
  signing subkey in `docs/security/release-signing-keys.asc` before `gpg` runs
- Runs each push-step remote call against the explicit URL with only the org
  token (see Push)

**`scripts/release-guard-tag-ruleset.sh`** - Publication-boundary check:

- Resolves `Tag Publish Protection` by name through the GitHub API
- Requires an active repository ruleset covering only `refs/tags/v*`
- Requires creation, update, deletion, and non-fast-forward protection
- Default mode requires the sole bypass to be organization administrators in
  `always` mode
- `--print-attestation` performs the full check and emits the canonical policy
  fingerprint for the signed tag
- `--read-only` checks the fields a read-only credential can see (name,
  repository, target, enforcement, ref conditions, rules). A bypass list that
  is null or empty is reported as not visible and not checked, never as a
  match; a visible list must be exactly the expected one, and only then is a
  match reported
- `--verify-tag-attestation` requires the signed tag object to carry the exact
  expected full-policy fingerprint
- Fails closed on missing, duplicate, malformed, or unexpected policy data
- Full mode requires authenticated `gh` access sufficient for complete ruleset
  validation; read-only mode requires repository metadata access

**`scripts/release-verify-tag.sh`** - Signature verification:

- Runs the pinned-key and anchor check (`scripts/verify-pinned-tag.sh`) on
  `THREELEAPS_CRUCIBLE_RELEASE_TAG`
- Imports only the committed pin into a throwaway keyring; never reads the
  default keyring or an ambient `GNUPGHOME`

---

_Adapted from established release-process patterns._

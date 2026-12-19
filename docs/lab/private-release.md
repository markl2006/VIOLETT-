# Publish a private-use Mac source update

The [private release workflow](../../.github/workflows/lab-private-release.yml)
serves Macs that were locally built with the `private-updates` feature and
a reviewed public key. The Mac verifies signed sources and builds Rust
locally using prepared offline dependencies. This path requires no Apple
Developer ID certificate or notarization credentials. The
[Developer ID release](updates.md) and [Windows agent release](agent-release.md)
have separate workflows, keys and tags.

**Private use describes the installation model.** GitHub release assets,
the source code, tag and notes must be publicly readable without credentials.
Review all of them for public distribution. Never include credentials or personal
data. The private workflow leaves GitHub Latest available to the Developer ID
channel and has no fallback to that channel.

## Establish trust once

1. Review the checkout, pinned actions, npm lockfile and Tauri CLI. On a trusted
   Mac with Node 24, run this from the repository root in a private terminal.
   Use a strong password at the prompt. The directory creation fails if it
   already exists, protecting existing keys.

```sh
(
  set -eu
  umask 077
  cd apps/lab
  npm ci --ignore-scripts --no-audit --no-fund
  keys="$HOME/violett-private-mac-signing"
  mkdir "$keys"
  ./node_modules/.bin/tauri signer generate --write-keys "$keys/private.key"
  shasum -a 256 "$keys/private.key.pub"
)
```

2. Back up the encrypted key and password separately. Keep them outside
   checkouts, logs, screenshots and chat. Independently compare the public
   file fingerprint and review the single base64 line from `private.key.pub`
   in [private-updater.pub](../../apps/lab/src-tauri/private-updater.pub).
   The private signing key must be distinct from the public Mac updater key.
   A blank pin disables private updates and publishing. A first installation or
   a replacement trust anchor requires a separately reviewed local build.
3. Require review, passing checks and branch protection on `main`. Protect
   `lab-private-v*` tags against changes and deletion while permitting creation
   by the release workflow. An administrator must enable
   [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)
   and confirm the setting before dispatch. The
   [settings endpoint](https://docs.github.com/en/rest/repos/repos#check-if-immutable-releases-are-enabled-for-a-repository)
   requires administrator read access. The workflow has limited permissions and
   checks the published release's immutable flag afterward. A mutable release
   cannot be installed.
4. Create the [GitHub environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
   `lab-private-release`. Under **Selected branches and tags**, allow exactly
   the branch `main` and no tags. Configure required reviewers, enable
   **Prevent self-review** and disable administrator bypass. Put these values
   only in this environment.

| Type | Name | Value |
| --- | --- | --- |
| Variable | `LAB_PRIVATE_UPDATER_PUBLIC_KEY` | Same base64 public key as the reviewed pin, without a line break |
| Secret | `LAB_PRIVATE_SIGNING_KEY` | Complete encrypted Tauri `private.key` file contents |
| Secret | `LAB_PRIVATE_SIGNING_PASSWORD` | Password for this key |

## Review and dispatch

1. Choose a higher stable version in this channel, for example `0.5.0`.
   Update the app version in `package.json`, `package-lock.json`, `Cargo.toml`,
   `Cargo.lock` and `tauri.conf.json`. Review the plain-text
   [release notes](../../apps/lab/RELEASE_NOTES.md), up to 8,192 UTF-8 bytes.
   Review all Rust and frontend changes, lockfiles, workflows and build inputs
   before approving the exact commit. The installed
   [source policy](../../apps/lab/src-tauri/src/private.rs) allows only the app
   version to vary in the Cargo files and Tauri configuration. Changes to
   dependencies, `build.rs`, IPC permissions or the pinned key require another
   reviewed local setup.
2. At the tip of protected `main`, choose **Actions → VIOLETT Lab private Mac
   source release → Run workflow**. Select `main` and enter the reviewed full
   lowercase commit SHA as `approved_sha`. The workflow rejects reruns.
3. A read-only job checks the exact main commit and builds the React frontend
   with locked dependencies. It hashes the uncompressed archive containing
   those compiled files and the commit's source blobs. The signing, verification
   and publication jobs independently rebuild those bytes using the same run's
   artifact ID. Each download requires a matching artifact digest.
4. An independent reviewer checks the SHA, build result, key, environment and
   immutable-release setting before approving signing. The isolated signing
   job checks the [approval record](https://docs.github.com/en/rest/actions/workflow-runs#get-the-review-history-for-a-workflow-run)
   and installs the locked CLI with npm lifecycle scripts disabled. Only the
   two [Tauri signing steps](https://v2.tauri.app/reference/cli/#signer-sign)
   receive credentials. Each signature binds the filename and app version.
5. The macOS verification job compares the archive with the approved files
   and checks both signatures through `verify-private`. It also builds the native
   app offline, ad hoc signs the local output and verifies its identity. It
   never opens or distributes that local app. Only after verification
   does the publish job obtain write permission. It rechecks approval and main,
   reserves a new `lab-private-vX.Y.Z` tag, creates a draft and verifies every
   uploaded size and SHA-256. Both release requests set `make_latest` to
   `"false"`. Inspect the final target SHA, immutable status and assets before
   offering the update.

A failure can leave a reserved tag, draft or published release. Inspect the
run and GitHub state before retrying. Preserve the evidence, resolve the cause
and use a new reviewed version. This workflow never replaces tags, overwrites
assets or publishes an existing draft.

## Release contents

| Asset | Contents |
| --- | --- |
| `VIOLETT-Lab-source.tar.gz` | Gzip-compressed USTAR source and compiled frontend, up to 32 MiB |
| `VIOLETT-Lab-source.tar.gz.sig` | Detached Tauri signature over the archive |
| `lab-private.json` | Version, notes, UTC timestamp, commit, protocol and Landscape v1, archive size and SHA-256, identical Darwin URLs and archive signatures for both CPU architectures |
| `lab-private.json.sig` | Detached Tauri signature over the exact metadata bytes |

The archive contains only regular files with mode `0644`, up to 512 entries,
16 MiB each and 64 MiB total content. Paths are relative to the repository
root. The [packaging helper](../../scripts/lab_private_release.py) admits
only the following files.

- `apps/lab/dist/index.html` and compiled `apps/lab/dist/assets/*.{js,css}`
- Rust files under `apps/lab/src-tauri/src/`
- `Cargo.toml`, `Cargo.lock`, `build.rs`, `private-updater.pub`,
  `tauri.conf.json`, the five reviewed permission TOMLs, `icons/icon.png`
  and `icons/icon.icns` under `apps/lab/src-tauri/`
- `benchmarks/standardized/manifests.json`

## Offline policy checks

From the reviewed repository root with Python 3.11 or newer, run

```sh
python3 -B -m unittest discover -s tests -p 'test_lab_private_release.py' -v
```

These tests use synthetic Git objects, placeholder signatures, temporary files
and an in-memory GitHub API. Cryptographic verification runs separately in Rust.
A passing test suite does not establish that GitHub protection is configured
or that a real Mac can complete an update.

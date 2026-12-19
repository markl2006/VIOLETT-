# Developer ID updates for VIOLETT Lab on macOS

Lab 0.5.0 also supports [Update Everything and private local builds](private-updates.md).
This guide covers the separate Developer ID channel. Each build uses one
channel, with no automatic fallback or trust transfer.

## What is enabled

Lab 0.3.0 introduced the signed Mac updater. Lab 0.4.0 adds support for
[supervised Windows updates](windows-agent-updates.md). A blank Mac public key deliberately
disables checks and the release job. There is no production key or release
in this change. Existing 0.2.1 and development installs need a
[first signed installation](#first-signed-installation). Later releases can
update in place. Keep the application named `VIOLETT Lab.app` under
`~/Applications` or `/Applications`. Run one copy at a time.

1. Choose **Updates** in the sidebar to see the installed version. Choose
   **Check for Updates** to contact GitHub. Startup reads only local updater
   configuration. An error, missing feed or missing key never counts as current.
2. Read the signed notes and the Windows protocol notice. A disconnected PC
   has unknown compatibility. A v1 agent without Landscape supports the three
   original suites. A protocol mismatch can prevent remote operations.
   [Windows changes](windows-agent-updates.md) require either the combined
   **Update Everything** confirmation or a Windows-only approval in Tests.
3. Save edits, wait for active work to complete and let reports sync. Select
   **Update & Restart**, then approve the version in the native confirmation.
   Canceling leaves the app in place. A failed or expired selection requires
   another check. Keep Lab open during verification and replacement.
4. After restart check the version, reopen a saved report and inspect the
   connection in **Tests**. If restart fails, open the installed application
   manually. A failed signature check warrants investigation. Never work around
   a verification error by removing quarantine, disabling Gatekeeper or
   accepting another public key from a release.

## Trust and data boundaries

The [native commands](../../apps/lab/src-tauri/src/updates.rs) are the
only Mac update operations available to the main window. There are no plugin
updater, process, shell, network or filesystem permissions for the renderer.
The existing CSP still blocks direct web requests. GitHub discovery, candidate
plans, the agent bearer and updater authority are separate.

- The updater fetches `lab-macos.json` and `lab-macos.json.sig` from
  `https://github.com/markl2006/VIOLETT-/releases/latest/download/`.
  This public stable channel requires anonymous HTTPS reads. It sends no
  credentials or agent state and uses no system proxy. Only the pinned
  repository download path and GitHub release asset hosts are allowed during
  redirects. GitHub sees the IP and updater user agent. The feed follows the
  repository-wide Latest release. Coordinate other products so their releases
  do not take over Latest. A missing manifest fails closed.
- The [shared verifier](../../apps/lab/src-tauri/src/release.rs) authenticates
  the exact JSON bytes before parsing. The signed record binds notes, UTC
  date, engine commit, both platform entries, package size, SHA-256 and
  signature, protocol and Landscape extension. Limits are 32 KiB for metadata,
  4 KiB per signature, 8 KiB for notes and 128 MiB for the download. Tauri CLI
  signatures must carry the matching file and app version. Only newer stable
  semantic versions qualify. This protects against replacement and downgrade.
  A party withholding newer releases can still prevent discovery.
- A ten-minute, one-use token identifies an in-memory preview. Installation
  fetches and verifies it again, compares the exact manifest digest and
  requires a native confirmation. A release changing during a check can
  produce a safe refusal. The native client supplies bounded bytes to
  [Tauri's updater](https://v2.tauri.app/plugin/updater/) using
  `restore_update`, `verify` and `install`. Both Darwin targets point to the
  same universal archive. A fresh private directory lets Lab inspect the
  archive, identifier, executable, version, both CPU slices and Apple signature
  before Tauri revalidates and swaps the bundle. Links, special files,
  unexpected roots and oversized archives are rejected. The installed and
  incoming Developer ID signatures must be from the same Apple team.
- No archive migration, account change or credential rotation is involved.
  Keep `com.violett.lab`, the existing `history.sqlite3` and sidecars under
  `~/Library/Application Support/com.violett.lab/` and the Keychain item
  `com.violett.lab.agent.v1` / `Windows workstation`. Native replacement
  excludes concurrent archive and pairing operations, checks observed
  pending work again and prevents ordinary quit during the swap. A disconnected
  paired PC blocks the update. The agent retains its journal
  and continues independently. Existing [recovery rules](security.md) apply.

## One-time maintainer setup

Work from an independently reviewed checkout. Review dependency locks and
build scripts before running tools. Use an isolated signing account. Keep
production keys, passwords and certificate exports outside all checkouts,
logs, screenshots, PRs and chat.

1. **Set up Apple signing.** Obtain a [Developer ID Application certificate](https://v2.tauri.app/distribute/sign/macos/)
   for the intended team. Export that identity with its private key from
   Keychain Access to an encrypted `.p12` in protected storage. Record the
   ten-character team ID independently. Use a dedicated Apple account with
   notarization access and an app-specific password. Confirm any Apple terms
   are accepted and that the certificate and its chain validate.
2. **Create an updater key once.** On a trusted Mac with Node 24 or 26,
   run the following from the reviewed root in a private terminal. Use a
   strong password at the prompt. Back up the encrypted key and password
   separately in controlled storage. Keep the same signing key for future
   releases. The guard prevents overwriting an existing pair.

```sh
(
  set -eu
  umask 077
  cd apps/lab
  npm ci --ignore-scripts --no-audit --no-fund
  keys="$HOME/.config/violett-lab-signing"
  mkdir -p "$keys"
  test ! -e "$keys/lab.key"
  test ! -e "$keys/lab.key.pub"
  ./node_modules/.bin/tauri signer generate --write-keys "$keys/lab.key"
  shasum -a 256 "$keys/lab.key.pub"
)
```

3. **Pin the public key.** Independently compare the public file fingerprint.
   Copy only the single base64 line from `lab.key.pub` into
   `plugins.updater.pubkey` in [tauri.conf.json](../../apps/lab/src-tauri/tauri.conf.json)
   and the corresponding environment variable below. Review this change
   separately, including the unchanged endpoint and signed-version policy.
   Never use the disposable public test vector. Never set a production private
   key in a local app build.
4. **Protect GitHub.** Require independent review, passing Lab checks and
   protected `main` without force pushes or bypass. Require review of changes
   to the workflow, scripts, signing policy and lockfiles. Permit pinned
   GitHub actions and the narrowly scoped release token. Protect `lab-v*`
   tags against updates and deletion while permitting creation by the release
   job. Enable immutable releases where available. Verify the repository
   can serve public release assets.
5. Create the [GitHub environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
   `lab-macos-release`. Set **Selected branches and tags** with exactly one
   branch rule for `main` and no tag rules. Add required reviewers, enable
   **Prevent self-review** and disable administrator bypass. The dispatcher
   needs another eligible reviewer. Without these controls, stop setup.
6. Under that environment set these **variables** and **secrets**. Do not
   use repository-wide signing secrets. Upload secret values directly from
   secure storage, without shell history or printing their contents.

| Name | Kind | Value |
| --- | --- | --- |
| `LAB_UPDATER_PUBLIC_KEY` | Variable | Exact base64 public line reviewed in the Tauri config |
| `APPLE_TEAM_ID` | Variable | Ten uppercase letters or digits from the approved team |
| `APPLE_CERTIFICATE` | Secret | Single-line base64 of the encrypted Developer ID Application P12 |
| `APPLE_CERTIFICATE_PASSWORD` | Secret | P12 export password |
| `APPLE_ID` | Secret | Apple account for notarization |
| `APPLE_APP_SPECIFIC_PASSWORD` | Secret | Dedicated app-specific password |
| `TAURI_SIGNING_PRIVATE_KEY` | Secret | Entire encrypted `lab.key` file contents as generated, without extra encoding |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Secret | Password for that updater key |

For example, with an authenticated GitHub CLI on the signing Mac,
`openssl base64 -A -in "$HOME/.config/violett-lab-signing/developer-id.p12" | gh secret set APPLE_CERTIFICATE --env lab-macos-release --repo markl2006/VIOLETT-`
streams the encoded certificate directly to the selected secret. For the
updater key, redirect the file into `gh secret set TAURI_SIGNING_PRIVATE_KEY --env lab-macos-release --repo markl2006/VIOLETT-`.
Set other values using the protected environment settings.

## Approve a release

1. In a reviewed PR set the same increasing `MAJOR.MINOR.PATCH` in
   `apps/lab/package.json`, both root entries in `package-lock.json`,
   `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml` and the
   `violett-lab` entry of `src-tauri/Cargo.lock`. Update
   [RELEASE_NOTES.md](../../apps/lab/RELEASE_NOTES.md) with short public
   plain text. Review the compatibility declarations. Current protocol and
   Landscape versions are both 1. Future changes need matching client,
   metadata, verifier and test changes.
2. After separately authorized integration into protected `main`, check the
   exact full SHA and CI results. Select **Actions → VIOLETT Lab signed Mac
   release → Run workflow**, branch `main`, and supply that SHA as
   `approved_sha`. A push, tag, PR or rerun cannot authorize a release.
3. The [workflow](../../.github/workflows/lab-release.yml) builds a universal
   app on a fresh Mac runner without signing credentials. Before approving
   the environment gate, independently check the actor, branch, protected
   SHA, build output, reviewed notes, version, keys and workflow changes.
   **Approval authorizes signing and publication** of this release. Reject
   it if any evidence is missing. Start a fresh dispatch if the tip changes.
4. The signing runner checks the approval record and current main, imports
   the certificate into a temporary keychain, signs with hardened runtime
   and timestamp, notarizes and staples. It packages the verified result,
   then signs both the tarball and manifest with `--app-version`. A separate
   Mac runner rechecks Apple signing, architectures, stapling, Gatekeeper,
   the four assets, both updater signatures and source identity. Only the
   final job can write releases. It reserves `lab-v<version>`, creates a
   draft, reconciles every uploaded digest, rechecks the tag and branch,
   then publishes it as Latest. [Actions are SHA-pinned](https://docs.github.com/en/actions/reference/security/secure-use).
5. Verify the four assets and anonymous feed after publication. If any job
   fails, inspect its sanitized logs. An incomplete publication can leave
   a reserved tag or draft. Never move the tag or replace uploaded bytes.
   Investigate, use a fresh version where needed, and dispatch again with
   fresh review. Build artifacts expire after one day.

## First signed installation

The first owner-approved release must be installed manually. Only proceed
after checking the protected release and its SHA with the maintainer. On a
trusted Mac, obtain the four assets from that exact tag into one private
directory. Use a clean, independently verified source checkout of the same
SHA with the pinned public key, stable Rust and Xcode Command Line Tools.
The verifier reads release files without launching them.

```sh
(
  set -eu
  printf 'Reviewed 40-character release commit > '
  read -r sha
  printf '%s\n' "$sha" | grep -Eq '^[0-9a-f]{40}$'
  test "$(git rev-parse HEAD)" = "$sha"
  test -z "$(git status --porcelain)"
  assets="$HOME/Downloads/VIOLETT-Lab-release"
  cargo run --locked --manifest-path apps/lab/src-tauri/Cargo.toml \
    --example verify-release -- "$assets" "$sha"
  stage="$(mktemp -d)"
  /usr/bin/tar -xzf "$assets/VIOLETT-Lab.app.tar.gz" -C "$stage"
  app="$stage/VIOLETT Lab.app"
  /usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
  /usr/bin/codesign -dv --verbose=4 "$app"
  /usr/bin/xcrun stapler validate "$app"
  /usr/sbin/spctl --assess --type execute --verbose=4 "$app"
  printf 'Verified staging folder %s\n' "$stage"
)
```

Check the displayed Developer ID and TeamIdentifier against the previously
approved Apple identity. Save work, sync the last run, quit all copies and
back up the entire private application data directory with the app stopped.
Preserve the previous app separately. Use Finder to move the verified app to
`~/Applications/VIOLETT Lab.app`. Launch it under the original login.
Verify any Keychain prompt against this build. A transition from an unsigned
build may require approval. Do not forget or revoke a working pairing.

## Recovery and acceptance

Before general distribution, rehearse the authorized first install and a
second, higher signed version on a disposable Mac account with a test pairing.
Check Intelligence Landscape history, a 49-attempt qualification, annotations,
reference revisions and the pending event cursor before and after restart.
Verify cancellation, offline checks, bad signatures, version/architecture
mismatch, interruption, a locked destination, and recovery after relaunch.
Confirm the Windows approved SHA, model digest and journal are unchanged.
Run on Apple silicon and Intel hardware before claiming support on both.

If delivery is compromised, suspend the workflow, revoke affected credentials,
preserve audit evidence and notify users through a trusted independent channel.
A lost or compromised updater key requires an independently verified manual
replacement. A signing team change also requires a manual trust transition.
Ship a higher reviewed recovery version for ordinary fixes. Keep the newer
reader when old software cannot open newer records. Never downgrade data,
delete the journal or reset pairing as an update repair. See the
[Windows rollback procedure](windows-agent-updates.md#rollback-and-recovery).

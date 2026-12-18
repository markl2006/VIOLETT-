# Update VIOLETT Lab and the Windows Test Agent together

Lab 0.5.0 adds **Updates → Update Everything**. The Windows target must be a
paired, managed Agent 1.1.0 or newer. Supervisor 1.0.0 supports this operation.
The Mac can use the private local build here or the existing
[Developer ID installation](updates.md). Each installation stays on its own channel.

**This development checkout cannot update either device.** The release owner
must complete [Mac signing](private-release.md) and [Windows signing](agent-release.md),
review the code and publish the first immutable releases. Obtain each approved
full commit SHA and signer fingerprint independently. Never use the development
branch, a pull request, a GitHub source snapshot or an arbitrary local path as an
installer. Approval to publish and approval to install are separate decisions.

## What the free Mac option does

The Mac checks the protected GitHub release, verifies its signed manifest and
the [Tauri updater signature](https://v2.tauri.app/plugin/updater/) on the
versioned source package, then builds the native program locally. The package
includes the reviewed, compiled web interface. A local Rust toolchain, the
locked dependency cache and Apple's command line tools stay on this Mac.
The local app has an ad hoc code signature and hardened runtime. There is no
paid Apple Developer membership, Developer ID distribution signature or
notarization in this path. See [Apple’s membership information](https://developer.apple.com/help/account/basics/about-your-developer-account).

Use this build only on the Mac that compiled it. GitHub assets are **public**.
The local signature checks integrity, while the pinned Tauri key authenticates
the release. Launch Services and [Gatekeeper](https://support.apple.com/guide/security/gatekeeper-and-runtime-protection-sec5599b66df/web)
keep their normal authority. If opening the build is blocked, stop. Keep the
old app, investigate the policy with the Mac owner or use the Developer ID
channel. Never remove quarantine, approve an exception, disable checks,
re-sign downloaded binaries or change system trust to get past a refusal.
A local build may prompt for Keychain access again. Check the exact build and
account first. Unattended installation or restart cannot be guaranteed.

## Before changing either device

1. Use the same paired accounts and the same Tailscale node identity. Finish
   all runs and sync the latest result into **History**. Save edits and quit
   Lab. Stop the idle Windows launcher before copying Windows state.
2. Back up the **entire** stopped data directories privately, including SQLite
   sidecars. Keep the original Mac app and Windows checkout in separate,
   protected backup locations. Leave the pairing in Keychain.
   [State and backup details](windows-agent-updates.md#preserve-the-paired-installation)
   cover the approval, journal, model tag and digest. Avoid changing any PRIME
   data, installing a second launcher or exporting the bearer.
3. Test first on disposable paired accounts. A signed release runs with the
   user's rights. Keep the Mac build tools and local caches trusted. Keep
   deployment credentials, production checkouts and PRIME data outside the
   dedicated Windows standard account.

## One-time Mac installation

Use a current macOS installation on Apple Silicon or Intel, native Terminal
(no Rosetta), an ordinary user, a private local APFS home and enough free space
for a clean release build. Allow several minutes. The only supported private
path is `~/Applications/VIOLETT Lab.app`.

1. Check `xcode-select -p` and `xcrun --find clang`. If missing, run
   `xcode-select --install` and finish Apple's installer. Install
   [rustup](https://rust-lang.org/tools/install/) from a trusted, reviewed
   distribution with its standard `~/.rustup` and `~/.cargo` directories.
   Open a new terminal. No Node, npm, Apple signing account or GitHub token is
   needed on the receiving Mac. Use a trusted Git and Cargo configuration.
2. Have the release owner confirm the **latest approved immutable private
   release**, its 40-digit main SHA and the SHA-256 of the exact committed
   `private-updater.pub` file over an independent authenticated channel.
   The fingerprint includes the file's line ending. Review the commit,
   verifier, build inputs and lockfile independently before running the
   following block in zsh. Each invocation uses a new directory and stops on
   error. Keep the printed directory for inspection.

```zsh
(
  set -euo pipefail
  umask 077
  printf 'Reviewed private Mac release SHA: '
  read -r sha </dev/tty
  printf 'Reviewed Mac public file SHA-256: '
  read -r pin </dev/tty
  printf '%s\n' "$sha" | grep -Eq '^[0-9a-f]{40}$'
  printf '%s\n' "$pin" | grep -Eq '^[0-9a-f]{64}$'
  rustup toolchain install stable --profile minimal
  host="$(rustc +stable -vV | awk '/^host:/ {print $2}')"
  test "$host" = "$(uname -m | sed 's/^arm64$/aarch64/')-apple-darwin"
  test -x "$HOME/.rustup/toolchains/stable-$host/bin/cargo"
  work="$(mktemp -d "$HOME/VIOLETT-bootstrap.XXXXXXXX")"
  printf 'Review directory: %s\n' "$work"
  git clone --no-checkout --single-branch --branch main \
    https://github.com/markl2006/VIOLETT-.git "$work/repo"
  cd "$work/repo"
  git merge-base --is-ancestor "$sha" origin/main
  git -c core.autocrlf=false switch --detach "$sha"
  test "$(git rev-parse HEAD)" = "$sha"
  test -z "$(git status --porcelain)"
  cd apps/lab/src-tauri
  test -s private-updater.pub
  test "$(shasum -a 256 private-updater.pub | awk '{print $1}')" = "$pin"
  version="$(plutil -extract version raw -o - tauri.conf.json)"
  printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'
  tag="lab-private-v$version"
  assets="$work/assets"
  mkdir "$assets"
  /usr/bin/curl -q --fail --silent --show-error --proto '=https' --max-time 60 \
    --max-filesize 4194304 -o "$work/release.json" \
    "https://api.github.com/repos/markl2006/VIOLETT-/releases/tags/$tag"
  test "$(plutil -extract tag_name raw -o - "$work/release.json")" = "$tag"
  test "$(plutil -extract target_commitish raw -o - "$work/release.json")" = "$sha"
  test "$(plutil -extract immutable raw -o - "$work/release.json")" = true
  test "$(plutil -extract draft raw -o - "$work/release.json")" = false
  test "$(plutil -extract prerelease raw -o - "$work/release.json")" = false
  for asset in lab-private.json lab-private.json.sig VIOLETT-Lab-source.tar.gz VIOLETT-Lab-source.tar.gz.sig
  do
    /usr/bin/curl -q --fail --silent --show-error --location --max-redirs 3 \
      --proto '=https' --proto-redir '=https' --max-time 180 --max-filesize 33554432 \
      -o "$assets/$asset" "https://github.com/markl2006/VIOLETT-/releases/download/$tag/$asset"
  done
  cargo +stable fetch --locked --target "$host"
  cargo +stable run --frozen --features private-updates --example verify-private -- \
    "$assets" "$sha" --build-local
  app="$PWD/target/private-$version/VIOLETT Lab.app"
  /usr/bin/codesign --verify --strict --all-architectures \
    '-R=identifier "com.violett.lab"' "$app"
  test "$(plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist")" = "$version"
  printf 'Verified local app ready for Finder: %s\n' "$app"
)
```

3. Proceed **only** if the final verification message appears. The verifier
   creates a new build and never opens or installs it. In Finder use
   **Go → Go to Folder** to open the printed app's parent directory. Create
   `~/Applications` if absent. Quit all copies. Keep any existing app in a
   protected backup, then move the new app to `~/Applications`, retaining
   the exact name. Open it normally in Finder. The original bundle ID is
   `com.violett.lab`. Check **Updates** for the approved version and
   **Private · Local build**, then open a saved report.
4. Let Lab reconnect. If macOS requests Keychain access, check the origin
   before granting the verified local app access. The service stays
   `com.violett.lab.agent.v1`, account `Windows workstation`. If access
   fails, stop and investigate with the previous trusted app. Never delete
   the credential or use **Forget device** as a repair.

## One-time Windows installation

1. For a new PC use [Windows setup](setup-windows.md#fresh-install-from-main)
   at the independently reviewed release on main. Configure the approved
   model, private Serve route and initial pairing once. An existing paired PC
   skips configuration and pairing. Check `tailscale serve status` with Funnel
   off and private HTTPS 8844 forwarding to `127.0.0.1:48731`.
2. In the original standard account follow the **complete**
   [PowerShell installation block](windows-agent-updates.md#one-time-windows-installation).
   It uses Git for Windows, Python 3.11 x64, uv 0.11.32 and a local NTFS
   profile. Supply the separately approved **Windows** SHA and the SHA-256 of
   the raw 32-byte Ed25519 public key. The block checks main ancestry, signer
   and the locked environments, runs Supervisor tests and enrolls only the
   approved release under `%LOCALAPPDATA%\VIOLETT\LabSupervisor`. If already
   enrolled, keep the controller. Use **Tests → Update Windows Agent** for a
   supported signed upgrade or stop for a reviewed local migration.
3. With the manual launcher stopped, start only the controller in ordinary
   PowerShell. Keep that account signed in, console open and PC awake.
   Repeat after reboot or create the documented per-user login shortcut.

```powershell
$controller = Join-Path $env:LOCALAPPDATA 'VIOLETT\LabSupervisor\controller'
Set-Location -LiteralPath $controller -ErrorAction Stop
.\services\lab-supervisor\.venv\Scripts\python.exe -I -B services/lab-supervisor/supervise.py run
```

4. On the Mac check **Tests** and **Updates** for the same PC, Agent version,
   SHA, model tag, digest and v1 compatibility. Reopen history. Run Windows
   compatibility on the test account when approved. A new Agent commit needs
   a fresh hardware diagnostic before qualification or Landscape. Inference
   remains a separate decision.

## Routine updates

1. Finish work, sync **History** and open **Updates → Check for Updates**.
   The Mac fetches the latest signed release on its channel. Windows checks
   independently on Supervisor startup and hourly. The dashboard uses its
   authenticated current offer. Check both versions, notes and compatibility.
2. Choose **Update Everything**. Review the native dialog's machine,
   versions, commit IDs, Windows signer and restart plan. Cancel changes
   nothing. A fresh check is required when a selection expires or changes.
   A missing release, offline paired PC, pending sync, active run or unhealthy
   Supervisor can block the operation. A Windows offer requiring a newer Mac
   needs a separately approved Mac-only update first.
3. After approval Lab verifies Mac package eligibility, then Windows installs
   first. The Supervisor verifies the selected bundle, stages a new slot,
   restarts the idle Agent and waits for authenticated health on a new boot.
   Lab verifies the exact resulting version, SHA, model and run before any
   Mac replacement. A current target is checked and left alone.
4. Keep both devices awake. The private Mac builds offline with a 30-minute
   limit. Lab rechecks the release and Windows health, reserves the idle
   scheduler, exchanges the two bundles on the same filesystem and requests
   normal macOS launch. The new app reads its archive and reconnects over
   Tailscale with its original Keychain credential. Confirm both versions,
   connection and history before dismissing the recovery notice.

## If interrupted

- No approval or download is replayed automatically. A lost Windows reply
  triggers bounded observation of the exact target. A failed trial rolls
  back to the last good slot. A power loss during trial restores that slot
  on the next Supervisor start. See [Agent recovery](windows-agent-updates.md#managed-recovery-and-storage).
- Once Windows is healthy it **stays updated** if the Mac build, verification
  or restart fails. The old Mac had to be compatible before Windows could
  promote the release. After checking both devices, retry with fresh consent.
- A definite Mac launch refusal or early exit reverses the exchange. A slow
  or ambiguous launch after 90 seconds stops automatic recovery to avoid
  moving a running app. The Windows restart reservation expires after 120
  seconds if the target handshake never arrives. Close both copies before
  inspecting the version at `~/Applications/VIOLETT Lab.app` and the retained
  `~/Applications/.violett-recovery-*/VIOLETT Lab.app`. The retained directory
  may contain the rejected candidate after a rollback. Verify the prior build
  against the saved version and trusted backup before restoring it with Finder.
  Keep the current archive and journal. Avoid downgrading either database.
- Dependencies, build hooks, IPC permissions, Tauri security configuration,
  trust anchors and the Windows controller require separate reviewed local
  maintenance. Repeat the appropriate bootstrap for a newly approved trust
  boundary. Never replace a pin in response to a failed signature.

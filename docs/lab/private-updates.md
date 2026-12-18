# VIOLETT Lab installation guide for MacBook and Windows PC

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

## Configure free private signing once

This section is for the release owner. For an existing configured release,
go to [device preparation](#before-changing-either-device). The MacBook and
Windows PC need only the public pins. Neither receiving app needs a private
signing key or publishing token.

1. In a trusted, reviewed checkout on a separate signing account, follow the
   [Tauri key generation commands](private-release.md#establish-trust-once)
   and the [Ed25519 key generation commands](agent-release.md#establish-trust-once).
   Use distinct keys, strong passwords and encrypted backups. The Mac key
   verifies the release source package. The PC verifies its own signed
   manifest with a separate Ed25519 key. The local Mac build uses the
   built-in `codesign` tool with an ad hoc identity. No Apple certificate,
   Team ID, notarization credentials or paid Apple membership is involved.
2. Run the following from the reviewed checkout root **after** key generation.
   The checks protect existing pins. Compare both public fingerprints through
   an independent trusted channel. Review and commit only the two public files
   through the normal code review process. Keep the exact Mac public file
   bytes including its original line ending.

```zsh
(
  set -euo pipefail
  mac=apps/lab/src-tauri/private-updater.pub
  win=services/lab-supervisor/public-key.hex
  test -f "$mac" && test -f "$win" || exit 1
  test ! -s "$mac" && test ! -s "$win" || exit 1
  test -s "$HOME/violett-private-mac-signing/private.key.pub"
  test -s "$HOME/violett-agent-signing/public-key.hex"
  cp "$HOME/violett-private-mac-signing/private.key.pub" "$mac"
  cp "$HOME/violett-agent-signing/public-key.hex" "$win"
  shasum -a 256 "$mac"
  python3 -I -c 'import hashlib,pathlib,sys; key=bytes.fromhex(pathlib.Path(sys.argv[1]).read_text()); assert len(key)==32; print(hashlib.sha256(key).hexdigest())' "$win"
  git diff -- "$mac" "$win"
)
```

3. In [repository settings](https://github.com/markl2006/VIOLETT-/settings),
   protect `main` with review and required checks, protect the two release tag
   patterns from replacement and deletion, and enable
   [immutable releases](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases).
   In **Settings → Environments**, create each environment below. Select only
   the `main` branch, with no allowed tags. Require an independent reviewer,
   prevent self-review and disable administrator bypass. A solo maintainer
   needs another trusted reviewer to pass the approval check. Enter the
   values only in their matching protected environment.

| Environment and release tag | Public variable | Encrypted key file content and password secrets |
| --- | --- | --- |
| `lab-private-release`, `lab-private-vX.Y.Z` | `LAB_PRIVATE_UPDATER_PUBLIC_KEY` receives the base64 line from `private.key.pub` | `LAB_PRIVATE_SIGNING_KEY` receives `private.key`, `LAB_PRIVATE_SIGNING_PASSWORD` receives its password |
| `lab-agent-release`, `lab-agent-vX.Y.Z` | `LAB_AGENT_PUBLIC_KEY` receives the 64 hex characters from `public-key.hex` | `LAB_AGENT_SIGNING_KEY` receives the full encrypted `agent.pem`, `LAB_AGENT_SIGNING_PASSWORD` receives its password |

4. Stop here until release publication is separately approved. Each workflow
   requires its reviewed full protected-main SHA and an independent approval.
   See [Mac publishing](private-release.md#review-and-dispatch) and
   [Windows publishing](agent-release.md#review-and-publish). The Agent
   bundle contains the complete reachable Git history. Check its contents
   for public distribution. Confirm the correct immutable release, target
   SHA, version, signature and asset list before distributing either SHA.
   A development commit, a signing key alone or a passing CI run cannot be
   used for these installation commands.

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

   As an alternative to the Finder move, after checking the printed build
   path, use this separate zsh block **only when ready to install**. Paste
   the exact review directory from step 2, without quoting it. It refuses
   to overwrite an existing application or follow a redirected destination.

```zsh
(
  set -euo pipefail
  printf 'Verified review directory: '
  read -r work </dev/tty
  [[ "$work" == "$HOME"/VIOLETT-bootstrap.* && "${work:h}" == "$HOME" ]] || exit 1
  test ! -L "$work"
  native="$work/repo/apps/lab/src-tauri"
  version="$(plutil -extract version raw -o - "$native/tauri.conf.json")"
  printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'
  app="$native/target/private-$version/VIOLETT Lab.app"
  dest="$HOME/Applications/VIOLETT Lab.app"
  test -d "$app" && test ! -L "$app" || exit 1
  test ! -L "$HOME/Applications"
  test ! -e "$dest" && test ! -L "$dest" || exit 1
  /usr/bin/codesign --verify --strict --all-architectures '-R=identifier "com.violett.lab"' "$app"
  test "$(plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist")" = "$version"
  mkdir -p "$HOME/Applications"
  mv -n "$app" "$dest"
  test ! -e "$app"
  /usr/bin/open "$dest"
)
```

4. Let Lab reconnect. If macOS requests Keychain access, check the origin
   before granting the verified local app access. The service stays
   `com.violett.lab.agent.v1`, account `Windows workstation`. If access
   fails, stop and investigate with the previous trusted app. Never delete
   the credential or use **Forget device** as a repair.

## One-time Windows installation

1. Use the original, dedicated **standard user** on a trusted Windows x64 PC
   with private local NTFS storage, at least 2 GiB free, Git for Windows at
   `%ProgramFiles%\Git\cmd\git.exe`, Python 3.11 x64 and uv 0.11.32. Keep
   unrelated users, production data, credentials and PRIME installations
   outside this account. Use a short local profile path. Avoid redirected
   folders, junctions, sync services and mapped drives.
2. On a **new** machine, first follow [Windows setup](setup-windows.md#fresh-install-from-main)
   using the independently reviewed, released main revision. Configure the
   verified local model and pair once. For an **existing** paired machine
   leave the model, approval, journal, Tailscale identity, Serve mapping and
   Keychain item alone. Never re-pair during an upgrade.
3. If the Supervisor already runs on this PC, skip enrollment. Check its
   version and use **Tests → Update Windows Agent** for an approved Agent
   upgrade. A controller or trust change needs a separate reviewed migration.
   For a manual Agent, finish the run, verify the result in **History**, then stop
   the idle manual Windows agent with Ctrl+C. Disable its old sign-in
   shortcut if present. Keep the original checkout and virtual environment.
   Make private stopped-state backups as described under
   [preserving the pairing](windows-agent-updates.md#preserve-the-paired-installation).
4. In ordinary PowerShell under the same Windows login, run the following
   once. Use the full SHA of the **current signed Windows release** and the
   SHA-256 fingerprint of the raw 32-byte public key from the maintainer.
   The PC needs public read access to GitHub and the locked Python packages.
   Check the output of `tailscale serve status` for private HTTPS 8844
   forwarding to `127.0.0.1:48731` with Funnel disabled. Keep the owner-only
   tailnet policy in [Windows setup](setup-windows.md#3-enable-private-https).

```powershell
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Use the original standard account and a non-elevated PowerShell session'
}
tailscale serve status
if ($LASTEXITCODE) { throw 'Review Tailscale Serve first' }
if ((Read-Host 'Verified private HTTPS 8844 to 127.0.0.1:48731, Funnel off? Type YES') -cne 'YES') {
  throw 'Stop and verify the private Serve route'
}
$uvVersion = uv --version
if ($LASTEXITCODE -or $uvVersion -notmatch '^uv 0\.11\.32(\s|$)') { throw 'Check the approved uv version' }
$env:UV_PYTHON_DOWNLOADS = 'never'
if ($env:UV_PROJECT_ENVIRONMENT -or $env:VIRTUAL_ENV) { throw 'Use a fresh shell without a redirected environment' }
$base = Join-Path $env:LOCALAPPDATA 'VIOLETT'
$root = Join-Path $base 'LabSupervisor'
$controller = Join-Path $root 'controller'
$git = Join-Path $env:ProgramFiles 'Git\cmd\git.exe'
if (Test-Path -LiteralPath $root) { throw 'Preserve the existing installation and inspect its state' }
if (!(Test-Path -LiteralPath $git -PathType Leaf)) { throw 'Check Git for Windows' }
foreach ($file in 'journal.sqlite3','approval.json','lock') {
  if (!(Test-Path -LiteralPath (Join-Path $base "LabAgent\$file") -PathType Leaf)) {
    throw 'Existing paired Agent data missing. Check the Windows account before proceeding'
  }
}
$sha = Read-Host 'Reviewed release SHA'
$fingerprint = Read-Host 'Independently verified signer SHA-256'
if ($sha -cnotmatch '^[a-f0-9]{40}$' -or $fingerprint -cnotmatch '^[a-f0-9]{64}$') {
  throw 'Expected full lowercase hex identifiers'
}
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
& $git clone --no-checkout --single-branch --branch main --config core.autocrlf=false https://github.com/markl2006/VIOLETT-.git $controller
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location -LiteralPath $controller -ErrorAction Stop
& $git merge-base --is-ancestor $sha origin/main
if ($LASTEXITCODE) { throw 'Reviewed revision missing from main' }
& $git switch --detach $sha
if ($LASTEXITCODE) { throw 'Cannot select reviewed revision' }
$head = & $git rev-parse HEAD
if ($LASTEXITCODE -or $head -cne $sha) { throw 'Wrong revision' }
$dirty = & $git status --porcelain
if ($LASTEXITCODE -or $dirty) { throw 'Expected a clean controller' }
$hex = (Get-Content -Raw services/lab-supervisor/public-key.hex).Trim()
if ($hex -cnotmatch '^[a-f0-9]{64}$') { throw 'Windows signing disabled' }
$raw = [byte[]](0..31 | ForEach-Object { [Convert]::ToByte($hex.Substring(2 * $_, 2), 16) })
$hash = [Security.Cryptography.SHA256]::Create().ComputeHash($raw)
$actual = ([BitConverter]::ToString($hash)).Replace('-', '').ToLowerInvariant()
if ($actual -cne $fingerprint) { throw 'Unexpected Windows signer' }
uv sync --locked --no-build --python 3.11
if ($LASTEXITCODE) { throw 'Agent environment failed' }
uv sync --project services/lab-supervisor --locked --no-build --python 3.11
if ($LASTEXITCODE) { throw 'Supervisor environment failed' }
$python = Join-Path $controller 'services\lab-supervisor\.venv\Scripts\python.exe'
& $python -I -B -m unittest discover -s services/lab-supervisor/tests -v
if ($LASTEXITCODE) { throw 'Offline supervisor tests failed' }
& $python -I -B services/lab-supervisor/supervise.py install --commit $sha
if ($LASTEXITCODE) { throw 'First install refused. Check the release, clock and existing approval' }
```

If enrollment fails, stop. Keep the old manual installation, current
journal and the partial Supervisor directory for inspection. Never delete
anti-downgrade state to retry. The original launcher can be used only
when enrollment did not complete and the Supervisor is stopped.

5. Start the supervisor in the same ordinary account with the following block.
   Keep the PC awake, signed in and the console open. Use this same block
   after a reboot. Optionally create a per-user sign-in shortcut to this
   supervisor interpreter with the same arguments and the controller as
   **Start in**. Leave elevation disabled. No service, scheduled task, firewall
   change or startup shortcut is created by the updater.

```powershell
$controller = Join-Path $env:LOCALAPPDATA 'VIOLETT\LabSupervisor\controller'
Set-Location -LiteralPath $controller -ErrorAction Stop
.\services\lab-supervisor\.venv\Scripts\python.exe -I -B services/lab-supervisor/supervise.py run
```

6. In **Tests** check the same PC, protocol, agent version, approved SHA,
   tag and model digest. Verify old history and run **Windows compatibility**.
   A new source revision needs a fresh **Hardware diagnostic** before
   qualification or Landscape. Live inference needs its own authorization.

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

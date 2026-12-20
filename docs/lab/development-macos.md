# VIOLETT Lab development on Mac

The Mac helper manages only `~/VIOLETT-Lab-Dev/`. Keep this private directory
for the app, helper and their working files. Keep your original app, other
checkouts and personal files elsewhere.

## One-time setup

1. Use the same Mac account as before. Let runs finish, sync **History**, save
   edits and quit all Lab copies. Back up the [archive and preserve the Keychain
   entry](setup-macos.md#existing-installations). Keep the Tailscale pairing.
2. Install Xcode Command Line Tools, stable Rust with Cargo and Node.js 24 or
   26 with npm. The helper uses `/usr/bin/python3` from the Command Line Tools
   and looks for tools in `~/.cargo/bin`, `~/.local/bin`, `/opt/homebrew/bin`,
   `/usr/local/bin` and the standard macOS system paths.
3. After merge, review the [current GitHub main commit](https://github.com/markl2006/VIOLETT-/commits/main).
   For an existing pair, first complete [Windows maintenance](development-windows.md)
   at this revision. For a new installation, use the same SHA on both machines.
   In Terminal paste the block below as your ordinary user and enter the full
   SHA. Keep `action=install` for a first installation. For an existing
   development installation, read [helper maintenance](#helper-maintenance) first.

```sh
(
  set -eu
  umask 077
  action=install
  printf 'Reviewed main commit SHA > '
  read -r sha </dev/tty
  printf '%s\n' "$sha" | /usr/bin/grep -Eq '^[0-9a-f]{40}$'
  source_dir=$(/usr/bin/mktemp -d)
  violett_main_git() {
    /usr/bin/env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
      GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 \
      /usr/bin/git -c http.followRedirects=false "$@"
  }
  violett_main_git clone --depth=1 --single-branch --branch main --no-tags \
    --no-checkout https://github.com/markl2006/VIOLETT-.git "$source_dir"
  cd -P "$source_dir"
  test "$(violett_main_git rev-parse --verify refs/remotes/origin/main)" = "$sha"
  violett_main_git switch --detach "$sha"
  changes=$(violett_main_git status --porcelain --ignored)
  test -z "$changes"
  printf 'Reviewed checkout %s\n' "$PWD"
  /usr/bin/python3 -I -B scripts/lab_mac_helper.py "$action" "$sha"
)
```

The installer builds and opens the local unsigned app. If the SHA changed,
review the new commit before retrying. A failed first install normally leaves
a `VIOLETT-Lab-Dev-unfinished-…` folder for inspection. Keep it and retry
after fixing the cause. Never delete an existing installation to force setup.

For subsequent starts, run `open "$HOME/VIOLETT-Lab-Dev/VIOLETT Lab.app"`.
Verify the requesting app before granting Keychain access. Reopen a known
experiment and check the existing PC, revision and model in **Tests**.
Complete [Windows setup](development-windows.md) for a new workstation.
If pairing or history appears missing, check the account and app path first.
Do not revoke credentials or pair again during an upgrade.

## Helper maintenance

**Update Everything** leaves its own controller in place. The Mac helper,
Lab, Windows manager and Agent currently use version 1 of the
[compatibility contract](../../lab-development.json). Check the installed
helper without changing it by running the following.

```sh
/usr/bin/python3 -I -B "$HOME/VIOLETT-Lab-Dev/lab_mac_helper.py" version
```

For the original unversioned PR #21 installation, or when changing helper
versions, stop all Lab copies and let any update finish. Complete Windows
maintenance first. Repeat the [setup block](#one-time-setup) with the single
line `action=maintain`. This uses a separate reviewed checkout and requires
network access to stage a fresh build. It refuses a running Lab, a busy helper
or coordinator, an unrecognized previous helper, or changed source.

Maintenance checks the existing helper against its local receipt or the
original PR #21 file. It preserves `previous-helper.py`, records its digest,
and tests the replacement before and after installing it. The matching Mac
app must also start and acknowledge its own PID and commit. A failed switch
restores the previous helper and app. After success, `previous-helper.json`
records the saved helper's identity. Keep the backups in place.

If interrupted while `maintenance-pending.json` exists, quit all Lab copies.
In the **reviewed checkout printed during setup** run the following. Recovery
checks the backups and restores the previous helper and app offline. It
leaves the PC unchanged. Reopen the previous app to inspect it or repeat
maintenance with the approved current SHA.

```sh
(
  set -eu
  sha=$(/usr/bin/git rev-parse --verify HEAD)
  /usr/bin/python3 -I -B scripts/lab_mac_helper.py recover-helper "$sha"
)
```

If the temporary checkout is gone, repeat the setup block with
`action=recover-helper`. If the interrupted build never wrote the pending
file, the original helper remains in place. Retry maintenance. If a backup
fails verification, keep all copies and inspect the installation privately.

## Ordinary update recovery

The helper builds a fresh checkout of the confirmed SHA and waits for Lab to
quit before switching apps. It checks the staged files again and allows the
new app 90 seconds to acknowledge its PID and compiled commit. A failed
startup restores and reopens the previous Mac app. An interrupted **build**
can be staged again. If power loss interrupts the **app restart**, quit Lab
and confirm `state.json` still says `restarting` and no helper maintenance
is pending. Then run the following.

```sh
/usr/bin/python3 -I -B "$HOME/VIOLETT-Lab-Dev/lab_mac_helper.py" recover
```

Check both revisions after recovery. A Mac rollback leaves a healthy Windows
installation unchanged. Reconnect to the same paired manager and review the
target before retrying **Update Everything**.

## Trust boundary

The helper verifies the GitHub repository, main SHA, clean checkout and
compatibility file before npm runs. npm and Cargo use locked dependencies.
Approved source and third-party build scripts still run with your account's
permissions. A compromised dependency or local tool can access data available
to this account. Local hashes detect accidental changes and interruptions.
Protect the Mac account and tools, review each target, and keep production
PRIME data and credentials out of this development environment.

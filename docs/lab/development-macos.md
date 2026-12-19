# Set up VIOLETT Lab development on Mac

Use this once, after the development helper has reached GitHub `main`.
The helper manages only `~/VIOLETT-Lab-Dev/VIOLETT Lab.app`. Keep that private
folder for the helper and its builds. Keep personal files, manual checkouts,
production PRIME and the original app elsewhere.

1. Use the same Mac login. Let runs finish, sync **History**, save edits and
   quit all Lab copies. Keep the [archive and Keychain entry](setup-macos.md#existing-installations).
   Leave the existing Tailscale pairing in place. Complete the
   [Windows development setup](development-windows.md) before using the two buttons.
2. Install Xcode Command Line Tools, stable Rust with Cargo and Node.js 24 or 26
   with npm. Keep Cargo in `~/.cargo/bin` or one of the standard locations
   `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. Use the same
   locations for Node and npm. The helper uses the Command Line Tools Python.
3. Review the [latest commit on main](https://github.com/markl2006/VIOLETT-/commits/main).
   Copy its full 40-character SHA. In Terminal run this block as your ordinary
   user, then paste that SHA at the prompt. The block creates a fresh checkout
   under the temporary directory. It stops on a mismatch or if the dedicated
   installation already exists.

```sh
(
  set -eu
  printf 'Reviewed main commit SHA > '
  read -r sha </dev/tty
  printf '%s\n' "$sha" | grep -Eq '^[0-9a-f]{40}$'
  source_dir=$(mktemp -d)
  /usr/bin/git clone --depth=1 --single-branch --branch main --no-tags \
    https://github.com/markl2006/VIOLETT-.git "$source_dir"
  cd "$source_dir"
  test "$(/usr/bin/git rev-parse HEAD)" = "$sha"
  /usr/bin/python3 -I scripts/lab_mac_helper.py install "$sha"
)
```

The installer checks the current GitHub branch, builds an unsigned local app
with locked npm and Cargo dependencies and launches it. For later starts use
`open "$HOME/VIOLETT-Lab-Dev/VIOLETT Lab.app"`. Verify the requesting app
before granting Keychain access. Reopen a known record and check the paired PC
in **Tests**. A first install that fails normally leaves a uniquely named
`VIOLETT-Lab-Dev-unfinished-…` folder for inspection. Fix the cause and repeat
the install block. Never replace an existing folder to force a retry.

## Updates and recovery

**Update Everything** runs code from the commit you explicitly confirm. The
Mac helper fetches only GitHub `main`, stages in its own temporary checkout,
checks the revision before installing dependencies and validates the resulting
app and embedded commit. A changed branch stops the build. Retry after
reviewing the new SHA. An interrupted build can be staged again.

The helper waits for the original Lab process to exit before switching apps.
It expects the new process to confirm its own PID and compiled commit within
90 seconds. If startup fails, it restores and reopens the previous Mac app.
Check the Windows revision separately before retrying. Keep the existing
pairing throughout. Neither the helper nor rollback replaces the history
database, Keychain entry, model settings or Windows data.

If power loss interrupts the **restart** itself, first quit all Lab copies.
Run the following only when the helper is no longer running and
`~/VIOLETT-Lab-Dev/state.json` still says `restarting`. It restores the
prior app if available and reopens Lab. Leave any other installation alone.

```sh
"$HOME/VIOLETT-Lab-Dev/lab_mac_helper.py" recover
```

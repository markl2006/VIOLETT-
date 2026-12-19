# Windows development manager

The manager runs the existing Agent as a per-user console service. It owns only
`%LOCALAPPDATA%\VIOLETT\LabDevelopment` and uses the original Agent's journal
and approved model. It never changes production PRIME, Ollama, Tailscale,
Windows services or startup settings. Updating requires the paired Mac and
a running manager. Ordinary manual `agent.py serve` still supports tests.

## One-time setup

1. Use the same non-administrator Windows account, private local NTFS disk,
   Python 3.11 x64 with the `py` launcher, Git for Windows and uv on PATH.
   Keep this account separate from production PRIME and its data. The Mac's
   approval allows code from GitHub `main` to run with this account's permissions.
2. For a new workstation, complete [manual setup and pairing](setup-windows.md)
   first. For an existing pairing, leave the credential, approval, journal,
   approved Qwen weights and private Serve route intact. Let work finish, sync
   History, stop the idle Agent with Ctrl+C, and move its old login shortcut
   out of Startup if present. Back up the stopped `%LOCALAPPDATA%\VIOLETT\LabAgent`
   directory privately. Do not revoke or re-pair.
3. After the feature has merged, review the latest `main` commit in
   [GitHub](https://github.com/markl2006/VIOLETT-/commits/main/).
   Paste the following block in ordinary PowerShell. Supply that full SHA.
   The bootstrap uses a fresh folder. Keep the original checkout untouched.

```powershell
. {
  $ErrorActionPreference = 'Stop'
  $revision = Read-Host 'Reviewed GitHub main SHA'
  if ($revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Expected a full lowercase Git SHA' }
  $source = Join-Path $HOME ('LabSetup-' + [guid]::NewGuid().ToString('N'))
  git clone --single-branch --branch main --depth 1 --no-checkout https://github.com/markl2006/VIOLETT-.git $source
  if ($LASTEXITCODE) { throw 'Cannot clone main' }
  $actual = git -C $source rev-parse --verify HEAD
  if ($LASTEXITCODE -or $actual -cne $revision) { throw 'Review the new main SHA first' }
  git -C $source switch --detach $revision
  if ($LASTEXITCODE) { throw 'Checkout failed' }
  Set-Location -LiteralPath $source
  py -3.11 -I -B services/lab-agent/manager.py install --commit $revision
  if ($LASTEXITCODE) { throw 'Manager installation failed' }
}
```

## Start and verify

Run this in ordinary PowerShell after installation and at subsequent logins.
Leave the console open. Use Ctrl+C only when idle.

```powershell
py -3.11 -I -B "$env:LOCALAPPDATA\VIOLETT\LabDevelopment\manager.py" run
```

Confirm **Lab development Agent ready** and the existing private route from
`tailscale serve status` (HTTPS 8844 to `http://127.0.0.1:48731`). Check
**Tests** on the paired Mac for the same device, expected commit and model
digest. Reopen a known experiment in **History**. For a new commit, run a
fresh diagnostic before qualification or Landscape.

## Update behavior and recovery

The paired API uses the same private Serve header and bearer authentication
as benchmark requests. `POST /v1/development/update` accepts only a JSON object
with a single `commit` field containing 40 lowercase hex digits. A 200 response
acknowledges the request. `GET /v1/development` returns v1, running commit,
target, phase and a public error code. The manager rejects a switch while
a worker is active and blocks new runs during staging and restart.

The manager clones only this repository's current `main` into a new private
directory, checks the SHA before installing with `uv sync --frozen`, and
rechecks the checkout and remote before switching. It reuses the same loopback
port. A healthy replacement must retain the owner and model approval, serve
the expected revision and reject unauthenticated health requests. The Mac
then checks authenticated health. The manual approval file stays untouched.

If `main_changed` appears, review the latest commit again. For a dependency
failure check Git, uv, free space and network access. Failed activation
reopens the previous checkout. After a crash rerun the startup command. The
last working checkout remains selected until activation passes. The stable
manager itself and older build directories are retained. If startup still
fails, leave all data in place and use [ordinary startup](setup-windows.md#restart-recover-or-revoke)
from the original approved checkout with the manager stopped.

[Targeted tests](../../tests/test_lab_agent_development.py) cover authentication,
busy exclusion, replay safety, changed main, dependency failure, interrupted
activation and recovery. The shared socket handoff test requires Windows.
Physical Tailscale connectivity and inference require the paired machines.

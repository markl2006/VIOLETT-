# Windows development manager

The per-user manager runs the existing Windows Agent. Its development copies
live under `%LOCALAPPDATA%\VIOLETT\LabDevelopment`. The original Agent retains
its pairing, model approval and journal under `%LOCALAPPDATA%\VIOLETT\LabAgent`.
Production PRIME, model files, Tailscale and login settings stay separate.
The manual `agent.py serve` path still supports tests.

## One-time setup

1. Use the same non-administrator Windows account on a private local NTFS
   disk. Install Python 3.11 x64 with the `py` launcher, Git for Windows and
   uv. Use trusted absolute directories in PATH. Keep the Windows profile
   and checkouts private and separate from production PRIME and its credentials.
2. For a new PC, complete [manual setup and pairing](setup-windows.md)
   first. Otherwise keep the existing pairing, model tag, digest and Serve
   route. Finish work, sync History and stop the idle Agent or manager with
   Ctrl+C. Move any old launcher shortcut out of Startup. Back up the stopped
   `LabAgent` folder privately, including SQLite sidecars. Do not re-pair.
3. Review the current [GitHub main commit](https://github.com/markl2006/VIOLETT-/commits/main/)
   **after merge**. In ordinary PowerShell, paste this block with the full
   reviewed SHA. It prepares a separate checkout and keeps the other copies.
   Use a fresh PowerShell session and leave it open for the next step.

```powershell
. {
  $ErrorActionPreference = 'Stop'
  $revision = Read-Host 'Reviewed GitHub main SHA'
  if ($revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Expected a full lowercase Git SHA' }
  $source = Join-Path $HOME ('LabSetup-' + [guid]::NewGuid().ToString('N'))
  if (Test-Path Env:GIT_*) { throw 'Use a fresh session without Git overrides' }
  $env:GIT_CONFIG_NOSYSTEM = '1'
  $env:GIT_CONFIG_GLOBAL = 'NUL'
  $env:GIT_ALLOW_PROTOCOL = 'https'
  $env:GIT_TERMINAL_PROMPT = '0'
  git -c http.followRedirects=false clone --template= --single-branch --branch main --depth 1 --no-checkout https://github.com/markl2006/VIOLETT-.git $source
  if ($LASTEXITCODE) { throw 'Cannot clone main' }
  $actual = git -C $source rev-parse --verify HEAD
  if ($LASTEXITCODE -or $actual -cne $revision) { throw 'Review the new main SHA first' }
  git -C $source -c core.hooksPath=/dev/null switch --detach $revision
  if ($LASTEXITCODE) { throw 'Checkout failed' }
  Set-Location -LiteralPath $source
  $changes = git status --porcelain
  if ($LASTEXITCODE -or $changes) { throw 'Expected a clean reviewed checkout' }
}
```

4. For the **first** install, run the following. If a manager is already
   installed, including PR #21, use [maintenance](#manager-maintenance)
   instead. Keep this reviewed checkout for recovery.

```powershell
py -3.11 -I -B services/lab-agent/manager.py install --commit $revision
```

## Start and verify

After **Lab development manager v1 verified**, run the following at startup
and on subsequent logins. Leave the console open. Stop with Ctrl+C only when idle.

```powershell
py -3.11 -I -B "$env:LOCALAPPDATA\VIOLETT\LabDevelopment\manager.py" run
```

Confirm **Lab development Agent ready** and the existing private route with
`tailscale serve status` (HTTPS 8844 to `http://127.0.0.1:48731`). On the Mac,
check **Tests** for the previous device, current commit and approved model
digest. Reopen a known experiment in **History**. Run a fresh diagnostic
after changing commits. Verify a completed qualification and both Phase D
smoke presets before treating this workstation as ready.

## Compare Phase 1 answers locally

The manager uses a separate checkout. A fixture ID can stay the same across
revisions even when the question and answer change. To compare a direct
Ollama call with a Lab run, match the run's verified commit and read the
fixture from the active checkout.

```powershell
$root = Join-Path $env:LOCALAPPDATA 'VIOLETT\LabDevelopment'
$active = (Get-Content -Raw (Join-Path $root 'state.json') | ConvertFrom-Json).active
$tree = Join-Path $root $active.directory
git -C $tree rev-parse HEAD
Get-Content -Raw (Join-Path $tree 'benchmarks\phase_1_adapter\fixtures_heldout\heldout-planning-1.json')
```

For one private debugging session, stop the idle manager and launch it in
PowerShell with the following opt-in. An older installed manager needs
[maintenance](#manager-maintenance) once to forward the flag. **Update
Everything** updates the checkout only.

```powershell
$env:VIOLETT_DEBUG_RAW = '1'
try {
  py -3.11 -I -B "$env:LOCALAPPDATA\VIOLETT\LabDevelopment\manager.py" run
} finally {
  Remove-Item Env:VIOLETT_DEBUG_RAW -ErrorAction SilentlyContinue
}
```

Run Phase 1 from the Mac. Each batch prints its active model tag and
fixture directory on Windows. Each answer prints the arm, model, fixture
ID, SHA-256 of the UTF-8 task text, visible output with whitespace escaped,
and exact-match score before aggregation. Direct calls to `evaluate()`
honor the same flag. Keep this stderr output private. Raw answers stay out
of events and reports. Stop the idle manager and restart normally to turn
debugging off.

## Manager maintenance

**Update Everything** changes only the active development checkout. It
cannot replace the manager. For the unversioned PR #21 installation or a
manager upgrade, stop the idle manager, follow steps 1–3 above, and run
this from that fresh, external checkout. Use the compatible Mac build too.

```powershell
py -3.11 -I -B services/lab-agent/manager.py maintain --commit $revision
```

The maintenance process takes the same exclusive lock as the running manager.
It checks the previous controller and its clean checkout, retains the controller
by file digest and records the selected checkout. It stages the reviewed Agent
and controller together. The replacement must start a disposable Agent with
a temporary loopback port and in-memory pairing, check versions, reject an
unauthenticated request and exit cleanly. A failed check restores the previous
controller and checkout. The local digest detects accidental changes. It
cannot protect against someone who can rewrite the entire profile.

- **Interrupted maintenance.** With the manager stopped, run this offline
  from the retained external checkout. It completes restoration from
  `maintenance.json`. For an interrupted first install, it sets the partial
  files aside so the first install can be repeated.

```powershell
py -3.11 -I -B services/lab-agent/manager.py recover
```

- **Explicit rollback.** If a completed maintenance change needs to be
  undone, stop the manager and run the following from the external checkout.
  This restores the saved controller **and its earlier Agent checkout**.
  Do this only for an intentional local rollback. Preserve a healthy
  Windows deployment when the Mac alone failed. A restored PR #21 manager
  needs maintenance again before using the new update button.

```powershell
py -3.11 -I -B services/lab-agent/manager.py rollback
```

After recovery or rollback, [start and verify](#start-and-verify). Never
delete the lock, state or backup files to bypass verification. If the
controller fails verification, keep the manager stopped and use
[manual startup](setup-windows.md#restart-recover-or-revoke) from the
original approved checkout while investigating.

## Update behavior and recovery

The paired API requires the same private Serve identity and bearer as
benchmark requests. `POST /v1/development/update` accepts a full lowercase
40-digit Git `commit` and a 32-digit hex `attempt`. An acknowledgment
echoes both. `GET /v1/development` reports the attempt, current and target
commits, status, failure code and negotiated protocol, manager and Agent
versions. The manager refuses to switch while a worker is active and blocks
new runs during replacement. `state.json` records the previous and target
SHA and the latest attempt. Restarting the manager after interruption uses
the last verified checkout. The Mac still needs to check both hosts.

The manager fetches only GitHub `main`, checks the exact SHA and
[component versions](../../lab-development.json) before running
`uv sync --frozen`, and rechecks the checkout and main before switching.
The replacement must retain the owner and model identity, serve the expected
revision and reject unauthenticated health requests. The Mac then verifies
authenticated health. If `main_changed` appears, review the new commit.
For dependency errors check Git, uv, free space and network access. For a
component mismatch, review the current setup and maintenance instructions
for both machines. Failed activation reopens the previous checkout.

Approved code and dependency installers run with the Windows account's
permissions. Use trusted Git, Python and uv installs, a private profile and
an independently reviewed revision. The manager cannot isolate malicious
approved code or compromised third-party packages. Keep older checkouts
available for recovery. [Automated tests](../../tests/test_lab_agent_development.py)
use disposable state. Physical Tailscale, GPU and model acceptance still
require the paired machines.

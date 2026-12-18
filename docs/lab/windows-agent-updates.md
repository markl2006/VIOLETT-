# Windows Test Agent updates

Lab 0.5.0 adds [Update Everything](private-updates.md#routine-updates) to
**Updates**. Agent 1.1.0 and Supervisor 1.0.0 speak Lab v1. Each has its
own version. Existing manual agents stay manual. A Mac **Update & Restart**
leaves Windows alone. **Tests** retains Windows-only approval.

**Distribution is disabled in this development tree.** The maintainer must
complete [Windows release setup](agent-release.md), publish an approved
immutable release and provide the reviewed main SHA and signer fingerprint
independently. Install the [private Mac build](private-updates.md#one-time-mac-installation)
or [Developer ID app](updates.md) with the supervisor
extension before switching the PC. Use a disposable paired test account for
initial acceptance. Do not run these steps from a PR checkout.

## One-time Windows installation

1. Use the original, dedicated **standard user** on a trusted Windows x64 PC
   with private local NTFS storage, at least 2 GiB free, Git for Windows at
   `%ProgramFiles%\Git\cmd\git.exe`, Python 3.11 x64 and uv 0.11.32. Keep
   unrelated users, production data, credentials and PRIME installations
   outside this account. Use a short local profile path. Avoid redirected
   folders, junctions, sync services and mapped drives.
2. On a **new** machine, first follow [Windows setup](setup-windows.md)
   using the independently reviewed, released main revision. Configure the
   verified local model and pair once. For an **existing** paired machine
   leave the model, approval, journal, Tailscale identity, Serve mapping and
   Keychain item alone. Never re-pair during an upgrade.
3. Finish the current run, verify the result in Mac **History**, then stop
   the idle manual Windows agent with Ctrl+C. Disable its old sign-in
   shortcut if present. Keep the original checkout and virtual environment.
   Make private stopped-state backups as described under
   [preserving the pairing](#preserve-the-paired-installation).
4. In ordinary PowerShell under the same Windows login, run the following
   once. Use the full SHA of the **current signed Windows release** and the
   SHA-256 fingerprint of the raw 32-byte public key from the maintainer.
   The PC needs public read access to GitHub and the locked Python packages.
   Check the output of `tailscale serve status` for private HTTPS 8844
   forwarding to `127.0.0.1:48731` with Funnel disabled. Keep the owner-only
   tailnet policy in [Windows setup](setup-windows.md#3-enable-private-https).

```powershell
$ErrorActionPreference = 'Stop'
tailscale serve status
if ($LASTEXITCODE) { throw 'Review Tailscale Serve first' }
$base = Join-Path $env:LOCALAPPDATA 'VIOLETT'
$root = Join-Path $base 'LabSupervisor'
$controller = Join-Path $root 'controller'
$git = Join-Path $env:ProgramFiles 'Git\cmd\git.exe'
if (Test-Path -LiteralPath $root) { throw 'Preserve the existing installation and inspect its state' }
if (!(Test-Path (Join-Path $base 'LabAgent\journal.sqlite3'))) { throw 'Pair the PC first' }
$sha = Read-Host 'Reviewed release SHA'
$fingerprint = Read-Host 'Independently verified signer SHA-256'
if ($sha -cnotmatch '^[a-f0-9]{40}$' -or $fingerprint -cnotmatch '^[a-f0-9]{64}$') {
  throw 'Expected full lowercase hex identifiers'
}
New-Item -ItemType Directory -Path $root -ErrorAction Stop | Out-Null
& $git clone --no-checkout --single-branch --branch main --config core.autocrlf=false https://github.com/markl2006/VIOLETT-.git $controller
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location -LiteralPath $controller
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

5. Start the supervisor in the same ordinary account with the following block.
   Keep the PC awake, signed in and the console open. Use this same block
   after a reboot. Optionally create a per-user sign-in shortcut to this
   supervisor interpreter with the same arguments and the controller as
   **Start in**. Leave elevation disabled. No service, scheduled task, firewall
   change or startup shortcut is created by the updater.

```powershell
$controller = Join-Path $env:LOCALAPPDATA 'VIOLETT\LabSupervisor\controller'
Set-Location -LiteralPath $controller
.\services\lab-supervisor\.venv\Scripts\python.exe -I -B services/lab-supervisor/supervise.py run
```

6. In **Tests** check the same PC, protocol, agent version, approved SHA,
   tag and model digest. Verify old history and run **Windows compatibility**.
   A new source revision needs a fresh **Hardware diagnostic** before
   qualification or Landscape. Live inference needs its own authorization.

## Subsequent updates from the Mac

- Windows checks the public [GitHub releases index](https://docs.github.com/en/rest/releases/releases#list-releases)
  on startup and hourly. It inspects the first 100 entries for the highest
  stable `lab-agent-vX.Y.Z`. A malformed highest release blocks offers.
  No eligible entry means no offer. An offline or expired feed leaves the
  last good agent available. Discovery never downloads the bundle.
- Use [Update Everything](private-updates.md#routine-updates) to review both
  releases together. For Agent-only maintenance choose **Windows agent → Tests**
  when the sidebar says **Update available**.
  Review the notes, version, signer fingerprint, SHA and minimum Mac version.
  Finish syncing. Click **Update Windows Agent**, then approve that release
  in the native Mac dialog. Cancel leaves the agent running. There is no
  separate Windows approval prompt or command for routine updates.
- Keep Lab open and the PC awake. Windows rechecks the same offer and
  verifies the package, stages it in a new slot, then stops only the idle
  supervised agent. The app shows installation, reconnection, verification
  and the resulting status. A lost reply never triggers an automatic retry.
- An authenticated Mac must confirm the new process twice, at least four
  seconds apart within 120 seconds of the health check starting. Windows
  also checks the journal and receives a final readiness acknowledgement
  before making the slot current. Look for the new version and SHA in
  **Tests**. This proves application compatibility and reconnection.
  GPU, model performance and benchmark correctness require separate checks.

## Managed recovery and storage

The controller keeps its own `supervisor.sqlite3` beside `controller` and
`slots` under `%LOCALAPPDATA%\VIOLETT\LabSupervisor`. The signed active
commit is selected here. The original `LabAgent\approval.json` stays
untouched, including its manual checkout SHA. The managed child combines
the selected commit with the original model and digest in memory. Both
modes use the same `LabAgent\journal.sqlite3`, pairing owner and verifier.

An invalid package, insufficient space or changed dependency lock leaves
the original process running. Failure after handoff restores the last good
slot. A power interruption with a pending trial selects that same good
slot on the next `run`. A failed trial remains quarantined even after
rollback. The next offer must have a higher version. Replacing Python,
dependencies, the signing anchor or the supervisor requires a separate
reviewed local maintenance procedure. A downloaded agent cannot request it.

| Symptom | Operator action |
| --- | --- |
| `agent_already_running` | Wait for any running job to finish. Stop the other launcher normally. Keep the lock file. |
| `signing_disabled`, `bad_signature`, `artifact_mismatch` or `release_changed` | Stop the rollout. Verify the protected release and independent key before retrying. |
| `release_expired` | Check the PC clock and obtain a freshly reviewed higher release. |
| `runtime_update_required` | Keep serving with the prior runtime. Arrange separate local review of dependency changes. |
| `handshake_timeout` or `rolled_back` | Check Tailscale, Mac version and account access. Verify that the prior version reconnects. Inspect the local audit trail. |
| `checkout_changed`, `unsafe_path` or journal failure | Stop and preserve evidence. Inspect the private installation before starting any launcher. |

To inspect the activation audit after stopping the idle supervisor, change to
the controller as above. This query opens only the update database, read-only.

```powershell
.\services\lab-supervisor\.venv\Scripts\python.exe -I -B -c "import sqlite3; c=sqlite3.connect('file:../supervisor.sqlite3?mode=ro',uri=True); print(c.execute('SELECT role,name FROM slots').fetchall()); print(c.execute('SELECT utc,operation,slot,version,reason FROM audit ORDER BY rowid DESC LIMIT 20').fetchall())"
```

Slots are retained for inspection, including incomplete staging directories.
Monitor free space. During offline maintenance, back up compatibility logs,
keep all slots listed by the database and the previous known-good slot,
and review any orphan individually before removal. Never clear replay state,
edit the journal, restore an old verifier or re-pair to repair an update.
If initial setup fails before activation, the original manual checkout and
approval are still available. A managed rollback never invokes the manual
launcher.

The following compatibility and manual migration notes apply to **unsupervised**
installations. Keep one launcher active at a time.

## Check compatibility first

Both generations use v1. A Phase D Mac requests `X-Violett-Landscape: 1`
on the authenticated health GET. Check the advertised suites and extension
instead of inferring support from a desktop version or Git branch.

| Mac | Windows | Behavior |
| --- | --- | --- |
| Pre-D paired client | Pre-D agent | Windows compatibility, hardware diagnostic and cognitive qualification. |
| Phase D | Pre-D agent | The agent ignores the extra header. The three existing suites remain available. Landscape runs stay disabled. |
| Pre-D paired client | Phase D agent | Without the header, Windows advertises three suites and hides a latest Landscape run as `latest: null`. An older client cannot monitor it. |
| Phase D | Phase D agent | Both smoke presets are advertised. A matching diagnostic must succeed before `landscape.ready` permits a run. |

The matrix assumes a latest journal entry that the agent can present to the
client. Read [rollback](#rollback-and-recovery) **before downgrading Windows**.
Only the latest run is advertised. Switching clients before it syncs can
leave a run undiscovered after the next launch.

The [Mac validator](../../apps/lab/src-tauri/src/protocol.rs) and
[Windows scheduler](../../services/lab-agent/lab_agent/agent.py) both check
the preset. D keeps the six run settings and the existing v1 event stream.
The header grants no permissions. A completed schedule may have wrong answers.

B through D use Windows journal schema 1. No manual data conversion is needed.
The [Mac archive](../../apps/lab/src-tauri/src/archive.rs) still reads v1
imports and v2 remote envelopes. D adds a separate table for citations and
tariffs. Keep a D-capable reader for the new suites.

## Preserve the paired installation

1. In the existing Mac app, let the current job finish or explicitly cancel it.
   Wait for a terminal state and reopen the result in **History**. Closing Lab
   or losing connectivity leaves the PC working. Do not start another run to
   recover a lost response. Reconnect and let Lab replay the saved events.
2. Quit all Lab copies. On the PC, stop the idle agent with Ctrl+C and wait
   for it to exit. Check that Ollama has settled separately. Record the old
   checkout path, approved full commit SHA, model tag, digest and any login
   shortcut. Keep the old checkout and its own virtual environment intact.
3. Protect the following state under the original accounts. Make a private
   backup of the stopped databases, including any SQLite sidecars, before
   changing versions. A JSON report export omits local metadata and cannot
   recreate a paired archive.

| State | Preserve |
| --- | --- |
| Windows `%LOCALAPPDATA%\VIOLETT\LabAgent` | `approval.json` pins the commit, tag and digest. `journal.sqlite3` holds the pairing owner, bearer verifier, runs and events. The [local CLI](../../services/lab-agent/agent.py) holds an exclusive process lock. |
| Mac `~/Library/Application Support/com.violett.lab/` | `history.sqlite3` contains imported reports, paired envelopes, annotations, sync receipts, pending pages and D reference revisions. Keep the same application identifier. |
| [Mac Keychain](../../apps/lab/src-tauri/src/agent.rs) | Service `com.violett.lab.agent.v1`, account `Windows workstation`. The credential includes the Tailscale node ID, DNS name and bearer. Keep it in Keychain. |

Use the same trusted Mac login and Windows account. Keep the PC's Tailscale
name and node identity unchanged. Run one Mac copy at a time. If a new build
prompts for Keychain access, verify its origin and signing identity before
granting access. If access fails, stop and check the prior trusted build.
Changing the bundle filename does not isolate history or credentials.

## Upgrade a paired PC

Use ordinary PowerShell as the original dedicated non-administrator on a
private NTFS volume. For a first installation use [Windows setup](setup-windows.md).
For an upgrade, proceed only with an independently reviewed Windows revision,
including its launcher, tests, dependencies and lockfile. A Mac release or a
successful GitHub check does not approve Windows code.

1. Stage a **separate** clean checkout at the reviewed full SHA. For Phase D,
   use [prepare the Windows checkout](../development/PHASE_D_COMPLETION_REPORT.md#3-prepare-the-windows-checkout).
   Its locked dependency setup may download packages. Use the checkout's own
   Python 3.11 x64 environment and pass the offline checks before activation.
   Never pull over a running checkout or reuse a different revision's environment.
2. Reserve the PC for Lab. In the same PowerShell session, follow the
   [hardware verification and approval block](../development/PHASE_D_COMPLETION_REPORT.md#4-verify-local-hardware-and-configure-the-agent)
   through `tailscale serve status`. Check the independent model SHA-256,
   exact approved tag, Q4_K_M, 8,192 context, loopback-only Ollama and
   RTX 5080. The local `configure` command replaces the approval and keeps
   the journal intact. The [supervisor](../../services/lab-agent/lab_agent/supervisor.py)
   verifies the pinned SHA and clean tree before and after each job.
3. Confirm the existing private Tailscale Serve route from HTTPS 8844 to
   `127.0.0.1:48731`. Keep Funnel disabled. Skip the new mapping and
   first-pair instructions. Stop if any previous check failed.
4. After checking the private route, start the existing pairing from the
   same checkout. Use this command alone for a routine restart.

```powershell
.\.venv\Scripts\python.exe -I services/lab-agent/agent.py serve
```

5. On Mac, open **Tests**. Verify the same PC, approved SHA, tag and digest,
   and reopen historical work. Run **Windows compatibility** and check the
   saved result. With approval for live inference, run a fresh **Hardware
   diagnostic** before qualification or Landscape. Windows checks the owner's
   latest diagnostic against the current SHA, tag, digest and context. Follow
   [physical acceptance](../development/PHASE_D_COMPLETION_REPORT.md#physical-acceptance-still-required).
   If a login shortcut exists, update its interpreter and working directory
   together after acceptance. Keep elevation off.

## Rollback and recovery

**Before reverting Windows to a pre-D agent**, use the D pair to finish and
sync **Windows compatibility** as the newest job. Verify it in History and
start no further jobs. This also applies when keeping the D Mac. Older agents
return the newest row without filtering. An older Mac cannot decode a D suite,
and a D Mac rejects a D suite in health without the negotiated extension.
If this preparation is impossible, keep or restore the reviewed D pair and
resolve sync first. Do not edit the journal to hide the row.

Stop the idle agent and repeat the local verification, `configure` and `serve`
steps from the previous approved checkout with its own Python, full SHA,
model tag and digest. Restore any login shortcut. Keep the current journal.
Repeat the connection and compatibility checks, then the authorized diagnostic.
Prefer the D reader for D archives. An older app cannot open those results.

- A hard restart marks a formerly active run `interrupted` with
  `agent_restarted`. Committed events survive. Lab never automatically
  reruns the benchmark. Sync the interrupted record before any new run.
- If the process lock is held or the journal version is unsupported, stop.
  Check the running process and return to the last compatible build. Never
  delete the lock, change the schema version or overwrite a newer journal
  with an old backup to roll back code. A stale backup can undo revocation.
- Skip `serve --pair`, `revoke` and **Forget device** during a routine upgrade.
  Forget removes only the Mac credential. Windows stores a verifier and cannot
  return the original bearer. A new pairing creates a different owner without
  access to old Windows runs. Existing Mac archives remain. For deliberate
  credential replacement follow [revocation and recovery](setup-windows.md#restart-recover-or-revoke).

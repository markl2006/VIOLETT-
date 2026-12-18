# Windows Agent updates

**Windows updates are manual.** A Mac app update leaves the Windows checkout,
approval, model and running jobs alone. Keep a working, compatible agent
when updating only the Mac. The current [Lab protocol](protocol.md) has no
update command. The [signed Windows workflow](#proposed-signed-windows-workflow)
below is a design for future review.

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

## Proposed signed Windows workflow

This proposal requires a separate implementation and review. Keep Windows
release authority independent of Mac signing, GitHub discovery, the Lab
pairing credential and the benchmark process.

1. **Publish a reviewed Windows release.** Sign a versioned manifest with a
   dedicated release key held outside the repository, apps and test hosts.
   Bind the product, channel, Windows architecture, increasing release number,
   expiry, full reviewed Git SHA, artifact length and SHA-256, lockfile hash,
   Python requirement, supported wire extensions and journal read/write versions.
   Include a reviewed Git bundle so the installed checkout retains the existing
   commit and clean-tree checks.
2. **Verify locally before execution.** An operator starts a separate Windows
   tool under the standard account. Use a fixed approved distribution origin
   and pinned verification key. Reject invalid signatures, expired or replayed
   releases, redirects, unexpected sizes, mismatched hashes and incompatible
   schemas before unpacking. Keep the highest accepted release number outside
   the checkout. Require independent verification of replacement keys and
   support revocation. Never trust a key supplied by the same download.
3. **Stage and approve.** Show old and proposed versions, SHA, signer, changes
   and compatibility. Require local approval of the reviewed revision. Prepare
   a fresh checkout with verified locked dependencies and disposable offline
   tests. No update request, URL, path, command or script crosses Lab v1.
   Never update model weights, copy pairing secrets or widen network access.
4. **Activate only while idle.** Drain and sync, stop the old process, take the
   exclusive lock and verify recoverable state. Preserve the old installation.
   Validate any required migration on a private copy first. Refuse an upgrade
   without a tested recovery path. Switch the approved checkout and launch
   target together, then verify pairing, old reports and new run replay.
5. **Recover explicitly.** On failure retain the prior approved installation,
   journal and diagnostics for inspection. Require local authorization for
   a specific safe rollback without lowering the replay protection threshold.
   Record release identifiers, decisions and outcomes without credentials or
   benchmark content. Test interrupted staging, stale signatures, disk pressure,
   locked or incompatible journals, lost connections and restart recovery
   before enabling distribution.

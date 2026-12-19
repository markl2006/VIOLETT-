# VIOLETT Lab installation readiness audit

**Decision** The updater is ready for release review. Installation is blocked.
Keep the existing Mac and PC installations running until both verified releases
are available. [Use the single installation guide for the MacBook and Windows PC](../lab/private-updates.md).

The [GitHub development branch](https://github.com/markl2006/VIOLETT-/tree/codex/lab-private-updates)
contains the [audited implementation and guide](https://github.com/markl2006/VIOLETT-/commit/1d93d509f32075c84eabe8aaf5c9566fb6052356).
The original implementation is `3ca0665db0533fd1d9b7a3c9c6053248060794df`.
This branch includes the Mac
signed updater at `8c00f94e3a23db016c14185e83c05f7e6addeb4a` and the separate
Windows Supervisor at `68c9671a67c0a6afd5da0265105bef9e9748514f`.
Lab is 0.5.0, Agent is 1.1.0, Supervisor is 1.0.0 and the paired protocol
and Windows journal remain v1.

**Release status on 18 December 2026** Public GitHub API reads showed
[main](https://api.github.com/repos/markl2006/VIOLETT-/branches/main)
with `protected: false`, zero [environments](https://api.github.com/repos/markl2006/VIOLETT-/environments)
and no published Lab tags among the first 100 [releases](https://github.com/markl2006/VIOLETT-/releases).
Both signing pins are empty. The immutable-release setting required
authentication, so an administrator must verify it. These observations
describe the audit date. Check again before publishing.

No production keys were created or read. No repository settings changed.
The push ran test-only Windows jobs on hosted runners. No pull request,
merge, release, deployment or installation occurred. The real Agent,
Tailscale, Keychain, history and production PRIME remained untouched.

## Findings corrected during the audit

- **Interrupted Windows journal.** A disposable writer was terminated after
  spilling uncommitted pages. The original read-only startup check could not
  recover the SQLite journal. [The corrected check](../../services/lab-supervisor/supervise.py)
  holds the launcher's exclusive lock, rejects redirected sidecars and opens
  only an existing database. SQLite can recover while application queries
  remain read-only. The original owner and bearer still authenticated.
- **Cross-process recovery.** A background reconnect could overwrite a
  dismissed or newer receipt. The writer now shares the transaction lock
  and waits for the next authenticated poll when busy. A replacement pairing
  and a backup app on a different version cannot confirm an old update.
- **Timing and stale releases.** A slow Keychain or Tailscale lookup could
  consume the restart budget before Windows received the request. The
  freshness check starts at the actual reservation request. An older Mac
  release now produces a clear error instead of a misleading current status.
- **Live status.** The dashboard pauses advisory reads during installation,
  discards stale responses and reloads the recovery notice when control returns.
  The active progress display continues throughout the operation.

## What is implemented

| Requirement | Implementation and evidence |
| --- | --- |
| Unified review | [Updates dashboard](../../apps/lab/src/Updates.tsx) shows both devices, installed versions, channel, compatibility, notes, release status and recovery. **Update Everything** enters one native approval. The existing standalone controls remain. |
| Windows first | [Native plan](../../apps/lab/src-tauri/src/agent/plan.rs) rechecks the peer, release, model and latest run. It waits for authenticated health on the exact replacement before Mac staging. Lost approval replies are observed without replaying consent. |
| Windows supervision | [Separate standard-user controller](../../services/lab-supervisor/supervise.py) verifies an independently signed manifest, bound bundle, exact version, commit and dependency hashes. Isolated slots, a durable trial record, a version floor and a previous good slot support recovery. |
| Private Mac build | [Private verifier](../../apps/lab/src-tauri/src/private.rs) and [offline builder](../../apps/lab/src-tauri/src/local_build.rs) admit a bounded source layout, fixed dependencies and permissions. Tauri verifies the signed package before use. A native app is compiled locally and ad hoc signed. The Developer ID channel retains its team checks. |
| Restart and recovery | [Scheduler](../../services/lab-agent/lab_agent/management.py) rejects busy or stale requests. The authenticated restart reservation expires after 120 seconds. [Atomic exchange](../../apps/lab/src-tauri/src/updates/handoff.rs) keeps the previous app and uses normal macOS launch. A per-attempt identifier and [receipt](../../apps/lab/src-tauri/src/updates/recovery.rs) track archive access and reconnection. |
| State preservation | The same app ID, archive, Keychain service and account, Tailscale peer, Windows journal, bearer verifier, model approval and data directories remain in use. The Supervisor supplies the active approved code SHA in memory. No history migration or re-pair is part of a routine update. |
| Release separation | [Private Mac](../../.github/workflows/lab-private-release.yml) and [Windows](../../.github/workflows/lab-agent-release.yml) use dedicated pins, protected environments, manual dispatch against an approved protected-main SHA and immutable versioned assets. Neither uses GitHub Latest for discovery. |

## Manual signing and GitHub setup

Complete these steps before first installation. Never use this development
commit itself as a release authorization.

- [ ] Follow the [private Mac key ceremony](../lab/private-release.md#establish-trust-once)
  and [Windows key ceremony](../lab/agent-release.md#establish-trust-once).
  Store encrypted private keys and passwords separately, outside all checkouts.
  Commit only the independently reviewed public values. The two blank pins
  intentionally prevent use of real releases.
- [ ] Require reviewed changes and passing checks on protected `main`. Protect
  `lab-private-v*` and `lab-agent-v*` tags from replacement or deletion.
  Enable immutable releases. Review the source and all distributable Git
  history for public disclosure. The existing repository uses public,
  credential-free downloads. Private use refers to local installation.
- [ ] Configure both environments below, each limited to the single `main`
  branch, with an independent required reviewer, no self-review and no
  administrator bypass. Verify access to Actions, runner availability,
  permissions and any billing restrictions before dispatch.

| Environment | Repository public pin | Environment variable | Environment secrets |
| --- | --- | --- | --- |
| `lab-private-release` | `apps/lab/src-tauri/private-updater.pub` | `LAB_PRIVATE_UPDATER_PUBLIC_KEY` | `LAB_PRIVATE_SIGNING_KEY` and `LAB_PRIVATE_SIGNING_PASSWORD` |
| `lab-agent-release` | `services/lab-supervisor/public-key.hex` | `LAB_AGENT_PUBLIC_KEY` | `LAB_AGENT_SIGNING_KEY` and `LAB_AGENT_SIGNING_PASSWORD` |

- [ ] After approval to integrate, have the release owner separately dispatch
  and approve each workflow using the full reviewed main SHA. Verify tags,
  immutable status, target SHAs, assets and signer fingerprints independently.
  Signing and publishing never install an update. No paid Apple membership
  is needed for the private build. The optional Developer ID workflow keeps
  its own [Apple and Tauri credentials](../lab/updates.md#one-time-maintainer-setup).

## Exact one-time installation

The following linked blocks are the installation procedures for this revision.
Run them only after release review and explicit approval to change each device.

1. [Finish and sync the last run and back up stopped state](../lab/windows-agent-updates.md#preserve-the-paired-installation).
   Keep the same accounts, Keychain, model approval and Tailscale identity.
2. **Mac** — [Run the complete zsh verification and build block, then use Finder](../lab/private-updates.md#one-time-mac-installation).
   Install Apple command line tools and native stable Rust via rustup. The
   block checks the main SHA, exact Mac public file fingerprint and immutable
   release, fetches locked dependencies and verifies all four assets. Install
   the newly built app at `~/Applications/VIOLETT Lab.app` only on that Mac.
   Stop on any macOS refusal. Verify the version and archive.
3. **Windows** — Pair only a [new PC](../lab/setup-windows.md#fresh-install-from-main).
   On an existing PC stop the idle manual launcher. Under the paired standard
   account [run the PowerShell enrollment and start blocks](../lab/private-updates.md#one-time-windows-installation)
   with the independent Windows SHA and raw public key fingerprint. This
   creates `%LOCALAPPDATA%\VIOLETT\LabSupervisor`. Do not enroll twice.
   Keep the controller running in that account. No persistent administrator
   session or system service is required.
4. Confirm the same PC, approved model and digest, Agent and Supervisor
   versions and previous reports. For subsequent releases use **Updates →
   Check for Updates → Update Everything**, inspect both targets and confirm
   once. Keep the Mac open and Windows awake until both versions reconnect.
   See [routine operation and recovery](../lab/private-updates.md#routine-updates).

## Verification evidence

| Check | Result and scope |
| --- | --- |
| React / TypeScript | Production frontend build passed. 127 Vitest cases passed across 11 files using mocked IPC. |
| Rust default and private channels | 57 passed in each configuration, no filters. Both included the Rust-to-Python loopback contracts and read-only public GitHub smoke test. Format, locked offline checks and Clippy with warnings denied passed. |
| Full Python discovery on macOS | 464 tests reported, 462 passed. The two Windows worker checks skipped here passed on Windows. Includes the POSIX release signature and bundle suite. |
| [Hosted Windows](https://github.com/markl2006/VIOLETT-/actions/runs/50381398310) | Agent jobs succeeded on Python 3.11 and 3.15. Each reported 24 tests and two skips covering the POSIX signing class and the non-Windows gate. Real Windows Job Object cancellation and a disposable supervised compatibility worker passed. |
| Supervisor | All 18 passed both locally and on hosted Windows Python 3.11. Windows exercised exclusive socket sharing. Trial promotion, missing or incorrect handshakes, rollback, interruption, anti-replay and preserved pairing use isolated fixtures. |
| Windows release packaging on macOS | Rehearsed an isolated clone at `1d93d50` with a disposable public key. Verified the signed manifest, full-history 8,317,197-byte bundle, staging and all 697 tracked files. No candidate program was executed. |
| Private Mac rehearsal | A temporary reviewed source copy and disposable Tauri key produced signed metadata and an archive. The real updater verifier checked both Darwin entries. The offline native arm64 app passed strict code-signature, bundle ID and plist checks. Six mutations of metadata, source, detached signatures and envelope text were rejected. No app was launched. |
| Existing Mac channel | Offline Tauri universal release build passed with signing explicitly omitted for this build check. Verified arm64 and x86_64 slices, bundle identifier and 0.5.0 plist. This is not a distributable release. |
| Infrastructure | Parsed all four Lab workflow YAML files. Release policy tests use simulated GitHub writes. Ruff and zsh syntax checks passed. The [guide check on Windows](https://github.com/markl2006/VIOLETT-/actions/runs/50381937098) parses both PowerShell blocks without executing them. |

See [reproduction commands](../lab/testing.md#signed-releases), [Windows Supervisor checks](WINDOWS_AGENT_SUPERVISOR_REPORT.md)
and the [private release verification job](../../.github/workflows/lab-private-release.yml).
The release job must build and verify the local Mac output before publication.

## Physical acceptance

These checks remain open. Use disposable data and accounts with explicit
authorization. Preserve evidence before scheduling any real installation.

- [ ] On a dedicated Windows x64 account exercise the actual NTFS enrollment,
  parent-to-child listener transfer across a real update, reboot during a
  trial and last-good recovery. Hosted component tests do not establish this.
- [ ] On a real paired Mac and PC, test no change, Windows only, Mac only
  and both updates. Verify the native dialog, active-run refusal, loss of
  connectivity, mismatched versions, rejected signatures, changed offers,
  interrupted launch and rollback. A new boot must authenticate before promotion.
- [ ] Test normal Finder and Launch Services behavior on the intended Mac,
  including Keychain prompts, an enforced launch denial and a slow start.
  Confirm the same history, notes, approvals, Tailscale identity, model digest
  and credentials after restart. Repeat on Intel before claiming Intel runtime
  acceptance. Use the [recovery instructions](../lab/private-updates.md#if-interrupted)
  if macOS refuses launch. Do not override security policy.
- [ ] Verify live GitHub approval and immutability settings, actual release
  signatures, authenticated reconnection and a two-version upgrade using
  the reviewed keys. Run the physical compatibility check and, when separately
  approved, a new hardware diagnostic for the new Windows SHA.

## Operational limits

- This workflow has two commit points. A healthy Windows upgrade stays in
  place if the later Mac step fails. A failed Windows trial prevents any Mac
  replacement. After an ambiguous Mac launch, inspect both copies before
  moving either one. Prior builds and Windows slots consume disk space.
- Private builds depend on a trusted native toolchain, local cache and free
  disk. Dependency changes, build authority changes, signing-key rotation or
  replacing the Supervisor require reviewed local maintenance. macOS may
  prompt again for Keychain access or refuse the launch.
- Release discovery examines the first 100 published entries. Windows checks
  on startup and hourly. New Windows offers expire after 30 days. Missing,
  inconsistent or inaccessible metadata can block updates. A release needing
  a newer Mac first requires separate approval for the compatible Mac build.
- The Supervisor controls lifecycle under a standard account. Signed code
  still runs with that account's rights. Keep production credentials and
  data isolated. No PRIME files changed.

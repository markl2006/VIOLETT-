# Windows Test Agent Supervisor implementation report

**Development branch** `codex/lab-agent-supervisor`, based on the unmerged
Mac updater work at `8c00f94e3a23db016c14185e83c05f7e6addeb4a`. Lab 0.4.0,
Agent 1.0.0, Supervisor 1.0.0, protocol and journal v1. The version increase
distinguishes supervisor-capable clients from the Mac-only updater build.

**Release status** Local implementation and offline verification complete.
Production enablement still requires signing setup, release approval and
physical Windows acceptance. No production PRIME change, live workstation
update, GitHub publication, merge or deployment occurred.

## Owner workflow

1. A maintainer establishes the [separate Windows release authority](../lab/agent-release.md)
   and releases a reviewed protected-main revision. Install the
   [verified Mac build](../lab/updates.md#first-signed-installation).
2. Follow the [one-time Windows installation](../lab/windows-agent-updates.md#one-time-windows-installation)
   from the paired standard account. Keep the manual installation intact,
   stop its idle launcher and verify the independent SHA and signer fingerprint.
   Install once, then start the supervisor at login. The first install
   needs network access and a current signed release. Pair new PCs once.
3. Subsequent releases appear in **Tests** after the automatic Windows
   check. Review the exact release and choose **Update Windows Agent**.
   Approve the native Mac dialog and keep Lab open. No PC interaction is
   needed for an ordinary update. Windows stages and verifies the package,
   restarts the agent, and waits for authenticated health before resuming
   benchmarks. Verify the new version and rerun the hardware diagnostic
   before qualification or standardized work.

## Implementation and evidence

| Capability | Evidence |
| --- | --- |
| Automatic discovery, version, protocol and compatibility | [Fixed GitHub channel](../../services/lab-supervisor/releases.py), [negotiated messages](../lab/protocol.md#supervisor-extension-1) and [Mac validation](../../apps/lab/src-tauri/src/protocol/supervisor.rs). Existing manual clients and agents have no installation path. |
| Notification and consent | [Tests panel](../../apps/lab/src/AgentUpdates.tsx) and [native approval](../../apps/lab/src-tauri/src/agent/supervisor.rs). Only the reviewed manifest ID is selectable. Every approval rechecks identity, protocol, version and sync. |
| Reviewed distribution | [Manual protected workflow](../../.github/workflows/lab-agent-release.yml) and [packager](../../scripts/lab_agent_release.py). Independent environment approval, detached Ed25519 manifest signature, artifact SHA-256 and size, exact commit and dependency pins. Agent releases preserve the Mac Latest feed. |
| Safe installation and restart | [Slot verifier](../../services/lab-supervisor/slots.py) and [controller](../../services/lab-supervisor/supervise.py). Fresh isolated trees, no network Git operations during an update, package installers, elevated service or external commands from the client. |
| Pairing, model and history | [Child launcher](../../services/lab-supervisor/child.py) combines the signed source revision with the existing approved model in memory. The PC keeps its journal, Mac keeps Keychain and history. No data migration. |
| Concurrency, failure and interruption | [Scheduler gate](../../services/lab-agent/lab_agent/management.py), [transactional state](../../services/lab-supervisor/state.py) and [recovery guide](../lab/windows-agent-updates.md#managed-recovery-and-storage). Trial startup needs two compatible Mac exchanges and a readiness acknowledgement. Rollback keeps the highest attempted version blocked. |

## Verification on macOS

| Check | Result |
| --- | --- |
| Isolated supervisor tests | 15 passed. Real disposable Ed25519 signatures, Git bundles, verified checkout, dirty bootstrap, mocked volume policy, loopback listener duplication, persisted pairing and journal, simulated activation, failure and rollback. |
| Focused Python regression and release tests | 128 passed, 2 Windows-only skips. Includes 9 Windows release policy and packaging tests with OpenSSL 3, temporary Git history and a simulated GitHub API. |
| Rust native tests | 39 passed, including the private Rust-to-Python HTTP contract with pairing, real handshake, busy rejection and simulated consent. Public GitHub smoke excluded. |
| React and TypeScript | Typecheck passed. 107 Vitest tests passed, including 15 Windows update tests with mocked native IPC. |
| Build and static checks | Locked offline universal Tauri 0.4.0 app built unsigned. Bundle ID, version, plist and arm64/x86_64 slices checked. Rust formatting, all-target checks, Clippy with warnings denied, Python Ruff, supervisor lock and workflow YAML parsing passed. |
| Full-tree offline rehearsal | Created a full-history bundle from the development checkout, signed test metadata with a disposable key and verified the detached tree, tracked contents and clean Git status. No packaged code ran. |

These tests do not exercise a real GitHub environment, production signing
key, native approval click, Win32 Job Object, Tailscale Serve or live GPU.
Run the [automated checks](../lab/testing.md) and
[release policy suite](../lab/agent-release.md#offline-release-tests)
when reviewing changes.

## Before enabling the channel

- [ ] Independently review the controller, application, all release inputs
  and history reachable in the bundle. Pin a new Windows signing public key.
  Configure protected main, immutable releases, the restricted
  `lab-agent-release` environment, independent reviewers and its dedicated
  variable and two secrets. Establish separate Apple and Mac updater signing.
  The public-key files in this branch deliberately grant no production trust.
- [ ] Run Windows CI on the reviewed changes. Test under a dedicated
  non-administrator Windows x64 login with disposable pairing and synthetic
  history. Verify successful bootstrap, socket sharing across real processes,
  Job containment, refusal of a second launcher and unchanged model approval.
- [ ] Check two approved increasing releases on the paired Mac and PC.
  Verify native cancellation, notification, no unattended install, an active
  benchmark blocking approval, normal update, same Keychain and journal owner,
  old results still accessible, and a successful compatibility run.
- [ ] In an isolated acceptance environment, interrupt staging and trial
  startup, disconnect the Mac during verification, then confirm automatic
  recovery, rejection of the failed version and a higher successor succeeding.
  Test Mac restart and reconnection separately. Inspect both release feeds.

Only the managed agent is remotely replaceable. Keep the PC logged in
and the supervisor running. The supervisor itself, dependencies, key
rotation, journal changes and any incompatible protocol need separate local
review. Old slots are retained for inspection. Monitor storage and protect
the dedicated account. A trusted signer and trusted installation account
are required. A process boundary cannot contain malicious signed code.

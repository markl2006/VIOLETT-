# VIOLETT Prime handoff

## Open Prime on the Windows PC

1. Open **VIOLETT Host Manager** on the desktop.
2. Choose **Open Prime** and sign in to the local browser.
3. Start a conversation or open the previous one from History. Use the microphone to record and send speech. Use **Stop** during generation and the speaker control beside a completed reply to replay it.

If the latest reply failed, choose **Retry reply** to reuse the same user message. An interrupted connection can also reconnect to the existing response. Prime saves each streamed chunk before sending it, so text already visible can survive a crash. A forced server exit during real GPU generation verified the recovered text and the in-place retry.

Prime runs on [127.0.0.1:8765](http://127.0.0.1:8765) using the installed Qwen3-4B-Instruct-2507 model on the Windows RTX 5080. Windows Task Scheduler launches **VIOLETT Prime Host** at owner sign-in. Closing the browser, Host Manager, and Codex leaves the scheduled host running. The machine must stay awake and the owner must stay signed in.

Use the [Windows host guide](HOST_SETUP_WINDOWS.md) for CLI controls, log paths, recovery, removal, and cold-boot acceptance. It also explains the existing Windows sleep policy and how to check it. The checked-out repository and the Prime-owned Python runtime remain required.

## What was commissioned

The running Prime host uses the existing local model and model router, Whisper, Kokoro, memory and vault tools. The new web path streams real replies, keeps ordered history on Windows, runs a single model with per-conversation input and cancellation, and uses the existing explicit approval mechanism for sensitive vault draft actions. The optional cloud route requires local owner opt-in and a per-turn selection. The hosted speech interaction uses push-to-talk and local Windows audio inference. The other existing G2, native audio preview, and experimental surfaces remain under the original runtime.

The installed browser app is available at the local URL. It uses an authenticated device session. Local TLS and two-device pairing were exercised with a certificate trusted only by the test client. The Windows host has no active Tailscale Serve mapping, and an actual Mac connection has not been verified. Follow [Connect a Mac](CONNECT_MAC.md) to install Tailscale, sign in on both devices, confirm the endpoint is private, pair the Mac browser, and run the cross-network and voice checks.

Live Windows speech-engine and browser audio graph checks passed. A witnessed live human speech round-trip and audible speaker output are pending owner acceptance. Host restart and performance evidence and precise test distinctions are recorded in the [test report](TEST_REPORT.md).

## Rollback

1. If you enabled remote access, remove the Prime-specific mapping and turn off the application gateway using [the Mac guide](CONNECT_MAC.md#disable-access-or-troubleshoot).
2. In the repository, run `& '.\VIOLETT Host Manager.cmd' Uninstall`. It requests a clean stop and removes the Prime task and desktop shortcut. It retains the local runtime, host configuration, logs, conversation history, and existing vault.
3. Reinstall with `& '.\VIOLETT Host Manager.cmd' Install -StartAfterInstall`. For a source-level rollback, stop Prime and compare the current files against the source-only snapshots in `%LOCALAPPDATA%\Violett\PrimeCommissionBackup-20261126T0817`. Restore only the changes you intend to revert. Back up any subsequent local edits before replacing files. Remove or archive only the newly added commissioning implementation files if you need to remove all Prime hosting code.

The existing Prime memory remains in the configured vault. The new `conversations.sqlite3` and `devices.sqlite3` browser stores live in the owner's Windows profile under `%LOCALAPPDATA%\Violett\PrimeHost\data`. The [Windows backup guide](HOST_SETUP_WINDOWS.md#back-up-browser-conversations) provides a command to make a private conversation-only snapshot and rehearse restoration in a separate directory. A real snapshot passed the restore check. The earlier VIOLETT Prime Uptime task and Genesis/Staging were outside the commissioning host.

# VIOLETT Lab on macOS

For Lab 0.5.0, use the [private Mac installation guide](private-updates.md#one-time-mac-installation)
to build locally and manage both devices without an Apple distribution account.
For a Developer ID installation, follow the [signed Mac installation and update guide](updates.md).
Earlier builds need a one-time manual installation of the first official
signed release. An unsigned source build cannot replace a signed installation
through the in-app updater. Keep these builds in separate locations.

If the app is already installed, open **VIOLETT Lab** in your Applications folder or run

```sh
open "$HOME/Applications/VIOLETT Lab.app"
```

## Updating an existing Phase B installation

Build version 0.2.1 from the reviewed revision using [Build from source](#build-from-source).
Quit the older copy before opening the new bundle. Keep the same macOS account,
application identifier, private history and Keychain entry. Check any Keychain
prompt against the trusted build. Rebuilding enables corrected History labels
and the new event summary. [Update the Windows agent](setup-windows.md#updating-a-paired-phase-b-agent)
to record the corrected result for future runs. A routine upgrade needs no new pairing.

**Completed** means the qualification finished and produced a validated result.
Review the runtime and evaluation counts separately. For older mixed runs, the
original agent label remains available in **Run details** and **Full event log**.

## Connect once

1. Complete the [Windows setup](setup-windows.md) on the reviewed workstation.
   Keep the agent open with its one-time code visible. Sign into the same private
   Tailscale network on this Mac. Use a user-owned, untagged Mac.
2. Open **Tests** (⌘5). **Refresh devices** reads local Tailscale status. Lab
   recognizes the Tailscale app in Applications and the usual Homebrew or
   `/usr/local/bin` CLI installations. The list shows Windows peers, including
   devices with no agent. Match the full name to the one shown by Serve on the
   PC. A sole online device can be preselected.
3. Enter the 12-character code directly into **Pairing code** and choose
   **Pair device**. It expires after five minutes or five attempts. Never send
   the code or credential through chat. If macOS prompts for Keychain access,
   check that the requesting app is your trusted build of VIOLETT Lab.
4. Check **Connected via Tailscale**, Windows and Python versions, NVIDIA driver,
   device VRAM, CPU and RAM readings, Ollama version, model and approved digest.
   A cold model can have no placement reading until it loads. Initial CPU
   utilization needs two observations. No manual IP, cloud model or GPU setup
   is required on the Mac.

## Run and inspect

- Start with **Run Diagnostic** in Tests or the dashboard shortcut. Each click
  requests local inference on Windows. The diagnostic checks the approved
  Qwen3.5 9B Q4_K_M model at 8,192 tokens. A passing diagnostic is required
  before running the seven-configuration qualification. Use **Windows
  compatibility** to run the offline test suite without model inference.
- In **Live inspector** (⌘6), follow current work or select an earlier task,
  run events or system samples. Inspect the released request, response, tool
  receipts, scores and timing. **Cancel** requests cancellation on the PC.
  Closing Lab leaves the worker running. Reopen to resume following it.
- The app retrieves terminal results, including failures, and saves them locally.
  Use **View results** or **History**. For qualification, compare configurations
  in **Experiments**. Select baseline or held-out, one to five blocks and a
  schedule seed in Tests. Held-out traces omit restricted content.
- In **History** (⌘4) use the pencil to name and categorize an experiment, label
  its engine version and record a hypothesis, summary and notes. Search across
  these fields and narrow by suite, category or status. An agent-verified SHA
  is read-only. Imported reports have no verified revision. Export to a new
  private JSON filename. An export contains the original benchmark report,
  excluding local notes and the separate timeline. For a run with no final
  report, it contains the retained run and events.
- If disconnected, keep Lab open. Check the agent and both Tailscale clients.
  Lab retries automatically. Never run a second copy to recover a lost click.
  If the name, node ID or pairing changes, revoke on Windows, choose **Forget
  device** on the Mac and pair again. This is also the recovery path after a
  successful code exchange followed by failed Keychain storage.

## Build from source

Use Xcode Command Line Tools, a current stable Rust toolchain with Cargo, and Node.js
24 or 26 with npm. Check with `xcode-select -p`, `rustc -V`, `cargo -V`, `node -v`
and `npm -v`. The first build downloads locked dependencies. From the repository root
run the following for a development window.

```sh
cd apps/lab
npm ci
npm run tauri -- dev
```

Quit the development process before building the standalone native application.
From the same `apps/lab` directory run

```sh
npm run tauri -- build --bundles app
open "src-tauri/target/release/bundle/macos/VIOLETT Lab.app"
```

For a first development install, quit the app and copy it to a separate destination.

```sh
mkdir -p "$HOME/Applications"
test ! -e "$HOME/Applications/VIOLETT Lab Development.app" &&
  ditto "src-tauri/target/release/bundle/macos/VIOLETT Lab.app" "$HOME/Applications/VIOLETT Lab Development.app" &&
  open "$HOME/Applications/VIOLETT Lab Development.app"
```

The local build targets the build Mac's architecture. It is not a notarized distribution.
Offline review in the release app requires no web server, Node, Python, Tailscale or Ollama. Remote testing requires Tailscale and the Windows agent.

## Review results

- With an empty library the dashboard opens a labeled example generated by the offline
  [comparison fixture](../../tests/test_diagnostics.py). Injected hardware, model and
  response data are synthetic. Timing reflects the local harness only.
- Choose **Import JSON** (⌘O) and select a private [qualification report](../qualification.md).
  The file must be UTF-8 and at most 8 MiB. A UTF-8 BOM is accepted. Both historical
  and V1.1 baselines have seven tasks per configuration. The held-out suite has nine.
  Each schedule has seven configurations and one to five trials. Numbers must fit
  JavaScript's safe range. Interrupted schedules can have fewer rows.
- Select a task outcome or point on the latency plot. Filter by configuration, trial,
  outcome or search text. Inspect evaluation, generation rounds, resources and the
  recognized task JSON. V1.1 also has a **Diagnostics** tab for model proposals,
  tool execution, verification and evidence checks. **Run details** includes metadata, environment checks,
  interruption probes and the full recognized report JSON.
- **Experiments** compares configurations within a report. For V1.1, select a task
  to narrow the scores, performance and resource tables. **History** reopens imports
  and removes the local copy after confirmation. The newest import reopens at launch.
  Reimporting the same normalized content moves it to the top without adding a duplicate.
  The example remains separate unless imported explicitly.

See [security](security.md) for storage boundaries and [testing](testing.md) for
acceptance checks.

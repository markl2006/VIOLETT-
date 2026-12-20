# VIOLETT Lab on macOS

For **Update Everything**, use the [Windows manager](development-windows.md)
and [dedicated Mac install](development-macos.md) after pairing. The manual
build below supports [Run Tests & Report](test-report.md) on its own.

For a first install, [build from source](#build-from-source) and then
[connect once](#connect-once) if you want to run tests on Windows.
Lab opens in **Simple**. **Results** works offline. Choose **Advanced**
at the upper right for **History**, **Compare**, **Intelligence Landscape**
and the numbered shortcuts below. See the [interface guide](interface.md).

## Existing installations

1. Let any run finish and confirm its result appears in **History**. Save
   annotations and quit Lab. Keep your old app and back up the entire
   `~/Library/Application Support/com.violett.lab/` directory privately,
   including the database and any SQLite sidecars.
2. [Build a separate app](#build-from-source) under the same macOS account.
   Keep the identifier `com.violett.lab` and the existing Keychain entry for
   `com.violett.lab.agent.v1`. Run only one copy at a time. A different build
   can prompt for Keychain access. Verify the requesting app before allowing it.
3. Reopen a known experiment and check the run ID, notes and timeline.
   For a paired PC, follow [existing Windows pairings](setup-windows.md#existing-pairings).
   Open **Tests** and let **Checking pairing…** finish. Check the existing
   device, protocol v1, approved SHA, model and digest. If history or pairing
   appears missing, check the account, app and device identity before doing
   anything else. Do not reset the pairing.

**Completed** means the qualification finished and produced a validated result.
Review the runtime and evaluation counts separately. For older mixed runs, the
original agent label remains available in **Run details** and **Full event log**.

## Connect once

1. Complete the [Windows setup](setup-windows.md) on the reviewed workstation.
   Keep the agent open with its one-time code visible. Sign into the same private
   Tailscale network on this Mac. Use a user-owned, untagged Mac.
2. Choose **Pair workstation** on the Dashboard or **Advanced → Tests** (⌘5).
   **Refresh devices** reads local Tailscale status. Lab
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

- Start with **Windows compatibility** to run the offline test suite without
  model inference. When ready for local inference on Windows, use **Run
  Diagnostic** in Tests or the Advanced dashboard shortcut. It checks the approved
  Qwen3.5 9B Q4_K_M model at 8,192 tokens. A passing diagnostic is required
  before the seven-configuration qualification or a live **Intelligence
  Landscape** smoke run.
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
  For a confirmed device identity change or failed Keychain storage after a
  successful exchange, read the [recovery steps](setup-windows.md#restart-recover-or-revoke)
  first. Revoking and pairing again disconnects the new owner from prior
  Windows records. Already saved Mac archives remain available.

## Build from source

Use Git, Xcode Command Line Tools, stable Rust with Cargo and Node.js 24
or 26 with npm. Start in a reviewed local checkout containing this guide.
If you need a fresh checkout after merge, run the following in Terminal.
Use the full approved commit SHA from review. Keep the old checkout intact.

```sh
(
  set -eu
  printf 'Reviewed commit SHA on main > '
  read -r revision </dev/tty
  printf '%s\n' "$revision" | grep -Eq '^[0-9a-f]{40}$'
  lab="$HOME/VIOLETT-Lab"
  test ! -e "$lab"
  test ! -L "$lab"
  git clone --no-checkout --single-branch --branch main https://github.com/markl2006/VIOLETT-.git "$lab"
  cd "$lab"
  git merge-base --is-ancestor "$revision" origin/main
  git switch --detach "$revision"
)
```

After a successful fresh clone, run `cd "$HOME/VIOLETT-Lab"`. For an existing
checkout, start at its root. Supply the reviewed SHA at the prompt. This
build stops if the checkout differs or a command fails. The first build
can download locked dependencies. Build in a separate checkout from any
app running out of a build directory.

```sh
(
  set -eu
  printf 'Full SHA of reviewed checkout > '
  read -r revision </dev/tty
  head_sha=$(git rev-parse --verify HEAD)
  changes=$(git status --porcelain)
  test "$revision" = "$head_sha" || { echo 'Wrong revision'; exit 1; }
  test -z "$changes" || { echo 'Use a clean checkout'; exit 1; }
  xcode-select -p
  cd apps/lab
  export CARGO_TARGET_DIR="$PWD/src-tauri/target"
  npm ci
  npm run tauri -- build --bundles app --no-sign -- --locked
  app="$PWD/src-tauri/target/release/bundle/macos/VIOLETT Lab.app"
  plutil -lint "$app/Contents/Info.plist"
  test -x "$app/Contents/MacOS/violett-lab"
  printf 'Built %s at %s\n' "$head_sha" "$app"
)
```

Continue only if the final `Built` line shows the approved SHA. A failed build
can leave an older app in the output folder. In Finder use **Go → Go to Folder**
with the printed path to locate the bundle. Open it directly or copy it to a
new, empty folder in your home directory first. Keep the old app intact.

This local bundle targets the build Mac's architecture and needs no Apple
Developer membership. If macOS blocks launch, stop and check the build and
system policy. Leave Gatekeeper and quarantine protections in place.
Offline review in the packaged app needs no web server, Node, Python,
Tailscale or Ollama. Remote testing requires Tailscale and the Windows Agent.

For frontend development, quit the packaged app first. From `apps/lab`
after `npm ci`, run `npm run tauri -- dev`. Use a disposable account for
test data and the packaged app for real pairing. See [automated checks](testing.md).

## Review results

- With an empty library the Advanced dashboard opens a labeled example generated by the offline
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
  and removes the local copy after confirmation. The newest archive reopens in Advanced.
  Reimporting the same normalized content moves it to the top without adding a duplicate.
  The example remains separate unless imported explicitly.

See [security](security.md) for storage boundaries and [testing](testing.md) for
acceptance checks.

# Testing VIOLETT Lab

## Two-button acceptance

Use the following checks on the real machines after merge. Record the
reviewed main SHA and any failure details privately. Keep credentials,
device names and personal information out of shared reports.

- [ ] Sync pending jobs and back up the stopped Windows journal and Mac
  archive including SQLite sidecars. Keep the original apps, pairing,
  Keychain entry, approved model and private Serve mapping.
- [ ] Complete [Windows setup](development-windows.md) followed by
  [Mac setup](development-macos.md) at the same SHA. For an existing PR #21
  controller use that guide's maintenance path. Start one manager and one
  dedicated Mac app. Reopen an old experiment and verify its ID and notes.
- [ ] Match both dashboard commits and check the model tag and digest in **Tests**. Confirm GPU,
  driver, placement and context with the PC. Cancel the native update prompt
  once and verify that both running revisions stay unchanged.
- [ ] Approve a matching SHA with **Update Everything**. Confirm **SUCCESS**
  and both full SHAs. When a later reviewed main is available, repeat and
  confirm Windows activation, automatic Mac relaunch, unchanged pairing,
  previous History and the same deployment ID at verification.
- [ ] Run **[Run Tests & Report](test-report.md)** with Ollama reserved.
  Check the six History stages, diagnostic evidence, 49 and 63 turns and
  four public questions per arm in each smoke preset. Inspect missing data
  and failures individually. Reopen after restarting Lab and confirm that
  the same IDs, timestamps, provenance and notes remain available.
- [ ] Cancel a separate report while compatibility is running. Confirm no
  downstream submission, check the terminal status and retain the partial
  evidence. Test a temporary disconnect during a separate job. Reconnect
  and confirm a single Windows run ID and a single saved record.
- [ ] If a host fails during real use, follow [deployment recovery](architecture.md#deployment-recovery).
  Use disposable installations for deliberate fault injection. Never interrupt
  a live installation to simulate loss of power.

The original [hardware acceptance checks](#real-mac-and-rtx-5080-acceptance)
remain useful for detailed inspection. A hosted runner cannot attest to
the physical pair or its benchmark performance.

The optional [Phase E pilot runbook](phase-e.md) covers the separate paired
assistant workloads and their injected archive checks.

## Automated checks

Use a reviewed checkout and the [Mac build prerequisites](setup-macos.md#build-from-source),
plus uv and Python 3.11. From the repository root on macOS, run the following.
Dependency setup can download locked packages. The tests use temporary
archives and agent journals. The build step neither installs nor launches Lab.

```sh
(
  set -eu
  UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --frozen --python 3.11
  PYTHONPATH=src:tests .venv/bin/python -B -m unittest discover -s tests -v
  cd apps/lab
  export CARGO_TARGET_DIR="$PWD/src-tauri/target"
  npm ci
  npm run typecheck
  npm test
  cargo fmt --manifest-path src-tauri/Cargo.toml --check
  cargo check --manifest-path src-tauri/Cargo.toml --locked
  cargo clippy --manifest-path src-tauri/Cargo.toml --locked --all-targets -- -D warnings
  cargo test --manifest-path src-tauri/Cargo.toml --locked -- --include-ignored --skip public_repository_smoke
  npm run tauri -- build --bundles app --no-sign -- --locked
  app="src-tauri/target/release/bundle/macos/VIOLETT Lab.app"
  plutil -lint "$app/Contents/Info.plist"
  test -x "$app/Contents/MacOS/violett-lab"
)
```

The skipped smoke test reads public GitHub metadata. To opt in, run this
from the repository root with network access.

```sh
VIOLETT_LAB_PUBLIC_SMOKE=1 cargo test --locked --manifest-path apps/lab/src-tauri/Cargo.toml github::tests::public_repository_smoke -- --ignored
```

For a Windows-only check, use a disposable [reviewed Agent checkout](setup-windows.md#1-prepare-a-reviewed-local-copy)
after dependency setup. In a fresh PowerShell window at its root, run the
Agent and worker tests, then the full offline suite. The latter writes
private logs under `runtime\windows-tests`. Neither requires a paired machine,
a real model or a running Agent.

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_lab_agent*.py' -v
if ($LASTEXITCODE -ne 0) { throw 'Agent tests failed' }
.\.venv\Scripts\python.exe scripts/windows_tests.py
if ($LASTEXITCODE -ne 0) { throw 'Windows tests failed' }
```

The Rust tests check schema projection, count and median consistency, absent scores,
unsafe paths, file size, BOM handling, duplicate imports, reopen, corruption and
removal. The React tests use mocked IPC and jsdom. They exercise filters, drill-down,
missing data, unknown prompt sets, inert text rendering, import and history. Test the
native picker separately in the packaged application.

## Generate fresh private test files

For Phase C, see the [offline and public discovery checks](../development/PHASE_C_OVERNIGHT_REPORT.md).
The optional live GitHub test requires an explicit environment flag. The
bundled [mixed comparison example](../../apps/lab/fixtures/mixed-v11.json)
uses the existing `MixedPerformance` driver from `tests/test_lab_agent.py`
with the same injected baseline harness below. Expect 49 captured turns,
45 runtime successes, four evaluation misses and 14 conversation turns for
review. All device and model data in both examples are simulated.

Run this from the repository root. The existing comparison harness uses an injected
HTTP transport and synthetic GPU and RAM readers. Its explicit `live=True` flag is
part of the benchmark API. The provider routes requests to the in-process fixture.
No Windows host or model is needed.

```sh
PYTHONPATH=src:tests uv run --frozen --python 3.11 python - <<'PY'
import asyncio
import json
import tempfile
from pathlib import Path

from test_diagnostics import Comparison, DIGEST, qualify, ram
from test_qualification_v11 import Heldout

root = Path(tempfile.mkdtemp(prefix="lab-qualification-"))
for fault, repeats in [("", 1), ("quality", 2), ("changed", 1), ("heldout", 5)]:
    suite = "heldout" if fault == "heldout" else "baseline"
    fixture = Heldout() if suite == "heldout" else Comparison(fault)
    result = asyncio.run(qualify(
        fixture.provider, DIGEST, live=True, sample=fixture.sample,
        memory=ram, repeats=repeats, suite=suite,
    ))
    assert result["scope"] == "injected"
    data = json.dumps(result, allow_nan=False)
    assert "private" not in data
    path = root / ((fault or "success") + ".json")
    path.write_text(data, encoding="utf-8-sig")
    print(path)
PY
```

The bundled [example](../../apps/lab/fixtures/baseline-v11.json) comes from the
successful V1.1 baseline case. The [legacy test input](../../apps/lab/fixtures/qualification.json)
uses the same injected driver on revision `2907233`. The two review messages per configuration are scripted.
The model digest, device readings and server version describe the fixture. Timestamps
and harness durations change between invocations. Never replace this example with
a personal run. Review every field before updating the bundled file.

## Desktop acceptance

1. Launch the release bundle without Vite. Open **Example report**. Check for the
   disconnected agent, simulated hardware and 49 successful turns. Expect 35
   automatically passed outcomes and 14 conversation turns for human review.
2. Import `success.json`. Select **Full** × **Multistep**. Verify lookup and calculation
   receipts, the independent answer and tool scores, 300 input and 12 output tokens,
   and before/after resource readings. The absence of a full prompt trace is explicit.
   V1.1 diagnostics should include source attribution and verified evidence.
3. Import `quality.json`. Expect 84 of 98 runtime successes. In each trial check seven
   output-limit failures and seven unsupported claims. Filter tasks and confirm
   missing input counts and decode rates remain unavailable. Compare configurations
   and view both interruption probes.
4. Quit, relaunch and confirm that the same report ID and results reopen. Reimporting
   the same report should keep one archive entry. Cancel a pick and try a JSON file
   with a different schema. Neither should replace the selected run.
5. Import `heldout.json`. Expect 315 captured turns across five trials. Use
   **Experiments** to compare a single task. Check that the two conversations stay
   separate and the board task shows only the applicable score.
6. Import `changed.json`. Expect an incomplete schedule with no tasks and a digest
   mismatch. Open an older report in **History**, then remove only the test copies.
   Check that the original files are unchanged.

## Remote contract tests

The [integration test](../../apps/lab/src-tauri/src/agent/tests.rs) requires the
repository's Python 3.11 virtual environment. It starts the real agent HTTP
handler and journal on ephemeral loopback. Only the test client permits plain
HTTP and supplies a fixture identity header. An injected runner exercises real
diagnostic, baseline, held-out, IFEval and MMLU-Pro harnesses with scripted provider and device
data. The [test worker](../../apps/lab/src-tauri/tests/contract.py) stubs the
wire platform and scope in memory for client validation. It cannot run through
the Windows service CLI. Results go to a temporary test database.

The test exercises authentication rejection, single-use pairing, duplicate starts,
cursor replay after losing the client session, multi-page delivery, cancellation,
archive reopen and removal. Unit tests also cover malformed telemetry, source
and label separation, resource budgets, owner isolation and interrupted agent
recovery. The desktop component tests mock IPC. They do not qualify a workstation.

The mixed baseline fixture exercises 49 tasks with four output limits and four
unsupported answers. Require a completed execution, 45 runtime successes and
four evaluation misses. The HTTP test reopens SQLite, checks the original report
and retries the same ID without restarting a worker. The Rust test verifies the
terminal counts, checks archive annotations and immutable provenance after reopen,
and replays the original Phase B failure spelling. Separate negative tests cover
missing trials, duplicates, wrong settings, summaries, identity, placement,
interruption checks and trace mismatches. Trace tests reconcile task timings,
round usage, context, tool checks and resource snapshots including missing counters.

## Real Mac and RTX 5080 acceptance

The owner confirmed Phase B pairing, monitoring, a live diagnostic and a full
49-task qualification on the RTX 5080. The older agent misclassified the mixed
result. **Live B.1 acceptance remains pending.** Local replay can check preserved
evidence but cannot confirm current device readings, Windows process containment
on this PC, Keychain access after a rebuild or actual tailnet recovery.

1. Sync any remaining work. Follow the [paired Windows setup](setup-windows.md#existing-pairings)
   and [Mac rebuild](setup-macos.md#existing-installations).
   Keep the existing pairing. Record versions, reviewed SHA, approved tag and digest,
   driver, context, UTC and run IDs privately. Keep tokens, logins, machine names,
   paths and report text out of shared logs.
2. Open the previous experiment offline. Expect **Completed**, 49 / 49 captured,
   45 / 49 runtime successes, four runtime failures and four evaluation misses.
   Check the original status in the event log. Confirm the same local ID. The
   historical counts apply only to that recording.
3. Start the agent with `serve`. In **Tests**, verify Tailscale connectivity,
   approved revision and model. Compare GPU, driver, VRAM and utilization with
   `nvidia-smi` and loaded context and placement with `ollama ps` at similar times.
   Run **Windows compatibility** and compare the summary with the private PC log.
4. Press **Run Diagnostic**. Require a live Windows report with `ok=true`, the
   approved digest and full GPU placement at 8,192 tokens across all six probes.
   Inspect the verified tool workflow, cancellation and foreground recovery.
5. Run **Cognitive qualification** with baseline, one repetition and seed 313.
   Close the Mac app during execution, reopen and follow the same ID. Check for
   contiguous sequence numbers, one terminal event and one History entry. Expect
   **Completed**, no run error and 49 distinct turns across seven configurations.
   Check runtime successes plus failures equal 49. Compare misses, tool receipts,
   latency, usage and checkpoints with the [telemetry checks](telemetry.md#checking-one-qualification).
   Preserve every failure. A different score is valid. Do not induce failures
   by altering the model, prompts or restrictions.
6. Add a name, engine version and notes. Export the report to a private file.
   Quit Lab, stop the idle agent and reopen Lab. Compare annotations, tag, digest,
   verified SHA, IDs, timeline and a second export. The report content must match.
   Restart the agent. Confirm pairing persists and no run starts or duplicates.
7. Cancel a separate active compatibility run. Expect one cancellation, retained
   events and no completion scores. In a disposable test session, interrupt the
   agent unexpectedly during another compatibility run, then restart it. Require
   `interrupted`, `agent_restarted`, retained events and no automatic retry.
   Ctrl+C is a graceful shutdown and may record cancellation. Verify the next
   diagnostic succeeds. Leave revocation tests to isolated pairings because
   revoking disconnects the existing owner from its Windows records.

Keep malformed messages, conflicting IDs, over-budget work and unsupported
parameters in the automated negative tests. Never intentionally overload the PC.
A passing offline or hosted CI job cannot close the live acceptance gate.

# Testing VIOLETT Lab

## Automated checks

From the repository root on macOS, run the following.

```sh
uv sync --frozen --python 3.11
uv sync --project services/lab-supervisor --locked --no-build --python 3.11
services/lab-supervisor/.venv/bin/python -I -B -m unittest discover -s services/lab-supervisor/tests -v
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -v
cd apps/lab
npm ci
npm run typecheck
npm test
cargo fmt --manifest-path src-tauri/Cargo.toml --check
cargo check --manifest-path src-tauri/Cargo.toml --locked
cargo test --manifest-path src-tauri/Cargo.toml --locked -- --include-ignored
npm run tauri -- build --bundles app
open "src-tauri/target/release/bundle/macos/VIOLETT Lab.app"
```

The supervisor tests use their own locked environment. The benchmark runtime
has no signing dependency. See the [Windows update acceptance checklist](../development/WINDOWS_AGENT_SUPERVISOR_REPORT.md)
for the separate physical checks and the [release guide](agent-release.md)
for signing tests. Use the signed app for real pairing.

The Rust tests check schema projection, count and median consistency, absent scores,
unsafe paths, file size, BOM handling, duplicate imports, reopen, corruption and
removal. The React tests use mocked IPC and jsdom. They exercise filters, drill-down,
missing data, unknown prompt sets, inert text rendering, import and history. Test the
native picker separately in the packaged application.

## Signed releases

The [Rust checks](../../apps/lab/src-tauri/src/updates/tests.rs) use a
disposable signing vector with an inert text entry. Both Tauri target
selections are verified without a network or install. The [React tests](../../apps/lab/src/Updates.test.tsx)
use simulated IPC. From the repository root, run the offline release checks
without Apple, GitHub or updater credentials.

```sh
python3 -m unittest discover -s tests -p 'test_lab_release*.py' -v
python3 -m unittest discover -s tests -p 'test_lab_private_release.py' -v
python3 -m unittest discover -s tests -p 'test_lab_agent_release.py' -v
bash -n scripts/lab_release_macos.sh
cargo test --locked --manifest-path apps/lab/src-tauri/Cargo.toml updates::tests
cargo test --locked --manifest-path apps/lab/src-tauri/Cargo.toml --features private-updates -- --include-ignored --skip public_repository_smoke
(cd apps/lab && npm test -- Updates.test.tsx)
```

Use Python 3.11 or later. The [release runbook](updates.md#recovery-and-acceptance)
covers signing, a real two-version update, testing on both architectures and
preservation of data and pairing. A fixture pass does not establish these.
For the private channel follow the [two-device acceptance checklist](../development/PRIVATE_UPDATES_REPORT.md#physical-acceptance).
The [readiness audit](../development/PRIVATE_UPDATES_REPORT.md#verification-evidence)
also ran both complete native suites from the repository root using the existing
dependency cache. The opt-in smoke test reads public GitHub metadata. The two
agent contracts run against a local fixture and require the root Python environment.

```sh
VIOLETT_LAB_PUBLIC_SMOKE=1 cargo test --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml -- --include-ignored
VIOLETT_LAB_PUBLIC_SMOKE=1 cargo test --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml --features private-updates -- --include-ignored
```

Pushes that change Windows update inputs or the installation guide on
`codex/lab-private-updates` run the Windows test matrix with read-only permissions.
These jobs use disposable GitHub runners. The desktop CI job runs on pull
requests. All three release workflows remain manual.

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
diagnostic, baseline and held-out harnesses with scripted provider and device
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

1. Sync any remaining work. Follow the [paired Windows upgrade](setup-windows.md#updating-a-paired-phase-b-agent)
   and [Mac rebuild](setup-macos.md#updating-an-existing-phase-b-installation).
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

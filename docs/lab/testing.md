# Testing VIOLETT Lab

## Automated checks

From the repository root on macOS, run the following.

```sh
uv sync --frozen --python 3.11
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

The Rust tests check schema projection, count and median consistency, absent scores,
unsafe paths, file size, BOM handling, duplicate imports, reopen, corruption and
removal. The React tests use mocked IPC and jsdom. They exercise filters, drill-down,
missing data, unknown prompt sets, inert text rendering, import and history. Test the
native picker separately in the packaged application.

## Generate fresh private test files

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

## Real Mac and RTX 5080 acceptance

**Pending until observed on the owner's hardware.** Follow the
[Windows installation](setup-windows.md) and [Mac pairing](setup-macos.md).
Record the app version, reviewed SHA, approved model tag and digest, driver,
Ollama version, UTC, context, run ID and any interruptions privately. Never
record bearer tokens, pairing codes, tailnet logins or Windows paths in a PR.

1. Launch the installed Mac bundle without Vite. Verify the selected device and
   live Windows, RTX 5080 and Ollama readings against the PC. Check an incorrect
   pairing code is rejected before using the real one.
2. With a quiet PC, press **Run Diagnostic**. Follow live events, then choose
   **View results**. Require a Windows live report with `ok=true`, matching
   digest, successful generations and full GPU placement at 8,192 after all
   six probes. Check NVIDIA device samples alongside Ollama's model VRAM.
   Inspect memory, follow-up, verified lookup and calculation, evaluation,
   cancellation and foreground recovery. An idle screenshot is insufficient.
3. Quit the Mac app and reopen with the PC disconnected. Retrieve the same run
   from History, inspect the same timeline and compare the exported report.
   Edit local metadata and confirm the evidence and revision stay unchanged.
4. Reconnect. Run compatibility and check summary counts against the private
   Windows log. Run one baseline qualification block after the diagnostic.
   Check for 49 attempts across seven configurations. Separate unsuccessful
   turns from incorrect answers, human review and missing measurements.
5. In a separate trial, close or temporarily disconnect the Mac while Windows
   works. Reconnect and verify one run ID and a continuous event sequence.
   Cancel an active run and check for a terminal cancellation and subsequent
   healthy readings. Observe the device until it settles. The external server
   can still be finishing work after the client disconnects.
6. Restart the agent and check that pairing persists. After an unexpected agent
   exit during work, require an interrupted run with retained evidence and no
   automatic rerun. A clean stop can record cancellation. Verify a new diagnostic
   still runs. Test revocation last, after syncing all results. The former token
   must be rejected. Use a new code for further work.

Keep malformed messages, conflicting IDs, over-budget work and unsupported
parameters in the automated negative tests. Never intentionally overload the PC.
A passing offline or hosted CI job cannot close the live acceptance gate.

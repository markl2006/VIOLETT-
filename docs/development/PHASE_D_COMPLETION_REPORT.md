# VIOLETT Lab Phase D completion report

**Final audit · 18 December 2026 · Offline checks passed. Workstation acceptance remains open.**

Two standardized **smoke** presets have executable paths. Both use authentic
public samples. The audit ran both with scripted responses and simulated
device data. **Zero full benchmark suites and zero live Qwen runs were
verified.** No result here establishes that orchestration improves Qwen.

| Item | Evidence |
| --- | --- |
| Development branch | [codex/lab-phase-d](https://github.com/markl2006/VIOLETT-/tree/codex/lab-phase-d) |
| Audit target | `VIOLETT_LAB_PHASE_D_ENGINEERING_SPEC.md`, SHA-256 `86e85a3072f5162e36c7ccf4152191dd226e38dfb60cc81891ec1f820738c85a` |
| Phase C base | `9584b64b47533379e3c1f65147a4c4a836d72428`, including B.1 `9ea10fa87f1d4bb2e4b4745be41336e76425f357` |
| Tested implementation, including audit correction | `e4e1d7ec635391faa2f961529b2c3f1e489fb012` |
| Original handoff | [Phase D audit and historical installation record](https://github.com/markl2006/VIOLETT-/blob/e730804e2c5a3b63eb1762dadcffa3047e78fc49/docs/development/PHASE_D_COMPLETION_REPORT.md). For current installations follow the [local build guides](#install-or-update-after-review). |
| Scope | Branch publication only. No PR, merge, installation, deployment, candidate execution, production PRIME edits or paid provider calls. B.1 and C remain separate. |

## Acceptance criteria against the original specification

| Gate | Audit finding | What remains |
| --- | --- | --- |
| D1 · Standardized evaluations | Both allowlisted presets have a loader, manifest, scorer, supervised Windows code path, paired traces and validated results. Offline replay passed. | Live acceptance requires the approved PC and model. Full evaluations are disabled. |
| D2 · Intelligence Landscape | Catalog, controls, results, category filters, matching, provenance, reference review and historical views passed fixture and archive tests. | Verify a real paired archive and Keychain. No authenticated results for other models were supplied. |
| D3 · Efficiency | Tests verified per-call aggregation, missing values, context accounting, sampled resources, retrospective budgets and cost arithmetic. | Validate readings on hardware. No measured energy, attributed GPU time or confirmed bills. |
| D4 · Longitudinal cognition | The deterministic fixture reset and reproduced an identical result twice. | Real elapsed days, model behavior and human ratings remain unmeasured. |
| Integration | Legacy history, 49-attempt qualification logic, pairing, replay, Compare and Phase C read-only discovery passed focused checks. | Repeat on physical machines. Two Windows process tests were skipped on Mac. |

See [validation](#validation-on-macos-arm64), [installation](#install-or-update-after-review)
and the [workstation checklist](#physical-acceptance-still-required).

## What changed

- `7497903` recorded the integration plan. `ae777a3` added [two pinned offline adapters](../../benchmarks/standardized/README.md),
  source and license notes, deterministic grading and a catalog without answer labels.
  `c80ada7`, `4e2d770` and `c720d0b` added matched local prompt schedules, diagnostic
  gating, bounded process execution, transport negotiation, strict result validation,
  cancellation and replay support. Wrong answers retain a completed execution.
- `d37681f`, `d05f26b` and `bc1c3f9` added **Intelligence Landscape** (⌘9).
  Choose a benchmark and archived experiment, or opt into **Explore fixture**.
  Inspect rubric, category scores, joint pairs, latency, calls, tokens, sampled
  resources and cost inputs. **Evolution** checks two experiment fingerprints
  before assigning task-level changes. Use **Compare** for Phase C qualifications.
  **References** stores reviewed citations and tariffs separately with dated
  revisions. Frontier results and prices start empty. No web or API credentials
  are required to inspect results.
- `2daa2f6` added [synthetic longitudinal checks](../lab/longitudinal.md) with
  isolated stores, corrections, preferences, attribution, planning, intervention,
  a reviewed procedure and a human evaluation form. No personal PRIME memories
  were used. Reset occurs automatically on a new invocation.

### Execution audit and dataset requirements

The [Windows worker](../../services/lab-agent/worker.py) dispatches only
`ifeval` and `mmlu_pro` for Landscape. It constructs its own loopback Ollama
provider. The [runner](../../benchmarks/landscape.py) checks the pinned assets,
requires Windows for real runs and rejects a partial set of test doubles.
After a matching diagnostic, each preset runs a warmup then four prompts
per arm per repeat. The order alternates. One to three repeats are allowed.
Bare Qwen runs once per prompt. Full uses the PRIME controller and can make
a second call within the remaining output budget. Tools, retrieval of
external evidence and thinking are disabled. The context is 8,192 tokens,
with a 2,048-token total output allowance and 180 seconds per turn. Seed 313
identifies the schedule. Provider sampling defaults can vary between runs.

**Both presets include their data and score offline.** All eight bundled records were checked against the pinned upstream
revisions. Retained fields matched. The MMLU-Pro sample omits explanations.
The [source notes](../../benchmarks/standardized/README.md) link the original
data, declared licenses, extraction code and Google definitions. The
[loader](../../benchmarks/standardized/__init__.py) verifies hashes of the
sample, scorer, manifest catalog and rendered prompts. The labels stay with
the scorer. Standardized trial traces exclude prompt and answer text.

- **IFEval** uses train keys 1001, 1005, 1012 and 1094. Five constraint
  types are supported. Each prompt must satisfy all checks. Loose grading
  permits approved text variants per instruction. Full execution needs all
  required instruction checkers and a reviewed full dataset and procedure.
- **MMLU-Pro** uses validation IDs 2, 4, 12 and 13. The test split is absent.
  Category slices are available for analysis. Windows runs both categories.
  Full evaluation needs the licensed evaluation split, full category coverage,
  a reviewed prompt and scoring protocol, and a separately approved budget.

Both would need verified versions, usage rights, contamination controls and
hardware limits before enabling full modes. Supplying a file cannot unlock
them. The [nine planning records](../../benchmarks/landscape_catalog.py) have
no executable adapter, data, fixture score or remote run option. The audit
verified that the loader rejects every planned name.

| Planned suite | Required inputs or environment |
| --- | --- |
| GPQA Diamond | Approved gated subset, attribution and isolated evaluation |
| OpenAI MRCR | Corrected December 2025 data, prefix and sequence scoring, approved 32K or 128K context |
| LiveCodeBench | Licensed release_v6, reviewed tests and a disposable offline code sandbox |
| τ²-bench | English retail environment, isolated tools, reset protocol and approved simulator |
| SWE-bench Verified | Verified issues, isolated repository images, dependencies and tests |
| OSWorld | Versioned tasks, disposable VM, isolated accounts and state checks |
| AIME | 2025 I and II separately, redistribution and exposure review |
| Humanity’s Last Exam | Reviewed public text partition and authorized grader |
| FrontierMath | Authorized partition and approved external scoring |

### Dataset and fixture evidence

The [pinned data and scorer definitions](../../benchmarks/standardized/manifests.json)
identify the exact revisions, retrieval day, split, normalized sample bytes,
rendered prompts and grader hash. Tests detect altered assets and invalid
labels. Each engineering sample contains only four public questions.

| Method | Verified source | One scripted repeat per arm |
| --- | --- | --- |
| IFEval smoke-v1 | [Google IFEval](https://huggingface.co/datasets/google/IFEval/tree/966cd89545d6b6acfd7638bc708b98261ca58e84), train, Apache-2.0 | Both arms returned 0/4 strict and 2/4 loose prompt passes. |
| MMLU-Pro smoke-v1 | [TIGER-Lab MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/tree/b189ec765aa7ed75c8acfea42df31fdae71f97be), validation, MIT | Both arms returned 1/4 exact answers across math and physics. |

The [bundled examples](../../apps/lab/fixtures/smoke-injected.json) were generated
from [the scripted provider](../../tests/test_lab_landscape.py). The local runner
and graders executed. Server timings, model, digest, commit and GPU are simulated.
Wall time measures the harness. IFEval supports the selected constraints only.
MMLU-Pro uses direct zero-shot prompts and the reference extraction order. It
counts unparseable replies as misses without a random guess. Neither sample is
an official leaderboard evaluation. No full corpus or protected answer key
was downloaded for execution or added to Git.

The separate synthetic cognition run captured 14 successful turns, 13 objective
passes, one pending subjective review, one host repair and no requested
approvals. Three fresh logins used simulated knowledge days 0, 1 and 7. No
calendar-day retention study occurred.

### Operational and measurement limits

- **Explore fixture** changes the displayed experiment. **Run IFEval** and
  **Run MMLU-Pro** still request real inference when the PC is ready. For
  fixture-only inspection, select the injected example and leave Run alone.
- Audit correction `e4e1d7e` closes a preflight gap where a different loaded
  model could look like a cold start. Phase D now rejects competing digests
  or a wrong loaded context before warmup and checks again around trials.
  Regression tests cover foreign-only and mixed inventories, a mismatch,
  a competitor appearing mid-run and a valid warm start. A refusal before
  warmup leaves a public error code in the trace. The worker summary may
  say `worker_failed`. Checks are snapshots and cannot lock other Ollama
  clients. Reserve the PC for Lab, including during the legacy diagnostic.
- Completed whitespace-only replies are ungraded turn failures. A stream
  with no content that never yields a valid finish aborts the run. A valid
  but wrong answer still counts as a completed trial. The scorer rejects
  inputs over 65,536 characters. The provider's tighter per-call UTF-8 byte
  limit can end a response before its token allowance is exhausted.
- With four items and up to three repeats there are at most 12 observations
  per arm. p95 and p99 require 20 and 100, respectively. They stay empty.
  Repeats add no new questions. Evolution withholds verdicts on mismatches
  or missing evidence, including absent template or parameter fingerprints
  from Ollama. No significance claim or cross-benchmark ranking is justified.
- GPU and RAM observations are machine-wide snapshots. Peaks can be missed.
  Process CPU/RAM, independent planning time, intrinsic usable context and
  prospective fixed-budget runs remain open. Local estimates require explicit
  inputs. Dated tariffs and citations require human review. The API calculator
  uses manual workload inputs without linking them to verified task successes.
  No paid provider transport or published model results ship here.

## Validation on macOS arm64

**213 passed, zero failures, two Windows-only skips** across the focused checks below.
The Python total includes all Phase D modules. The Rust count includes the
opt-in public metadata check once. Captures and builds are separate checks.

| Check | Result |
| --- | --- |
| Python 3.11.13 | 105 run, 103 passed. Windows Job Object cancellation and supervised compatibility worker skipped. |
| Cargo format, locked check and Clippy on all targets | Passed with Rust 1.100.1 |
| Offline Rust tests | 29 passed, including real loopback Python HTTP handler, paging, archive reopen, old reports and new journal tests |
| Public read-only GitHub smoke | One passed. Pre-push snapshot saw 17 branches and zero open PRs. No live PR comparison was possible on that snapshot. |
| TypeScript and Vitest | Typecheck passed. 80 passed across nine files with Node 26.7.0 and npm 11.19.0. |
| Vite and Tauri | Release build succeeded. Unsigned arm64 app, 15.94 MiB, Info.plist valid. No signing or notarization. |
| WebKit during development | Production assets opened with isolated, nonpersistent storage, mocked IPC and network access disabled. Checked 1300 × 840 and 1000 × 680. |
| Git | Whitespace checks passed. No changes under `src/violett/prime` or dependency locks. |

[Minimum-size empty state](phase-d/narrow-empty.png) · [Benchmark explorer](phase-d/benchmarks.png)
· [Scripted score overview](phase-d/overview.png) · [Efficiency plot](phase-d/efficiency.png)
· [Citation review](phase-d/references.png)

The final replay matched the renderer catalog byte for byte. Per suite, 91
events and eight scored rows were captured. Manifests, order, statuses,
scores and provider usage matched the bundled examples. Absolute timestamps
and local elapsed measurements vary. These checks are separate from the
test count. The public GitHub smoke read repository metadata only.

The React tests simulate IPC from catalog through launch, trace, saved result,
comparison and mismatched history. The separate Rust integration test exercises
the real HTTP handler with injected provider and hardware data. There was no
single live Mac-to-Windows session. The installed application, real Keychain,
owner archives and Windows service were left untouched. The full repository
Python suite and hosted CI were outside these focused runs.

During review the client needed stricter suite narrowing. A replay assertion
was corrected to wait for the final page. Isolated WebKit exposed a storage
dependency, so citation history moved into native SQLite. The worker now
rejects unexpected model tool proposals before tracing or dispatch, treats a
completed whitespace-only response consistently across arms and records the
additional UTF-8 byte bound. The included tests cover these cases.

### Reproduce the checks

Run from the repository root after reviewing code and dependencies. Development
used isolated copies of the existing dependency directories. No new package or
model was installed. On a fresh checkout use `uv sync --frozen --python 3.11`
and `(cd apps/lab && npm ci)` first. The offline Cargo commands require cached
locked crates. The tests create only disposable agent and archive state.

```sh
PYTHONPATH=src:tests .venv/bin/python -m unittest -v \
  test_lab_agent test_lab_agent_worker test_lab_trace test_qualification_review \
  test_qualification_v11 test_lab_phase_c test_standardized test_landscape_catalog \
  test_lab_landscape test_longitudinal test_local_models test_ollama \
  test_diagnostics test_tool_diagnostics
PYTHONPATH=src .venv/bin/python -B -m benchmarks.longitudinal
.venv/bin/python -m benchmarks.landscape_catalog | diff - apps/lab/fixtures/smoke-catalog.json
cargo fmt --manifest-path apps/lab/src-tauri/Cargo.toml --check
cargo check --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml
cargo clippy --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml --all-targets
cargo test --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml -- --include-ignored --skip public_repository_smoke
git diff --check 9584b64..HEAD
cd apps/lab
npm run typecheck
npm test
npm run build
CARGO_NET_OFFLINE=true npm run tauri -- build --bundles app --no-sign -- --locked
app='src-tauri/target/release/bundle/macos/VIOLETT Lab.app'
plutil -lint "$app/Contents/Info.plist"
test -x "$app/Contents/MacOS/violett-lab"
file "$app/Contents/MacOS/violett-lab"
```

The optional GitHub regression test reads public HTTPS metadata. Cargo's
offline switch applies to dependency resolution. From the repository root run

```sh
VIOLETT_LAB_PUBLIC_SMOKE=1 cargo test --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml github::tests::public_repository_smoke -- --ignored --nocapture
```

To regenerate scripted evidence for inspection, print it to stdout without
overwriting the delivered fixtures. Timestamps and local durations vary.

```sh
PYTHONPATH=src:tests .venv/bin/python -B - <<'PY'
import asyncio
import json
from test_lab_landscape import CONFIG, capture, injected, settings
examples = {}
for suite in ("ifeval", "mmlu_pro"):
    with capture(lambda kind, fields: None):
        report = asyncio.run(injected(CONFIG, settings(suite)))
    assert report["scope"] == "injected"
    examples[suite] = report
print(json.dumps(examples, indent=2, allow_nan=False))
PY
```

## Install or update after review

The development branch has moved since the original audit. Keep the test
evidence above tied to the audited commit. Use the same independently reviewed
checkout revision on both machines for a new paired installation.

1. [Build Lab locally on macOS](../lab/setup-macos.md#build-from-source).
   For an existing account, [preserve the archive and Keychain entry](../lab/setup-macos.md#existing-installations)
   before changing app copies.
2. [Prepare a dedicated Windows checkout](../lab/setup-windows.md#1-prepare-a-reviewed-local-copy).
   Use the [offline checks](../lab/testing.md#automated-checks) for both systems.
3. For a [paired PC](../lab/setup-windows.md#existing-pairings), preserve the
   account, journal and Serve mapping. On a new workstation, complete
   [local approval](../lab/setup-windows.md#2-approve-the-local-model),
   private HTTPS setup and one-time pairing.
4. Follow the [physical checks](#physical-acceptance-still-required) before
   treating a workstation as qualified.

### Returning to a pre-Phase D checkout

Allow pending runs to finish and sync first. Prefer keeping the Phase D Mac
reader if the PC is reverted. Older versions cannot interpret Phase D runs.
Before reverting **Windows**, even if keeping the Phase D Mac, complete
and sync **Windows compatibility** as the latest job. Confirm the newest
journal entry is legacy-compatible. If that cannot be verified, keep the
Phase D pair. A Phase C service can otherwise expose an unreadable newest
entry to the old Mac client. Keep the Phase D reader for its archives.

With the service idle, stop it, switch to the old reviewed checkout, and
repeat the approval and restart steps with **its** full SHA, approved model
digest and tag, using its own virtual environment. Leave pairing, history,
the journal and the newer checkout intact. Never run two agents or app
copies at once.

## Physical acceptance still required

1. On Mac confirm the same reviewed SHA, digest and tag. Hover over the
   abbreviated SHA in Tests or use Landscape → Reviewed preset. Check driver, GPU
   capacity, RAM and server version against the PC. Reopen a historical
   qualification. Run **Windows compatibility** and inspect the private summary.
2. Reserve the PC for Lab. Recheck `ollama ps` and keep other clients idle.
   With authorized local inference run **Hardware diagnostic**. Require a
   matching passing report, working tool checks and full GPU placement at
   8,192. Verify the preset was disabled before the diagnostic. Stop on
   offload, paging, inconsistent telemetry or an identity mismatch.
3. Under **Intelligence Landscape → Benchmarks**, choose IFEval and one
   repetition. Open the prompts, run, and follow the warmup and eight scored
   attempts in **Live inspector**. Check the two grades independently. Expect
   four tasks per arm, no tool execution and no released response text. An
   answer miss must leave execution completed. Do not target a particular rate.
4. Repeat for MMLU-Pro. Verify two math and two physics questions per arm,
   exact answer grades, no answer key in prompts and no grading of failed turns.
   Disconnect and reopen the Mac during one run. Require the same ID,
   contiguous sequence, one final event and one saved record. Reopen it offline.
5. In **Efficiency**, reconcile per-call input and output totals, maximum
   single-call context, first text versus release time and sampled GPU values
   with the saved trace. Compare nearby `nvidia-smi` and `ollama ps` readings.
   Verify unobserved readings remain blank. Enter explicit cost assumptions
   only. Record raw IDs, UTC, driver, runtime and method fingerprints privately.
6. Cancel a separate run and verify retained partial evidence without a grade
   claim. Repeat the [B.1 workstation checklist](../lab/testing.md#real-mac-and-rtx-5080-acceptance)
   including one seven-configuration baseline with 49 attempts. Reopen it
   in **Compare**. Confirm **Development** remains read-only and cannot launch
   a candidate. Two reviewed, compatible engine revisions are required before
   interpreting **Evolution** beyond fixture checks.

Full official evaluations, additional models, generated-code and interactive
agent sandboxes, paid providers, measured GPU-seconds, independent process
profiling, usable context sweeps, real multi-day observations and subjective
ratings remain open. Comparison budget thresholds are retrospective. The
catalog lists explicit blockers. No external model result or tariff was
asserted from memory.

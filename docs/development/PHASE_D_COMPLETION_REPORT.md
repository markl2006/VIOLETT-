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
| Installation revision | Use the full **branch tip SHA** from the handoff for both machines. The final documentation commit updates this report and the [checklist](../specifications/PHASE_D_INTELLIGENCE_LANDSCAPE.md). Verify with `git log -1 --format=%H -- docs/development/PHASE_D_COMPLETION_REPORT.md` at the handoff revision. |
| Scope | Branch publication only. No PR, merge, installation, deployment, candidate execution, production PRIME edits or paid provider calls. B.1 and C remain separate. |

## Release gates against the original specification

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

Use the same independently reviewed **40-character branch tip SHA** on
both machines. These instructions install from GitHub in fresh directories.
An earlier offline bundle predates the audit correction and is superseded.
No service, credentials, models or installed Mac applications were changed
during this audit. The steps below are for the owner to perform after review.

### 1. Verify the handoff on the development Mac

Compare the remote ref with the full SHA from the delivery message. Inspect
the changes including build scripts and dependency locks. The last diff must
be empty. Stop on any unexpected revision or change. Never approve a hash
solely because it appears in a checkout.

```sh
(
  set -eu
  cd "$HOME/.codex/worktrees/lab-phase-d/VIOLETT"
  git status --short --branch
  git rev-parse HEAD
  git ls-remote --heads origin refs/heads/codex/lab-phase-d
  git log --oneline 9584b64..HEAD
  git diff --stat 9584b64..HEAD
  git diff 9584b64..HEAD -- apps/lab/src apps/lab/src-tauri benchmarks services tests
  git diff --exit-code e4e1d7ec635391faa2f961529b2c3f1e489fb012 HEAD -- . ':(exclude)docs/**'
)
```

### 2. Build and install on Mac

Use a Mac with Git, Xcode Command Line Tools, stable Rust/Cargo, Node 24 or 26,
npm, uv and Python 3.11. Keep the same macOS login when upgrading. Quit the
older app first. Dependency setup can download locked packages. This procedure
creates a separate checkout so that `npm ci` leaves development dependencies
alone. Run in Terminal using zsh.

```sh
(
  set -eu
  xcode-select -p
  rustc -V
  cargo -V
  node -v
  npm -v
  uv --version
  repo='https://github.com/markl2006/VIOLETT-.git'
  printf 'Independently reviewed full Phase D SHA > '
  read -r revision
  printf '%s\n' "$revision" | grep -Eq '^[0-9a-f]{40}$'
  lab="$HOME/VIOLETT-Lab-D-$revision"
  test ! -e "$lab"
  git clone --no-checkout --single-branch --branch codex/lab-phase-d "$repo" "$lab"
  cd "$lab"
  test "$(git rev-parse HEAD)" = "$revision"
  git switch --detach "$revision"
  test -z "$(git status --porcelain)"
  uv sync --frozen --python 3.11
  cd apps/lab
  npm ci
  npm run typecheck
  npm test
  npm run tauri -- build --bundles app --no-sign -- --locked
  app="src-tauri/target/release/bundle/macos/VIOLETT Lab.app"
  plutil -lint "$app/Contents/Info.plist"
  mkdir -p "$HOME/Applications"
  dest="$HOME/Applications/VIOLETT Lab Phase D.app"
  if test -e "$dest"; then
    mv "$dest" "$HOME/Applications/VIOLETT Lab Phase D $(date +%Y%m%d-%H%M%S).app"
  fi
  ditto "$app" "$dest"
  open "$dest"
)
```

This local bundle retains identifier `com.violett.lab` and version 0.2.1.
The alternate filename keeps the original app intact. The same account
shares history and Keychain with earlier builds. Run only one copy. Verify
any Keychain prompt against the trusted build. Use **Intelligence Landscape**
for standalone inspection. Mac-side inference and Ollama are unnecessary.
For pairing, sign into the same private tailnet on the Mac with
`/Applications/Tailscale.app` or a supported Tailscale CLI installation.
See [Mac setup](../lab/setup-macos.md) for pairing and history behavior.

### 3. Prepare the Windows checkout

Use ordinary 64-bit PowerShell under the dedicated non-administrator account
with Git, uv, Python 3.11 x64, a working NVIDIA driver, the private Tailscale
client and trusted Ollama already installed. Use a local NTFS home directory.
Keep personal PRIME data, cloud credentials and repository write keys out of
this account. On upgrades, first let the prior Mac finish syncing. Stop the
idle Windows agent with Ctrl+C. Keep `%LOCALAPPDATA%\VIOLETT\LabAgent` intact.
The new checkout leaves the old one untouched. Run each complete block in
the same PowerShell session. Stop on any error. The dot before a script
block preserves its variables for later steps.

```powershell
. {
  $ErrorActionPreference = 'Stop'
  $repo = 'https://github.com/markl2006/VIOLETT-.git'
  $revision = Read-Host 'Independently reviewed full Phase D commit SHA'
  if ($revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Invalid SHA' }
  $lab = Join-Path $HOME ("VIOLETT-Lab-D-" + $revision)
  if (Test-Path -LiteralPath $lab) { throw 'Choose a fresh folder or verify the previously prepared checkout' }
  git clone --no-checkout --single-branch --branch codex/lab-phase-d $repo $lab
  if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
  Set-Location -LiteralPath $lab
  $head = git rev-parse --verify HEAD
  if ($LASTEXITCODE -ne 0 -or $head -cne $revision) { throw 'Revision mismatch' }
  git switch --detach $revision
  if ($LASTEXITCODE -ne 0) { throw 'Checkout failed' }
  $changes = git status --porcelain
  if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Dirty checkout' }
  uv sync --frozen --python 3.11
  if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
  $python = Join-Path $lab '.venv\Scripts\python.exe'
  & $python -I -c "import sys,struct; assert sys.version_info[:2]==(3,11) and struct.calcsize('P')==8"
  if ($LASTEXITCODE -ne 0) { throw 'Need Python 3.11 x64' }
  $env:PYTHONUTF8 = '1'
  $priorPath = $env:PYTHONPATH
  try {
    $env:PYTHONPATH = 'src;tests'
    & $python -B -m unittest -v test_standardized test_landscape_catalog test_lab_landscape test_longitudinal test_lab_agent test_lab_agent_worker
    if ($LASTEXITCODE -ne 0) { throw 'Offline tests failed' }
  } finally {
    $env:PYTHONPATH = $priorPath
  }
}
```

### 4. Verify local hardware and configure the agent

Verify the [approved host](../windows-ollama.md#2-verify-the-test-host), cloud-disabled
Ollama startup, loopback listener, RTX 5080 16 GiB and **previously approved**
Qwen3.5 9B Q4_K_M tag and digest. No automatic pull is authorized. The default
tag below may be changed to `qwen3.5:9b-q4_K_M` only if that is the approved
installed tag. The configure step updates the local approval and preserves
the pairing. Keep the old approved revision, digest and tag available for rollback.

```powershell
. {
  if ($env:VIOLETT_OLLAMA_TOKEN) { throw 'Use a token-free session' }
  $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 11434)
  if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') { throw 'Ollama must use loopback only' }
  nvidia-smi
  if ($LASTEXITCODE -ne 0) { throw 'Check GPU driver' }
  ollama --version
  if ($LASTEXITCODE -ne 0) { throw 'Check Ollama installation' }
  ollama list
  if ($LASTEXITCODE -ne 0) { throw 'Cannot read installed models' }
  $tag = 'qwen3.5:9b'
  $digest = Read-Host 'Independently approved model SHA-256'
  if ($digest -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid digest' }
  $installed = (Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -Method Get).models
  $match = @($installed | Where-Object { $_.name -ceq $tag })
  if ($match.Count -ne 1 -or $match[0].digest -cne $digest -or $match[0].details.quantization_level -cne 'Q4_K_M') { throw 'Model mismatch' }
  $inventory = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/ps' -Method Get
  if ($null -eq $inventory.models) { throw 'Missing model inventory' }
  $loaded = @($inventory.models)
  if ($loaded.Count -gt 1 -or ($loaded.Count -eq 1 -and ($loaded[0].digest -cne $digest -or $loaded[0].context_length -ne 8192))) { throw 'Reserve Ollama for the approved profile first' }
  & $python -I services/lab-agent/agent.py configure --commit $revision --digest $digest --model $tag
  if ($LASTEXITCODE -ne 0) { throw 'Approval failed' }
  tailscale status
  if ($LASTEXITCODE -ne 0) { throw 'Check the private tailnet' }
  tailscale serve status
  if ($LASTEXITCODE -ne 0) { throw 'Check Serve status' }
}
```

For a paired upgrade, keep the existing private Serve mapping. For a first
installation, follow [private HTTPS setup](../lab/setup-windows.md#3-enable-private-https).
Require MagicDNS, HTTPS, a user-owned untagged Mac on the same tailnet and a
policy restricting TCP 8844 to the owner's Mac. Review certificate transparency
before enabling HTTPS. Verify both ports are free and no conflicting mapping
exists. For first setup, inspect the output above and run this read-only check.

```powershell
. {
  $busy = @(Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in 8844,48731 })
  if ($busy.Count -gt 0) { throw 'Port conflict. Preserve the existing listeners.' }
}
```

Only after checking for conflicts, run this for a new authorized mapping.
Skip it on upgrades with an existing correct mapping.

```powershell
. {
  tailscale serve --bg --https=8844 http://127.0.0.1:48731
  if ($LASTEXITCODE -ne 0) { throw 'Serve setup failed' }
  tailscale serve status
  if ($LASTEXITCODE -ne 0) { throw 'Verify the mapping before starting the agent' }
}
```

Check the [Serve destination](https://tailscale.com/kb/1242/tailscale-serve)
and [user identity forwarding](https://tailscale.com/docs/features/tailscale-serve).
Require a tailnet-only `.ts.net:8844` endpoint to `127.0.0.1:48731`. Keep
Funnel disabled. Do not expose Ollama, relax the firewall or open router ports.

For the first pairing only, run

```powershell
& $python -I services/lab-agent/agent.py serve --pair
```

On Mac, open **Tests** (⌘5), choose **Refresh devices**, match the full
Serve name, enter the 12-character code privately and select **Pair device**.
It expires in five minutes or five attempts.
An already paired upgrade or subsequent restart uses the following instead.

```powershell
Set-Location -LiteralPath $lab
& $python -I services/lab-agent/agent.py serve
```

In a new PowerShell window, first set `$lab` to that exact checkout and
`$python = Join-Path $lab '.venv\Scripts\python.exe'`. Leave the standard user
signed in and keep the PC awake. Ctrl+C stops the service.

### 5. Roll back without losing the journal

Allow pending runs to finish and sync first. Prefer keeping the Phase D Mac
reader if the PC is reverted. Older versions cannot interpret Phase D runs.
Before reverting **both** machines, while both still run Phase D, complete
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

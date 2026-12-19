# VIOLETT Lab Phase C completion report

**Local prototype ready for review · 18 December 2026**

Branch `codex/lab-phase-c` starts at the clean B.1 commit
`9ea10fa87f1d4bb2e4b4745be41336e76425f357`. It uses a separate worktree at
`~/.codex/worktrees/lab-phase-c/VIOLETT`. The original checkout remains on
`codex/lab-b1-stabilization` at the same commit. No branch was pushed, no
PR was opened or merged, and no application was installed or deployed. No
candidate code was checked out or executed.

## What works

- **Development** opens disconnected. The Mac can read public PRs and branches
  on demand, select an exact revision, and display file changes, check runs
  and commit statuses. A native smoke test read **one open PR and 16 branches**.
  The main head returned 41 changed files and four checks. The open PR returned
  28 changed files and seven checks. Both returned zero commit statuses. These
  counts describe one public snapshot and make no claim about CI success.
- **Compare** opens the two newest qualifying history entries, older on the
  left, or two clearly labeled examples if fewer than two are available.
  Either selector can open any archived experiment. Runs without qualification
  reports show provenance and an explanation. Compare keeps the archive and
  active dashboard selection intact. Use **Swap experiments** to reverse
  direction and **Sources and provenance** for full IDs, model evidence,
  agent-recorded engine revisions and separate manual annotations.
- **Metrics** shows signed changes over independently matched samples. **Task
  changes** supports filtering by configuration, verdict and task, with
  expandable original evidence. The [specification and acceptance checklist](../specifications/PHASE_C_GITHUB_INTEGRATION.md)
  defines the comparisons, including conditions that withhold deltas.
- **Plan a qualification** binds an inspected GitHub head to a selected
  V1.1 baseline after local review. The versioned proposal remains in memory
  with execution blocked. No IPC can submit the proposal. Source changes
  invalidate the review.

### Illustrative regression check

Both bundled reports use injected providers and simulated device readings.
The second was generated with the existing Python `MixedPerformance` driver,
seed 313 and one baseline repetition. It was checked for private fields and
round-tripped through the native archive.

| Observation | Successful example | Mixed example |
| --- | ---: | ---: |
| Captured turns | 49 | 49 |
| Runtime successes | 49 | 45 |
| Successful turns with evaluation misses | 0 | 4 |
| Conversation turns needing review | 14 | 14 |
| Correct answers among explicit answer checks | 13 / 13 | 13 / 13 |

The equal answer-check rates conceal eight regressions. Four instructions hit
output limits and four successful turns made unsupported claims. The other
turns split into 27 unchanged and 14 inconclusive. No significance or hardware
performance conclusion follows from these scripted trials.

## Validation

The final focused runs had **124 passes and two Windows-only skips**, counting
the public smoke test once. Commands below ran from the Phase C worktree
unless a subdirectory is indicated. Existing Python 3.11 and Node dependency
directories were copied locally from the clean B.1 environment. No dependency
versions or lockfiles changed.

| Check | Result |
| --- | --- |
| Focused Python producer, agent and trace tests | 39 passed, two skipped for Windows Job Object and supervised worker gates |
| Rust format, check and Clippy on all targets | Passed |
| Rust offline tests including the loopback Python contract | 22 passed, public smoke filtered out |
| Explicit public GitHub smoke | One passed, including the open PR comparison |
| TypeScript and Vitest | Typecheck passed, 62 tests passed across six files |
| Vite and release-mode Tauri bundle | Built an unsigned 15.76 MiB macOS arm64 app. Info.plist passed validation |
| Git diff whitespace checks | Passed |

```sh
PYTHONPATH=src:tests .venv/bin/python -m unittest -v test_lab_agent test_lab_agent_worker test_lab_trace test_qualification_review test_qualification_v11 test_lab_phase_c
cargo fmt --manifest-path apps/lab/src-tauri/Cargo.toml --check
cargo check --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml
cargo clippy --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml --all-targets
cargo test --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml -- --include-ignored --skip public_repository_smoke
VIOLETT_LAB_PUBLIC_SMOKE=1 cargo test --offline --locked --manifest-path apps/lab/src-tauri/Cargo.toml github::tests::public_repository_smoke -- --ignored --nocapture
git diff 9ea10fa..HEAD --check
cd apps/lab
npm run typecheck
npm test
npm run build
CARGO_NET_OFFLINE=true npm run tauri -- build --bundles app --no-sign -- --locked
```

Cargo's offline option restricts dependency resolution. The opt-in smoke test
itself makes public HTTPS reads. The separate loopback contract uses a temporary
database, synthetic model data and a test-only local server. Two early React
tests exposed concatenated task button names. Explicit accessible names fixed
both. The mixed fixture now loads on demand after the first build flagged
the initial bundle size.

**Visual checks** used a temporary, nonpersistent WKWebView with the production
Vite assets at 1300 × 840, network disabled, simulated IPC and synthetic data.
The hidden window needed reduced motion for stable captures. The screenshots
show [disconnected Development](phase-c/development.png), [illustrative discovery](phase-c/discovery.png),
[review-only planning](phase-c/planning.png), [matched metrics](phase-c/compare.png)
and [task changes](phase-c/task-changes.png). The public smoke above used the real
native reader separately. The installed app, user archive and paired workstation
were left alone.

## Changes by commit

Paths below are relative to `apps/lab` unless a repository path is shown.

| Commit | Scope and files |
| --- | --- |
| `780a589` | Initial `docs/specifications/PHASE_C_GITHUB_INTEGRATION.md` and checklist |
| `183bb5b` | `src-tauri/src/{github.rs,github/tests.rs,main.rs}`, `src-tauri/permissions/github.toml`, `src-tauri/tauri.conf.json`, `src/{App.tsx,Development.tsx,Development.test.tsx,development.css}` |
| `8ee1d43` | Repository `tests/test_lab_phase_c.py` covers mixed scores, controls and rejection of candidate inputs |
| `4a79497` | Opt-in real PR smoke in `src-tauri/src/github/tests.rs` |
| `167981a` | `fixtures/mixed-v11.json` and persistence test in `src-tauri/src/archive.rs` |
| `c34f7ec` | `src/{App.tsx,Compare.tsx,Compare.test.tsx,compare.css,comparison.ts,comparison.test.ts,sources.ts,report.ts,Efficiency.tsx,Remote.test.tsx}` |
| `296e857` | `src/TaskChanges.tsx`, shared `src/Inspector.tsx`, charts, source loading and UI tests |
| `6438947`, `ec949bc` | `src/CandidatePlan.tsx`, Development and comparison helpers, constraints and tests |
| `d5a0de0` | Dispatch reconciliation in Compare and clearer file counters in Development |
| `8594b11` | Repository `README.md`, `docs/lab/{architecture,security,testing}.md`, specification and five PNGs under `docs/development/phase-c/` |

The final documentation commit adds this report. Use `git log --oneline 9ea10fa..HEAD`
and `git diff --stat 9ea10fa..HEAD` for the complete local record.

## Limits and handoff

1. Review the local changes against B.1. The agent, protocol, benchmark
   producers, production PRIME and SQLite formats are unchanged. Reconcile
   newer B.1 work before integration. Its [live RTX 5080 acceptance](../lab/testing.md#real-mac-and-rtx-5080-acceptance)
   remains open. The full repository-wide Python suite, real Windows jobs,
   live pairing and packaged-app interaction were outside these focused runs.
2. After review, use the local build at
   `apps/lab/src-tauri/target/release/bundle/macos/VIOLETT Lab.app` for desktop
   acceptance in a test account. The app retains the existing identifier and
   version 0.2.1, so the same macOS login shares the installed app's history and
   pairing. No signing or notarization was attempted.
3. Check **Compare** with the two examples, then import
   `fixtures/qualification.json` and `fixtures/baseline-v11.json` from the Lab
   directory. Select both archived IDs. Expect a scoring-generation warning
   with withheld changes. Reopen Lab to check both IDs. On authorized paired
   records, verify released prompts, held-out suppression and original status
   separately from B.1 completion.
4. Open **Development → Load from GitHub**. Select a PR or branch. Inspect
   the full SHA, files and CI, then expand planning. A changed PR requires a
   refresh. Public reads are unauthenticated and rate-limited. Lists stop at
   25 PRs, 50 branches, 50 files and 50 entries per CI source. No private
   repository credentials or local Git object verification were added.
5. Historical reports do not carry an independent scorer hash or GPU compute
   time. Imports cannot authenticate engine commits. The UI shows sampled GPU
   utilization, eligible denominators and available text only. No cross-release
   equivalence is guaranteed beyond recorded conditions.
6. A push or draft PR awaits explicit authorization. Any candidate execution
   requires separate human approval, reviewed source, a threat model, an
   isolated OS environment, pinned dependencies and storage and secret
   separation. A worktree provides editing isolation only. No execution,
   merge, deployment or provider integration is part of this handoff.

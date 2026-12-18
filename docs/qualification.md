# Compare seven local Qwen configurations

See the [first reported Windows block and V1.1 investigation](cognitive-v11.md). Follow the [Windows runbook](windows-ollama.md) through section 4. Continue only after the diagnostic passes for the approved tag, digest and context, with permission for additional local inference. Keep the independent GPU sampler running. The benchmark uses disposable accounts and synthetic inputs. It never installs models or procedures into a deployed host.

## Run one paired block

In the same PowerShell window and checkout, keep the values of `$approved`, `PYTHONPATH` and the Ollama environment variables from the runbook. Start with one block at 8,192. This sends 49 scored requests plus warm-up and interruption probes. Tool use can require multiple generations. Keep the output private because it contains generated conversational text.

```powershell
$file = Join-Path $env:TEMP ('qwen-qualification-' + [guid]::NewGuid() + '.json')
$raw = uv run --offline --frozen --python 3.11 python -m benchmarks.qualification --live --digest $approved --quantization Q4_K_M --seed 313 --repeats 1
$exitCode = $LASTEXITCODE
$raw | Set-Content -Path $file -Encoding utf8
Write-Output $file
if ($exitCode -ne 0) { throw 'Inspect the saved error and any failed rows before continuing' }
$report = $raw | ConvertFrom-Json
if ($report.scope -ne 'live' -or $report.platform -ne 'win32' -or $report.complete -ne $true) { throw 'No complete Windows run' }
$report.rows | Format-Table arm, task, status, error, profile, first_visible_ns, elapsed_ns, max_context_fraction
$report.summary | ConvertTo-Json -Depth 6
```

The [runner](../benchmarks/qualification.py) shuffles arm order with the seed and rotates it for subsequent blocks. One to five blocks are allowed. Keep the code revision, runtime settings, driver and sampling conditions with the file. Check server version, digest, context, template and parameter fingerprints before comparing runs. An absent fingerprint means the server supplied no value. The seed controls order only. Sampling and caches can vary across generations. Test larger windows separately after rerunning the diagnostic with adequate headroom.

## What changes

The [task definitions](../benchmarks/qualification_tasks.py) use identical prompts. Every PRIME arm uses the real host with the same read-only tools, scoped project notes for the throughput task and mandatory action checks. The budget allows 180 seconds and 2,048 output units per task. Thinking stays off. Each block starts fresh conversations and stores. In the historical suite only the conversational follow-up shares history with an earlier scored question.

| Arm | Treatment |
| --- | --- |
| `bare` | Native Ollama messages with the conversation history. No host context or tools. |
| `prime` | PRIME with the cognitive controller disabled. |
| `memory` | PRIME with reviewed SQLite knowledge, including a corrected pier selection. |
| `adaptive` | PRIME with the opt-in metacognitive policy. |
| `planning` | PRIME with the fixed Deep profile, planning stages and answer verification. |
| `procedures` | PRIME with a fixed Thoughtful controller and a reviewed multiplication method. |
| `full` | Metacognitive selection, planning, verification, reviewed knowledge and the reviewed procedure together. |

The procedure arms reuse [isolated simulated training and validation](../benchmarks/cognitive.py) before timed inference. A successful product trial requires evidence that the hint entered context. This measures the model's response to a reviewed hint. Its presence alone cannot establish that the model followed it. No background service or autonomous investigation is started.

## Interpret the evidence

- `complete` means the schedule finished. The CLI exits nonzero on infrastructure failure or unsuccessful turns. Wrong answers can have a successful status. Report attempts, failures and errors alongside each metric. Each `true` count has a `scored` denominator limited to applicable completed answers. Treat failed eligible attempts as misses in an end-to-end rate.
- The fixed probes grade exact instruction following, product and direction, current pier recall with a source, appropriate abstention, verified tool choice and an ordered note-to-calculation workflow. Arms without evidence should abstain. `unsupported_answer` flags concrete guesses on restricted prompts and percentage claims without verified work. `incorrect_claim` checks for the superseded pier. These narrow controls cannot detect arbitrary hallucinations.
- Use `review_text` from the two conversation rows as a pair. Hide arm names, shuffle pairs and collect independent ratings from two reviewers using the [human rubric](../benchmarks/review.md). Report missing reviews as unmeasured. Compare successful matched tasks and report exclusions. Different available evidence makes a single overall leaderboard misleading.
- `first_visible_ns` measures release to the caller. `elapsed_ns` measures the full turn. Both exclude setup and hardware polling. Decode speed uses server evaluation time. `max_prompt_fraction` and `max_context_fraction` divide the largest per-round server input and combined input/output counts respectively by loaded context. Missing counts leave the affected metric null. Host byte bounds remain separate.
- `before` and `after` separate Ollama estimates in bytes, NVIDIA total and free VRAM in MiB and sampled GPU utilization, and Windows physical memory in bytes. These system-wide snapshots can miss peaks. They do not identify per-process usage. The full arm also compares idle foreground latency with a request that cancels an active background stream. Check for client cancellation, a clean job state and lingering device activity before drawing conclusions about server capacity.

## Offline harness check

```powershell
$env:PYTHONPATH = 'src'
uv run --offline --frozen --python 3.11 python -m unittest discover -s tests -p 'test_diagnostics.py' -v
if ($LASTEXITCODE -ne 0) { throw 'Injected comparison failed' }
```

The [injected comparison](../tests/test_diagnostics.py) completed 49/49 turns across seven configurations. Both knowledge arms recovered the correction, both procedure arms included the reviewed hint and all six PRIME arms produced ordered lookup and calculation receipts. A negative run recorded seven output-limit failures and seven invented codes. Missing evaluation times and prompt counts produced null rates and context fractions. The fixture also rejected changed digests and impossible memory readings. These are checks of instrumentation and control flow. No live speed, intelligence or Windows capacity estimate follows from them.

## Reproduce and compare V1.1

The default `--suite baseline` retains the seven historical questions, arm names, grading thresholds, 49 turns per block and prompt hash `15834e96b196506950ecd0b36ba8a7787d80a195e983485e58f574f51c1c618d`. The schedule seed controls arm order. Ollama sampling and cache state may vary. The reports do not imply repeatable model draws. For a code comparison, keep the same approved server, digest, hardware, settings, sampler and a quiet host. Save the Git commit alongside each private file. Never mix a one-block run with a three-block run.

In PowerShell, use the validated PC and approved digest from the [Windows runbook](windows-ollama.md). The commands below select the review branch before merge. Enter the approved digest separately before pasting the run block. An empty prompt gives the CLI no digest argument. If copying from rich text, use the code block copy control to preserve underscores and avoid URL markup. After merge, use `git switch main` followed by `git pull --ff-only origin main` instead of the detached checkout. Preserve local work before switching. Do not use a digest inferred from a model tag.

```powershell
Set-Location -LiteralPath (Join-Path $HOME 'VIOLETT')
git fetch origin
if ($LASTEXITCODE -ne 0) { throw 'Fetch failed' }
git switch --detach origin/codex/cognitive-v11
if ($LASTEXITCODE -ne 0) { throw 'Checkout failed' }
git log -1 --oneline
$env:PYTHONPATH = 'src'
$env:VIOLETT_OLLAMA_URL = ('http' + '://' + '127.0.0.1' + ':11434')
$env:VIOLETT_OLLAMA_MODEL = 'qwen3.5:9b'
$env:VIOLETT_OLLAMA_CONTEXT = '8192'
if (-not $approved) { $approved = Read-Host 'Previously approved full SHA-256 digest' }
if ($approved -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid digest' }
uv run --offline --frozen --python 3.11 python scripts/windows_tests.py
if ($LASTEXITCODE -ne 0) { throw 'Inspect runtime/windows-tests' }
uv run --offline --frozen --python 3.11 python -m benchmarks.diagnostics --live --digest $approved --quantization Q4_K_M --tool-diagnostics
if ($LASTEXITCODE -ne 0) { throw 'Hardware or tool check failed' }

function Invoke-ViolettTrial([string]$Suite, [int]$Blocks, [int]$Seed = 313) {
    $revision = git rev-parse --short HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Missing revision' }
    $out = Join-Path $env:TEMP ("violett-$revision-$Suite-" + [guid]::NewGuid() + '.json')
    $raw = uv run --offline --frozen --python 3.11 python -m benchmarks.qualification --live --digest $approved --quantization Q4_K_M --suite $Suite --seed $Seed --repeats $Blocks
    $exitCode = $LASTEXITCODE
    if (-not $raw) { throw "No benchmark output. Exit $exitCode" }
    $r = $raw | ConvertFrom-Json -ErrorAction Stop
    $raw | Set-Content -LiteralPath $out -Encoding utf8 -ErrorAction Stop
    Write-Host $out
    if ($r.scope -ne 'live' -or $r.platform -ne 'win32' -or $r.complete -ne $true) {
        throw "Incomplete trial $($r.error)"
    }
    if ($exitCode -ne 0) {
        Write-Warning 'Failed turns are in the report. Include them in the comparison.'
        $r.rows | Where-Object status -ne 'succeeded' | Format-Table arm,task,status,error | Out-Host
    }
    return $out
}
$current = Invoke-ViolettTrial baseline 1
uv run --offline --frozen --python 3.11 python -m benchmarks.qualification_compare $current
```

If the first run used a seed other than 313, pass its actual seed as the third argument to `Invoke-ViolettTrial`. Compare only when the original complete file is available. The comparison rejects different schedules, model metadata, GPU or driver, platforms, server versions and injected/live mixtures. It prints counts without conversation text. It cannot attest to machine load or rule out differences in unreported settings.

```powershell
$original = Read-Host 'Full path to the original qwen-qualification.json'
uv run --offline --frozen --python 3.11 python -m benchmarks.qualification_compare $original $current
if ($LASTEXITCODE -ne 0) { throw 'Investigate mismatched conditions before comparing' }
```

## Repeated and held-out runs

Preselect the block count and seed. For stronger evidence, run three blocks of the historical suite at both revisions under matched conditions. On `2907233` use the original command above with `--repeats 3` and no `--suite` flag. Use the V1.1 checkout for comparison. The separate `heldout` schedule is evaluation-only and has no historical live comparator. Freeze it before evaluating, keep it out of training and controller tuning, and replace it with fresh prompts if it informs later development. Each three-block schedule includes its own warmup and three interruption probes. Keep all attempts, including failures.

```powershell
$repeated = Invoke-ViolettTrial baseline 3
$heldout = Invoke-ViolettTrial heldout 3
$folder = Join-Path $env:TEMP ('violett-blind-' + [guid]::NewGuid())
uv run --offline --frozen --python 3.11 python -m benchmarks.qualification_review export $heldout $folder
if ($LASTEXITCODE -ne 0) { throw 'Review export failed' }
Write-Output $folder
```

The [nine held-out turns](../benchmarks/qualification_holdout.py) cover two independent conversations, current approved knowledge, a reviewed inference alongside an invisible draft, explicit project status and an independently verified decrease. Each block is 63 turns. The two conversations test asking one useful question, carrying a deadline across turns, correcting a reversed choice, offering immediate help, acknowledging uncertainty and rewriting for a different recipient. Score the board request only for tool choice. Its summary has no automatic truth label. The decrease task requires a verified lookup and a calculation with 150 then 120. Credit requires the correct direction and constrained answer. Missing-evidence arms must abstain.

Give two independent reviewers separate copies of **only** `review.json`. Keep the key and full reports private. The export uses randomized opaque identifiers, preserves complete conversations, omits configuration and timing metadata, and records excluded incomplete conversations privately. Treat generated replies as untrusted text. Check for identifying self-descriptions before distributing. Use the [rubric](../benchmarks/review.md), keep transcripts unchanged, and leave unmeasured ratings null. Have reviewers return `review-a.json` and `review-b.json` in the folder. Decode after both reviews are frozen.

```powershell
uv run --offline --frozen --python 3.11 python -m benchmarks.qualification_review score "$folder\private-key.json" "$folder\review-a.json" "$folder\review-b.json"
```

## Inspect failures without a combined score

- Report scheduled, captured and successful turns separately. `complete` concerns the schedule, including hardware checks. A nonzero exit may also indicate failed turns within a complete schedule. Use `pending` for a stopped run.
- Inspect `by_task[arm][task]` and each repeat. Report tool proposals, executed operations, execution failures, verified receipts, invalid calls and selection separately. A correct guess cannot satisfy a required tool chain.
- For recall, inspect confirmed correction in the prompt, source attribution, expected phrase, superseded content and strict recall. A draft or superseded fixture appearing in its probe stops that inference. For multistep, compare `verified_evidence_chain`, direction and percentage checks with strict `answer_correct`. `source_grounded` checks the current sourced recall or a supported numeric claim with direction. It does not assess every statement in free prose. A supported percentage with extra formatting can still fail `multistep`.
- Diagnostics contain fixture-specific checks and allowlisted tool metadata. Raw model text is retained only for conversational review. Compare matched successful turns for latency with failure counts alongside. Keep sampled device memory, available RAM, model placement and utilization separate. Snapshot extrema are not continuous peaks.
- Report each human dimension, reviewer count, individual ratings, eligible and rated counts, and excluded conversations. Avoid conclusions from an arm with disproportionately missing turns. Keep the historical and held-out suites separate.

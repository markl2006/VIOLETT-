# Compare seven local Qwen configurations

**Live scores are pending.** Follow the [Windows runbook](windows-ollama.md) through section 4. Continue only after the diagnostic passes for the approved tag, digest and context, with permission for additional local inference. Keep the independent GPU sampler running. The benchmark uses disposable accounts and synthetic inputs. It never installs models or procedures into a deployed host.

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

The [task definitions](../benchmarks/qualification_tasks.py) use identical prompts. Every PRIME arm uses the real host with the same read-only tools, scoped project notes for the throughput task and mandatory action checks. The budget allows 180 seconds and 2,048 output units per task. Thinking stays off. Each block starts fresh conversations and stores. Only the conversational follow-up shares history with an earlier scored question.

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

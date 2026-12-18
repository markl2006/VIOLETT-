# Validate local Qwen on the Windows RTX 5080

**Hardware qualification is pending.** Run from an isolated checkout in PowerShell with Python 3.11, `uv` and a checkout at `$HOME\VIOLETT`. Dependency sync may use the network. The test and diagnostic commands use the frozen environment. Use a trusted, quiet host with one [RTX 5080](https://docs.ollama.com/gpu), its NVIDIA driver and an authorized, already running loopback Ollama server with cloud features disabled. Use only installed, approved weights. These commands leave services and persistent settings alone. Live inference can load weights into memory.

## 1. Update the PC after merge and run every offline test

Use ordinary PowerShell. If your checkout is elsewhere, change the first path. Stop on a dirty tree, a diverged branch or a failing suite. Review the [Windows report](windows-compatibility.md) and confirm the checked-out commit includes the merge before continuing.

```powershell
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Join-Path $HOME 'VIOLETT')
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Check the working tree before updating' }
git switch main
if ($LASTEXITCODE -ne 0) { throw 'Cannot switch to main' }
git pull --ff-only origin main
if ($LASTEXITCODE -ne 0) { throw 'Cannot fast-forward main' }
git log -1 --oneline
if (-not (Test-Path -LiteralPath scripts/windows_tests.py)) { throw 'Windows changes missing' }
uv sync --frozen --python 3.11
if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
$env:PYTHONPATH = 'src'
uv run --offline --frozen --python 3.11 python scripts/windows_tests.py
if ($LASTEXITCODE -ne 0) { throw 'Inspect runtime/windows-tests before proceeding' }
```

The offline diagnostics inject HTTP frames and GPU readings. The [matched reasoning evaluation](metacognition.md) also uses a simulated provider. Neither measures model quality or hardware speed.

## 2. Verify the test host

Continue only with authorization for local inference. Verify the server operator, cloud-disabled startup log and approved model digest independently. Stop if any are unavailable. The example uses [Qwen3.5 9B Q4_K_M](https://ollama.com/library/qwen3.5:9b-q4_K_M). Set the actual approved tag if different. Never accept the current tag as proof of its own digest.

```powershell
if ($env:VIOLETT_OLLAMA_TOKEN) { throw 'Use a clean token-free client session' }
$listeners = @(Get-NetTCPConnection -State Listen -LocalPort 11434)
if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') { throw 'Expected a single IPv4 loopback listener' }
Get-Process -Id $listeners[0].OwningProcess | Select-Object Id, Path
$env:VIOLETT_OLLAMA_URL = 'http://127.0.0.1:11434'
$env:VIOLETT_OLLAMA_MODEL = 'qwen3.5:9b-q4_K_M'
$env:VIOLETT_OLLAMA_CONTEXT = '8192'
$approved = Read-Host 'Approved full SHA-256 digest (64 lowercase hex digits)'
if ($approved -cnotmatch '^[0-9a-f]{64}$') { throw 'Expected a full lowercase digest' }
```

The [adapter](../src/violett/prime/ollama.py) uses a tagged name followed by `:local`. The reference build [Ollama v0.40.22](https://github.com/ollama/ollama/blob/v0.40.22/internal/modelref/modelref_test.go#L36-L42) enforces this on [show](https://github.com/ollama/ollama/blob/v0.40.22/server/routes.go#L1747-L1750) and [chat](https://github.com/ollama/ollama/blob/v0.40.22/server/routes.go#L2955-L2958). It supports [thinking controls](https://github.com/ollama/ollama/blob/v0.40.22/server/model_thinking.go#L57-L91). Verify equivalent behavior on the installed build. Keep the suffix and the default thinking-off policy.

If NVIDIA-SMI works directly but the diagnostic reports `gpu_unavailable`, use the [Windows environment probe](windows-nvml.md). It tests the controlled child environment without requesting inference.

## 3. Run the hardware diagnostic

In a second PowerShell window, start the [NVIDIA sampler](https://docs.nvidia.com/deploy/nvidia-smi/index.html) before inference. Save idle and peak readings privately. Ctrl+C stops this sampler.

```powershell
nvidia-smi --query-gpu=timestamp,name,driver_version,utilization.gpu,memory.used,memory.free,memory.total --format=csv -l 1
```

In the original window run the following. The `uv` offline flag limits dependency resolution. The explicit `--live` switch allows local HTTP.

```powershell
$raw = uv run --offline --frozen --python 3.11 python -m benchmarks.diagnostics --live --digest $approved --quantization Q4_K_M
$exitCode = $LASTEXITCODE
$report = Join-Path $env:TEMP ('violett-rtx5080-' + [guid]::NewGuid() + '.json')
$raw | Set-Content -LiteralPath $report -Encoding utf8
Write-Output $report
$raw
if ($exitCode -ne 0) { throw 'Hardware check failed. Inspect the error code above.' }
$result = $raw | ConvertFrom-Json
if ($result.ok -ne $true -or $result.scope -ne 'live' -or $result.platform -ne 'win32') { throw 'No Windows live result' }
```

The [diagnostic](../benchmarks/diagnostics.py) checks version, [installed tag and digest](https://docs.ollama.com/api/tags), local Qwen metadata, quantization and the requested context. It checks the tag again and records [resident bytes, VRAM placement and loaded context](https://docs.ollama.com/api/ps) after each scenario. It requires one 16 GB RTX 5080, positive free VRAM and full GPU placement. The provider's reported VRAM allocation must fit both device capacity and total used VRAM measured by NVIDIA, allowing one MiB for integer rounding of usage. Driver and capacity must remain stable. An incompatible estimate fails as `inconsistent_vram`. CPU offload, missing telemetry, changed tags and unexpected answers fail. Device-wide utilization includes other processes. A consistent snapshot alone cannot establish peak consumption or attribute activity to this model. No automatic pull, retry on cloud or configuration change occurs. Treat failures as unqualified. Stop on paging or lost responsiveness.

The [PRIME scenarios](../benchmarks/diagnostics_prime.py) run against temporary synthetic accounts. Instant verifies a short answer twice. Thoughtful recalls a reviewed SQLite note with its source, then a badge code from the previous user turn. Deep requires verified [tool calls](https://docs.ollama.com/capabilities/tool-calling) in separate rounds, from note search through percentage calculation and a 25% increase. The final scenario interrupts a streaming background turn with foreground work. It requires an interrupted provider, a durable cancelled job, no tool receipts or approval, free scheduler slots and a correct foreground answer. A run without overlap fails. Client cancellation alone cannot establish when the server released GPU capacity. Check the sampler for lingering work.

For a failed Deep tool scenario, use the [structured tool diagnostic](qwen-tool-verification.md) with `--tool-diagnostics`. It preserves the complete hardware, model and workflow checks.

## 4. Check cold and warm responsiveness

Record the checkout revision, Windows build, server defaults, driver, RAM, digest and context with every result. For a cold observation, wait for natural unload and verify `checks.before.residency` equals `cold`. If already resident, keep that result separate. Repeat section 3 five times without unloading. Compare `checks.warm` with `checks.cancellation.foreground`. Preserve failures and lost overlap. `first_token_ns` measures first validated nonempty assistant text, `first_visible_ns` measures first answer released by PRIME and `elapsed_ns` measures the full turn. The [server counts](https://docs.ollama.com/api/chat) in `rounds` are separate from conservative host byte bounds. Decode speed excludes loading and prompt processing. Null values are unmeasured.

## 5. Compare installed models with Cognitive Engine V1

After the diagnostic passes, use the [seven-arm comparison](qualification.md) to compare the approved digest across cognitive configurations. It rechecks the digest, loaded context and GPU readings around every scored turn. It records system memory, answer quality, real server counts when present, and a separate foreground interruption trial.

For historical comparisons only, the [two-lane harness](../benchmarks/local_models.py) below reads inventory once. Do not use its exit status or recorded tag to certify a digest throughout the run. Use a fresh local results file. Repeat at `16384` and `32768` only if the previous window left adequate headroom. Change `$env:VIOLETT_OLLAMA_CONTEXT` and rerun section 3 each time. Use a new approved digest for each tag. The [27B candidate](https://ollama.com/library/qwen3.5:27b-q4_K_M) may exceed available VRAM. Leave it unqualified if it cannot fit.

```powershell
$results = Join-Path $env:TEMP ('prime-models-' + [guid]::NewGuid() + '.jsonl')
uv run --offline --frozen --python 3.11 python -m benchmarks.local_models --live --candidate configured --contexts $env:VIOLETT_OLLAMA_CONTEXT --repeats 5 | Set-Content -Path $results -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw 'Incomplete comparison' }
Get-Content $results | ForEach-Object { ConvertFrom-Json $_ } | Format-Table model, context, residency, lane, case, repeat, status, correct, skip
```

The benchmark emits skipped and failed rows even on exit zero. Check each row's digest, version, template and parameter fingerprints, placement, actual job budget and profile. Exclude `repeat=0` warm-ups and injected transports from comparisons. Count skips separately and keep failures in denominators. Compare matched bare and PRIME math, Python tracing and conversation trials. PRIME also checks source recall, early and corrected facts under context pressure, and ordered tool use. Blind two reviewers to model and lane. Score conversational usefulness and naturalness from 1 (awkward or irrelevant) to 5 (fluent, empathetic and actionable) using the [review sheet](../benchmarks/review.md).

For bounded stress, repeat with `--repeats 10` and a fresh file. Record successes per attempt, error distribution, median and p95 latency, decode speed, peak sampled VRAM and early versus late drift. Sampling can miss spikes. Small samples cannot select a winner. Review any apparent lead on fresh tasks in reverse candidate order before adopting a model.

## 6. Check autonomous investigation separately

See the [containment decision](experiments.md#windows-containment-decision). Windows must refuse `--investigation` with `unsupported_sandbox`. On a supported macOS or Linux research host, run the synthetic [retrieval investigation](retrieval-lab.md) independently in the approved sandbox. Do not invoke the worker directly.

```sh
PYTHONPATH=src uv run --offline --frozen --python 3.11 python -m benchmarks.diagnostics --investigation
```

Require `scope=synthetic_investigation`, `ok=true`, one checkpoint restart, three worker calls, zero model rounds and external writes, and a stop for review. This check cannot qualify the Windows GPU. The separate demo supports approved authenticated tailnet gateways. Hardware diagnostics and comparisons require token-free loopback and never open a listener.

## Optional Mac client over Tailscale

Only the [interactive demo](../src/violett/prime/demo.py) may use a separately authorized gateway in this protocol. Keep Ollama bound to Windows loopback. The HTTPS gateway must authenticate a revocable bearer credential, restrict approved tailnet devices, paths and models, strip the credential before forwarding, and stream only `POST /api/show` and `POST /api/chat`. Require denial of missing and invalid credentials. Keep body logging, credential logging and Funnel disabled. Never expose Ollama directly.

On the Mac provide the approved `https://<device>.<tailnet>.ts.net` origin as `VIOLETT_OLLAMA_URL` and inject `VIOLETT_OLLAMA_TOKEN` through a secret manager. Keep credentials out of URLs, command history and the repository. The adapter verifies TLS, ignores proxy environment variables and refuses redirects. Use synthetic prompts only. No gateway is configured or tested by this runbook.

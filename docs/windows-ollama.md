# Validate local Qwen on the Windows RTX 5080

The [Ollama adapter](../src/violett/prime/ollama.py) runs on either host. The automated tests use an in-process HTTP transport. **Windows startup, GPU placement, live tool selection and tailnet connectivity still require an authorized hardware run.** No model or server starts when you import PRIME.

## 1. Prepare a local test server

Use a supported Windows installation and a current NVIDIA driver for the card. Ollama [lists the RTX 5080](https://docs.ollama.com/gpu) under compute capability 12.0. Install the [Windows application](https://docs.ollama.com/windows) from [Ollama](https://ollama.com/download/windows) on the test machine. Record the server and driver versions.

The compatibility baseline for this guide is [Ollama v0.40.22](https://github.com/ollama/ollama/releases/tag/v0.40.22). Its [model reference tests](https://github.com/ollama/ollama/blob/v0.40.22/internal/modelref/modelref_test.go#L36-L42) exercise a tagged name followed by `:local`. Both [show](https://github.com/ollama/ollama/blob/v0.40.22/server/routes.go#L1747-L1750) and [chat](https://github.com/ollama/ollama/blob/v0.40.22/server/routes.go#L2955-L2958) reject remote aliases when this suffix is present. Verify this behavior on the installed build before using private data. Keep the suffix enforcement in place if an older server reports a missing model.

The desktop app normally runs in the background. For a temporary foreground test, quit the tray app first. In a dedicated PowerShell window run the following. This leaves Windows services and persistent environment settings alone.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
ollama serve
```

Use a second PowerShell window for all subsequent client commands. For the desktop app instead, use the [Windows environment settings](https://docs.ollama.com/faq) for those two variables and relaunch Ollama from Start. Run only one server. Keep its listener on loopback and check that cloud features are disabled in the startup log.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:VIOLETT_OLLAMA_URL = 'http://127.0.0.1:11434'
$env:VIOLETT_OLLAMA_MODEL = 'qwen3.5:9b-q4_K_M'
$env:VIOLETT_OLLAMA_CONTEXT = '8192'
$base = $env:VIOLETT_OLLAMA_URL
Invoke-RestMethod -Uri "$base/api/version"
Get-NetTCPConnection -State Listen -LocalPort 11434 | Select-Object LocalAddress, OwningProcess
nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used --format=csv
ollama list
```

## 2. Confirm the tagged model

Start with [Qwen3.5 9B Q4_K_M](https://ollama.com/library/qwen3.5:9b-q4_K_M). The library lists a 6.6 GB package with tools and thinking. The model size alone cannot predict peak VRAM usage. This is a candidate for measurement. If the model is absent, obtain approval for the download before running `ollama pull $env:VIOLETT_OLLAMA_MODEL`. PRIME never pulls weights.

```powershell
$model = $env:VIOLETT_OLLAMA_MODEL
$query = @{
    model = $model + ':local'
    options = @{num_ctx = [int]$env:VIOLETT_OLLAMA_CONTEXT}
}
$info = Invoke-RestMethod -Uri "$base/api/show" -Method Post -ContentType 'application/json' -Body ($query | ConvertTo-Json)
$info.details | Select-Object family, parameter_size, quantization_level
$info | Select-Object capabilities, thinking, remote_host, remote_model, serving_context_length
(Invoke-RestMethod -Uri "$base/api/tags").models | Select-Object name, digest
```

Match the installed quantization and save the digest alongside measurements. Check for `completion` and `tools`, local model metadata, empty remote fields, and support for [disabling thinking](https://github.com/ollama/ollama/blob/v0.40.22/server/model_thinking.go#L57-L91). PRIME repeats [the metadata check](https://docs.ollama.com/api-reference/show-model-details) before each chat, sending only the model and context option. An unsupported configuration stops the turn.

## 3. Exercise a live turn

From the checkout root with Python 3.11+ and `uv` available, run the optional synthetic demo. This requires the configured server. Ordinary CI stays offline.

```powershell
$env:PYTHONPATH = 'src'
uv run --frozen --python 3.11 python -m violett.prime.demo --live
```

For a separate interactive session, append `--chat` to the command. Enter a blank line to exit. This mode creates an additional temporary knowledge store for the same synthetic project. Ask about delivery latency and which pier to use. Check for four days and pier eight. The superseded choice was pier three. The interactive session does not grade answers.

For the scored demo, check for provider `ollama`, verified note retrieval followed by `calculate`, status `succeeded` and the source `Prime/Projects/line.md#Throughput`. The synthetic rate rises from 80 to 100 units per hour, a 25% increase. The demo fails if the answer lacks the required calculation or evidence. This fixture uses in-memory notes and temporary account storage. It does not exercise Windows vault permissions.

The adapter sends structured messages and function schemas to [native chat](https://docs.ollama.com/api/chat). It uses `num_ctx` for the total window and `num_predict` for the remaining output budget. The live demo reserves 2,048 units of the window for output and allows 180 seconds for the entire task. It disables truncation and context shifting. Thinking is off by default.

For a separate matched comparison, run the following pair and retain failures as observations. The host and the profile must both opt in. The [Ollama thinking controls](https://docs.ollama.com/capabilities/thinking) must advertise both boolean values and the thinking capability. Otherwise the adapter stays off or refuses an unsupported configuration. The adapter discards private reasoning and requires charged usage when thinking is active. Check actual server support before interpreting the comparison.

```powershell
uv run --frozen --python 3.11 python -m violett.prime.demo --live --mode deep
uv run --frozen --python 3.11 python -m violett.prime.demo --live --mode deep --allow-thinking
```

The adapter streams text to PRIME, which checks completed generations before displaying an answer. [Tool calls](https://docs.ollama.com/capabilities/tool-calling) are held in order until the entire NDJSON response closes cleanly with `done: true` and `done_reason: stop`. Malformed calls, [stream errors or missing completion](https://docs.ollama.com/api/errors) invalidate the batch. PRIME independently authorizes and verifies each call. It sends results back as named tool messages.

## 4. Measure context and GPU behavior

Use [NVIDIA's monitoring utility](https://docs.nvidia.com/deploy/nvidia-smi/index.html) in another window while the run is active. Check the allocated context and CPU/GPU split with [`ollama ps`](https://docs.ollama.com/context-length).

```powershell
nvidia-smi --query-gpu=timestamp,name,utilization.gpu,memory.used,memory.total --format=csv -l 1
```

1. Record idle memory. With no other jobs running, use `ollama stop $model` and measure one cold start. Run the same synthetic task five more times without unloading. Keep cold and warm results separate.
2. Repeat with `$env:VIOLETT_OLLAMA_CONTEXT` set to `16384` and then `32768` if memory permits. Keep the model, input, output ceiling and concurrency fixed. Add progressively longer synthetic history in a separate test to measure retrieval under pressure. Verify an early fact and a late correction survive.
3. Record the actual `ollama ps` context, GPU placement, peak sampled VRAM, time to first visible output, total latency, number of rounds, tool accuracy and answer quality. Where supplied, the adapter returns server token counts (`prompt_eval_count`, `eval_count`) and elapsed nanoseconds (`total_duration`) through `Finish`. PRIME's conservative byte bounds are separate from server token counts.
4. Stop increasing context if the machine begins paging, offloading to CPU or losing responsiveness. Choose the smallest window that meets the task and latency targets. On a shared host, coordinate shutdown. Ctrl+C stops monitoring or the foreground server in the corresponding window. [`ollama stop`](https://docs.ollama.com/cli) unloads one model. Quit the tray app to close a desktop server.

## 5. Compare installed models with Cognitive Engine V1

Run the [local benchmark](../benchmarks/local_models.py) **only on the authorized Windows test machine**. Use the loopback settings above without a gateway token. Set `VIOLETT_OLLAMA_MODEL` to the actual configured tag before comparing. The runner looks up the configured model, the explicit 9B tag and [Qwen3.5 27B Q4_K_M](https://ollama.com/library/qwen3.5:27b-q4_K_M) in the [installed inventory](https://docs.ollama.com/api/tags). It runs identical names once and reports absent tags as skipped. Group aliases by digest. No pulls, service changes, automatic unloading, private vaults or cloud fallback occur.

The 27B package is about 17 GB before runtime overhead. Expect a possible CPU/GPU split. Check available RAM and VRAM and begin with one window per candidate. Leave the server's automatic placement unchanged. Stop with Ctrl+C if paging or contention appears. Record the code revision, Windows build, GPU and driver, total RAM, idle consumption and any custom server or sampling settings. Use a quiet host. Run the following sampler in a separate PowerShell window before starting. Replace GPU index 0 if necessary and keep the file in a private folder.

```powershell
$samples = Join-Path $env:TEMP ("prime-memory-" + [guid]::NewGuid() + ".csv")
Write-Output $samples
while ($true) {
    $rss = Get-Process -Name 'ollama*' -ErrorAction SilentlyContinue | Measure-Object -Property WorkingSet64 -Sum
    $gpu = nvidia-smi -i 0 --query-gpu=memory.used --format=csv,noheader,nounits
    [pscustomobject]@{
        utc = [DateTime]::UtcNow.ToString('o')
        ollama_working_set_bytes = $rss.Sum
        gpu_used_mib = $gpu
    } | Export-Csv -Path $samples -NoTypeInformation -Append
    Start-Sleep -Seconds 1
}
```

For a controlled cold start, confirm the selected model is absent from `ollama ps` first. Run the following in the original client window. Use `--candidate 9b` or `--candidate 27b` in separate runs. Omitting the selector tries all installed candidates sequentially. Repeat at `16384` and `32768` only after validating headroom. Multiple approved windows can follow `--contexts`. A change of resident context may reload the model.

```powershell
$env:PYTHONPATH = 'src'
$results = Join-Path $env:TEMP ("prime-models-" + [guid]::NewGuid() + ".jsonl")
uv run --frozen --python 3.11 python -m benchmarks.local_models --live --candidate configured --contexts 8192 --repeats 5 | Set-Content -Path $results -Encoding utf8
Get-Content $results | ForEach-Object { ConvertFrom-Json $_ } | Format-Table model, context, residency, lane, case, repeat, status, correct, skip
```

Each JSON line is a skip or a task. The harness runs serially with fresh synthetic accounts. Repeat zero is a PRIME conversation warm-up. A failed warm-up ends that configuration. The remaining repeats use the same 180-second ceiling, 2,048 output units and input allowance of window minus 2,048. Thinking stays off. Server defaults can vary by model. Record their values privately and check the JSON template and parameter fingerprints, model digest, version, actual job budget and profile before pooling results. Keep the model tags fixed throughout the run.

| Field | Interpretation |
| --- | --- |
| `residency`, `before`, `after` | [Ollama running models](https://docs.ollama.com/api/ps) snapshots for the digest include model bytes, VRAM bytes and loaded context. Cold means initially absent. Warm requires the requested context already resident. Check post-run placement. Correlate UTC times with the sampler for peak observed GPU use and summed Ollama process working sets. Shared pages may be counted twice and short spikes may be missed. Leave absent samples unmeasured. |
| `first_token_ns`, `first_visible_ns`, `elapsed_ns` | Task start to first nonempty streamed assistant text chunk, first visible answer and stream completion. Tool-only proposals do not count as text. Bare text can stream immediately. PRIME validates the answer before release. Internal token creation time is unavailable. |
| `rounds`, `decode_tokens_per_second` | Per-round [server counts and timing](https://docs.ollama.com/api/chat). Decode rate divides summed output tokens by summed evaluation seconds, excluding load and prompt processing. Missing counts, incomplete streams or zero evaluation duration give a null rate. `input_bounds` are conservative host units. |
| `correct`, `tools_correct` | Bare and PRIME use identical arithmetic and Python output-tracing questions with exact numeric grading. No generated code runs. PRIME additionally checks source-backed location recall, an early fact and late correction in a growing superseding record, and verified note lookup followed by the correct percentage calculation and result. These are narrow probes. Retrieval uses synthetic fixture notes. |
| `review` | For the conversation prompt, hide model and lane and randomly order successful replies. Have two reviewers independently rate naturalness and usefulness from 1 to 5. A 1 is awkward or irrelevant, 3 is understandable but generic, 5 is fluent, empathetic and actionable within one minute. Record both scores by row. Failed turns remain failures. No automated fluency score is assigned. |

Exclude injected transports, warm-ups and skipped rows from warm comparisons. Report missing cases and failures separately. Compare matching tasks, windows, residency and placement with the same number of repeats. Report successes over attempts, tool correctness, reviewer medians, median and p95 latency, decode speed and peak sampled memory. Flag small samples. Recheck any apparent lead on new tasks and reverse candidate order before selecting a default. No RTX 5080 winner or hardware results are established by the offline tests.

## 6. Validate Autonomous Cognitive Executive V1

Use an isolated test checkout, cached dependencies and synthetic inputs only. Keep the Windows server on loopback with cloud features disabled. This protocol uses the installed model and leaves services, weights, grants and production settings unchanged. Record the checkout revision, Python version, model digest and sampling conditions from sections 1–5. Keep raw results local. The [EXPLORE laboratory](../src/violett/prime/sandbox.py) requires macOS or Linux containment. On Windows it must refuse execution. Run the [retrieval investigation](retrieval-lab.md) separately on a supported research host. Do not invoke the worker directly or substitute an unconfined process.

### Offline controls

From the repository root, use these checks before starting any live measurement. They require no Ollama server.

```powershell
$env:PYTHONPATH = 'src'
uv run --offline --frozen --python 3.11 python -m unittest discover -s tests -p 'test_*cognition.py' -v
uv run --offline --frozen --python 3.11 python -m unittest discover -s tests -p 'test_local_models.py' -v
uv run --offline --frozen --python 3.11 python -m benchmarks.reasoning --seed 313
```

Stop on a failing command. Verify the [matched reasoning comparison](metacognition.md) has the same dataset digest and limits across reproductions. Check fixed and held-out wins, regressions, approvals, retries, calls and estimated usage. The 160 pairs use a simulated provider. Process peak RSS may be unavailable on Windows. The live model comparison in section 5 uses the default controller. It cannot establish that the experimental policy improves real-model answers.

### Foreground priority during local inference

Run only with authorization for local inference. Use the same warmed model, sampler and 8,192-unit window for every trial. The offline tests exercise PRIME cancellation. The following additional probe checks the [shared inference slot](../src/violett/prime/priority.py) and real streaming adapter in one event loop. Independent command windows do not share this scheduler. The probe starts one synthetic stream, waits for actual text, then requests a short foreground answer. It prints only timings and cancellation status.

```powershell
$env:VIOLETT_OLLAMA_CONTEXT = '8192'
@'
import asyncio
from contextlib import aclosing
from time import perf_counter
from violett.prime.ollama import OllamaProvider
from violett.prime.priority import InferenceSlots
from violett.prime.routing import Inference
from violett.prime.types import Budget, Intent, Message, Sensitivity

async def probe():
    provider = OllamaProvider.from_env()
    if provider.token or not provider.url.startswith("http://127.0.0.1"):
        raise ValueError("Expected token-free loopback")
    slot, ready = InferenceSlots(), asyncio.Event()
    limits = Budget(context_tokens=6144, output_tokens=2048, seconds=180)
    async def request(text, background=False):
        prompt = Inference(text, Intent.QUESTION, "", Sensitivity.P2, (), "",
                           messages=(Message("user", text),))
        start, first = perf_counter(), None
        async with slot.claim(research=background), aclosing(provider.stream(prompt, limits)) as stream:
            async for part in stream:
                if isinstance(part, str) and part and first is None:
                    first = perf_counter() - start
                    if background:
                        ready.set()
        return first, perf_counter() - start

    short = "Reply with only the word ready."
    print("idle first/total seconds", await request(short))
    task = asyncio.create_task(request("List the integers 1 through 300 in order.", True))
    task.add_done_callback(lambda _: ready.set())
    try:
        await ready.wait()
        if task.done():
            await task
            print("inconclusive, no overlap")
            return
        print("contended first/total seconds", await request(short))
        print("background cancelled", task.cancelled())
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

asyncio.run(probe())
'@ | uv run --offline --frozen --python 3.11 python -
```

Repeat five times. Keep errors, missing text and no-overlap trials separate. An overlapping trial requires a completed foreground stream, a nonempty first-text time and `background cancelled True`. This shows client cancellation. Check the GPU sampler for lingering work and compare foreground latency with idle trials before concluding that server capacity was released promptly.

### Bounded stress and decision

After a clean foreground check, repeat section 5 with `--candidate configured --contexts 8192 --repeats 10` and a fresh results path. Repeat at 16,384 and then 32,768 only if the previous window remains responsive. Stop on paging, sustained loss of responsiveness, unexpected tool dispatch, repeated timeout or missing local placement. Inspect failed rows even when the process exits successfully. Check that the early crew and corrected route survive, that failed generations produce no unverified action, and that the percentage answer has the expected receipts. Compare early and late warm trials for latency drift, offload and memory growth. Archive the aggregate table with the cold/warm split, skipped cases and an explicit pass, fail or inconclusive verdict. Keep experimental selection disabled pending human review.

## Optional Mac client over Tailscale

Keep Ollama on Windows loopback. Use an approved HTTPS gateway on the same trusted machine. Restrict the tailnet policy to authorized devices. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) can terminate HTTPS for a loopback gateway. Keep Funnel disabled and never point Serve directly at Ollama.

The separately provisioned gateway must verify a revocable bearer credential, limit allowed models and paths to the local test deployment, strip the credential before proxying, and stream only `POST /api/show` and `POST /api/chat` to loopback. Disable request-body and credential logging. Check that missing and invalid credentials receive a denial before testing `--live`. A tailnet hostname alone establishes neither ownership nor application authorization.

On the Mac set `VIOLETT_OLLAMA_URL` to the approved HTTPS origin in the form `https://<device>.<tailnet>.ts.net`. Supply `VIOLETT_OLLAMA_TOKEN` through a secret manager in the process environment. Never put the token in the URL, command history or repository. PRIME verifies TLS, ignores proxy environment variables and refuses redirects. Verify the gateway operator and endpoint before sending even synthetic prompts.

```sh
export VIOLETT_OLLAMA_MODEL='qwen3.5:9b-q4_K_M'
export VIOLETT_OLLAMA_CONTEXT=8192
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo --live
```

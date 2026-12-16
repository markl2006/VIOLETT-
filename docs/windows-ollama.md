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

For a separate interactive session, append `--chat` to the command. Enter a blank line to exit. This mode uses the same synthetic project and does not grade answers.

For the scored demo, check for provider `ollama`, verified note retrieval followed by `calculate`, status `succeeded` and the source `Prime/Projects/line.md#Throughput`. The synthetic rate rises from 80 to 100 units per hour, a 25% increase. The demo fails if the answer lacks the required calculation or evidence. This fixture uses in-memory notes and temporary account storage. It does not exercise Windows vault permissions.

The adapter sends structured messages and function schemas to [native chat](https://docs.ollama.com/api/chat). It uses `num_ctx` for the total window and `num_predict` for the remaining output budget. The live demo reserves 2,048 units of the window for output and allows 180 seconds for the entire task. It requests no truncation, context shifting or thinking.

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

## Optional Mac client over Tailscale

Keep Ollama on Windows loopback. Use an approved HTTPS gateway on the same trusted machine. Restrict the tailnet policy to authorized devices. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) can terminate HTTPS for a loopback gateway. Keep Funnel disabled and never point Serve directly at Ollama.

The separately provisioned gateway must verify a revocable bearer credential, limit allowed models and paths to the local test deployment, strip the credential before proxying, and stream only `POST /api/show` and `POST /api/chat` to loopback. Disable request-body and credential logging. Check that missing and invalid credentials receive a denial before testing `--live`. A tailnet hostname alone establishes neither ownership nor application authorization.

On the Mac set `VIOLETT_OLLAMA_URL` to the approved HTTPS origin in the form `https://<device>.<tailnet>.ts.net`. Supply `VIOLETT_OLLAMA_TOKEN` through a secret manager in the process environment. Never put the token in the URL, command history or repository. PRIME verifies TLS, ignores proxy environment variables and refuses redirects. Verify the gateway operator and endpoint before sending even synthetic prompts.

```sh
export VIOLETT_OLLAMA_MODEL='qwen3.5:9b-q4_K_M'
export VIOLETT_OLLAMA_CONTEXT=8192
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo --live
```

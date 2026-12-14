# Prime commissioning baseline

Captured November 26, 2026, 08:15–08:17 PST on the Windows PC. The five-hour window ends by 13:14 PST. The repository-wide and ancestor searches found no `AGENTS.md`. The supplied directive was present at [VIOLETT_PRIME_5H_GOAL.md](../VIOLETT_PRIME_5H_GOAL.md).

| Area | Observed before changes |
| --- | --- |
| Source and recovery | `main` at `38dbf4a`. `git status --short --branch` showed existing tracked edits and deletions and many untracked Prime files, including `violett/`, `violett_server.py`, and `tests/`. Commissioning uses the current checkout and preserves its working state. Read-only source snapshots of the existing files selected for in-place edits were made under `%LOCALAPPDATA%\Violett\PrimeCommissionBackup-20261126T0817`. No credentials, vault, or transcript files were copied. |
| Account and startup | Current Windows token is non-admin. An interactive scheduled task named `VIOLETT Prime Uptime` is running in monitor-only mode and probes 8766, which actively refused connections. No listener was found on 8765, 8766, 8081, or 11434. The old launcher starts `violett_daemon.py`, which health-checks 8765 and starts `violett_server.py`. The legacy server binds 0.0.0.0:8765 and starts Genesis in its lifespan. No Genesis worker or running legacy hub appeared in process inspection. The existing desktop executable and separate uptime task remain outside the new deployment. |
| Python stack | Existing Python 3.12 runtime: FastAPI 0.163.1, Uvicorn 0.54.0, llama-cpp-python 0.3.37, Torch 2.12.0.dev20260408+cu128, ONNX Runtime 1.24.4. The legacy launcher points into the installed Codex runtime cache. |
| GPU and weights | `nvidia-smi` identified an NVIDIA RTX 5080, driver 621.01, 16,303 MiB VRAM. CUDA and llama.cpp GPU offload were available. Prime resolves the 2,497,281,120-byte Qwen3-4B-Instruct-2507-Q4_K_M GGUF in `%LOCALAPPDATA%\Violett\models` and has an existing bundled Llama fallback. |
| Voice and UI | Existing FastAPI-served vanilla HTML, REST text endpoint and WebSocket audio endpoint. On-host Faster-Whisper distil-large-v3 on CUDA, optional enrolled-speaker verification, and the configured local Kokoro Heart + Nicole blend. Local Whisper and Kokoro assets were found. The optional native LFM audio process was absent. Windows reported audio devices. A real recording and playback test was still pending. |
| Memory and tools | Prime’s shared SQLite archive and explicit memory live in the existing local vault. Current policy invokes recall on relevant requests and requires explicit dashboard approval for vault draft creation and retirement. Claude assistance is explicit opt-in in the legacy dashboard. Existing server diagnostics include vault metadata and do not meet the new hosting boundary. |
| Mac network path | Tailscale was absent from PATH, its standard Windows install location, and Windows services. No connected Mac client had been identified. |

## Real pre-change smoke test

FastAPI `TestClient` exercised the original `GET /health` and `POST /api/prompt` routes with an isolated commissioning vault and web requests disabled. For this smoke test only, the lifespan was bypassed so it could not start Genesis or bind a public-facing socket. The native llama.cpp stream was instrumented to timestamp its first nonempty delta.

- Health returned HTTP 200 and `online`.
- Qwen loaded in 1.336 s. System VRAM rose from 2,333 to 5,764 MiB during load.
- The original typed route returned HTTP 200 for the prism prompt after 4.963 s. The first native delta arrived after 4.777 s. The scheduler recorded one native Prime model call. The reply correctly explained that different colors bend at different angles in glass.

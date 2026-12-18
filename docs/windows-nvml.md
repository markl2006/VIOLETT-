# Windows NVIDIA-SMI environment correction

The target PC uses an RTX 5080, driver 621.01, Python 3.11 and Ollama 0.40.23. Its owner reproduced exit 255 with `Failed to initialize NVML: Unknown Error` when launching `C:\Windows\System32\nvidia-smi.exe` with only `SystemRoot`. The same absolute command succeeds under the ordinary environment and reports `NVIDIA GeForce RTX 5080, 621.01, 16303, 14140, 3`. This establishes that removing the environment breaks this installation. It does not identify a uniquely necessary variable.

## Correction and evidence

[The sampler](../benchmarks/diagnostics.py) now supplies only SystemRoot, ProgramFiles and ProgramW6432, plus a constructed system PATH. It retains the two Program Files names separately for native and legacy installation layouts. It excludes Windows aliases, profile, cache and temporary variables following the actual PC probe.

At commit `73b1239`, the owner executed the probe on the Windows RTX 5080 with driver 621.01 and supplied the JSON output. These are target-host telemetry results, reported by the owner.

| Trial | Result |
| --- | --- |
| SystemRoot only | Failed |
| SystemRoot plus ProgramFiles | Passed |
| SystemRoot plus ProgramW6432 | Passed |
| SystemRoot plus each of APPDATA, LOCALAPPDATA, controlled PATH, ProgramData, SystemDrive, TEMP, TMP, USERPROFILE or WINDIR | Each failed |
| Full candidate environment | Passed |
| Sequential removal of profiles, cache, temp, aliases and ProgramFiles | Passed |
| Removing ProgramW6432 after removing ProgramFiles | Failed |
| Final SystemRoot, ProgramW6432 and controlled PATH | Passed |
| Final confirmation of full candidate environment | Passed |

Thus either Program Files variable was individually sufficient to restore the telemetry query on this driver. Neither is individually indispensable when the other is present. The final environment keeps both for installation compatibility. The extra retained variables proposed initially have been removed based on this evidence.

[NVIDIA's NVML reference](https://docs.nvidia.com/deploy/nvml-api/latest/nvml-api-reference.html) documents the native `ProgramW6432\NVIDIA Corporation\NVSMI` location and `Windows\System32` for DCH drivers. It does not specify a sufficient environment for every driver. [Windows environment blocks](https://learn.microsoft.com/en-us/windows/win32/procthread/environment-variables) are replaced when a caller supplies its own block. The PC experiment identifies the missing Program Files dependency for this installation. It does not establish universal requirements for every driver.

PATH is built from System32 and the selected installation directory. The executable is still an absolute system or native NVIDIA installation path, with the system copy preferred. A missing executable fails. There is no shell or PATH search for the executable, and no retry that inherits the full environment. The child runs from its installation directory to exclude the checkout from the [current-directory DLL search](https://learn.microsoft.com/en-us/windows/win32/dlls/dynamic-link-library-search-order). Configured directory values must be absolute local Windows paths, without traversal, environment expansion, alternate streams or PATH separators.

The five-second timeout, nonzero exit handling and all GPU, VRAM, utilization and Ollama placement checks remain intact. Proxy settings, credentials, arbitrary PATH entries and CUDA/NVML overrides are excluded. No command changes GPU settings, downloads weights or modifies services.

## Identify the necessary variables on the PC

The read-only [environment probe](../scripts/windows_gpu_environment.py) uses the same trusted command, installation directory and timeout as the sampler. It tests the original SystemRoot-only block, each single addition, the controlled block, and sequential removal of optional entries. It then reconfirms the reduced and full controlled blocks. SystemRoot and the constructed PATH remain fixed during removal trials.

This is a deletion experiment on one driver, under a fixed working directory. It reports a reduced successful set in its trial order when results are stable. Alternative sufficient sets and driver-version dependencies remain possible. The probe emits variable names and pass/fail results, never values or raw child errors. A failed controlled block or final confirmation exits nonzero.

After PR review and merge, use ordinary PowerShell from the PC checkout.

```powershell
Set-Location -LiteralPath (Join-Path $HOME 'VIOLETT')
git switch main
if ($LASTEXITCODE -ne 0) { throw 'Cannot switch to main' }
git pull --ff-only origin main
if ($LASTEXITCODE -ne 0) { throw 'Cannot update main' }
uv sync --frozen --python 3.11
if ($LASTEXITCODE -ne 0) { throw 'Environment setup failed' }
$env:PYTHONPATH = 'src'
$probe = Join-Path $env:TEMP ('violett-nvml-' + [guid]::NewGuid() + '.json')
$raw = uv run --offline --frozen --python 3.11 python -m scripts.windows_gpu_environment
$probeExit = $LASTEXITCODE
$raw | Set-Content -LiteralPath $probe -Encoding utf8
Write-Output $probe
$raw
if ($probeExit -ne 0) { throw 'Inspect the environment probe before inference' }
```

To review on the PC before merge, fetch and switch to `origin/codex/windows-nvml-env` instead of main. Retain local untracked test logs.

After the probe passes, keep the same PowerShell session and use the existing approved installed tag and independently verified digest. The example matches the installed `qwen3.5:9b` tag.

```powershell
$env:VIOLETT_OLLAMA_URL = 'http://127.0.0.1:11434'
$env:VIOLETT_OLLAMA_MODEL = 'qwen3.5:9b'
$env:VIOLETT_OLLAMA_CONTEXT = '8192'
$approved = Read-Host 'Approved model SHA-256 digest (64 lowercase hexadecimal digits)'
if ($approved -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid digest' }
$report = Join-Path $env:TEMP ('violett-rtx5080-' + [guid]::NewGuid() + '.json')
$raw = uv run --offline --frozen --python 3.11 python -m benchmarks.diagnostics --live --digest $approved --quantization Q4_K_M
$diagnosticExit = $LASTEXITCODE
$raw | Set-Content -LiteralPath $report -Encoding utf8
Write-Output $report
$raw
if ($diagnosticExit -ne 0) { throw 'Inspect the saved diagnostic failure' }
```

The [existing live protocol](windows-ollama.md) describes loopback, cloud-disabled operation and independent NVIDIA sampling. The environment probe performs telemetry queries only. The diagnostic additionally requests local inference.

## Validation limits

The regression suite verifies directory selection, environment filtering, native Program Files precedence, timeout, exit 255, missing files, invalid paths and invalid GPU output. The probe tests verify variable isolation and failure propagation. Windows CI exercises the policy and subprocess contract using synthetic telemetry. A successful hosted Windows test suite cannot establish driver 621.01 initialization or live RTX 5080 acceptance.

**Final sampler passed on the target GPU, as reported by the owner.** At runtime commit `123d7a3`, the owner executed `asyncio.run(_sample())` on Windows Python 3.11. The final narrowed environment returned `NVIDIA GeForce RTX 5080, 621.01, 16303, 14303, 8`. This directly confirms telemetry collection through the corrected sampler. This macOS development workspace has no Windows NVIDIA GPU. The complete live Ollama diagnostic remains pending. Telemetry success alone does not qualify inference, placement or conversation behavior.

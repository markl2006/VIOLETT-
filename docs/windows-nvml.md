# Windows NVIDIA-SMI environment correction

The target PC uses an RTX 5080, driver 621.01, Python 3.11 and Ollama 0.40.23. Its owner reproduced exit 255 with `Failed to initialize NVML: Unknown Error` when launching `C:\Windows\System32\nvidia-smi.exe` with only `SystemRoot`. The same absolute command succeeds under the ordinary environment and reports `NVIDIA GeForce RTX 5080, 621.01, 16303, 14140, 3`. This establishes that removing the environment breaks this installation. It does not identify a uniquely necessary variable.

## Correction and evidence

[The sampler](../benchmarks/diagnostics.py) now supplies an explicit set of directory variables. It retains `ProgramFiles` and `ProgramW6432` separately, synthesizes `WINDIR` from `SystemRoot` and derives `SystemDrive`. It retains `ProgramData` and, when present, `USERPROFILE`, `LOCALAPPDATA`, `APPDATA`, `TEMP` and `TMP` for driver configuration, caches and temporary storage. These latter entries are compatibility candidates, whose necessity on this driver awaits measurement.

[NVIDIA's NVML reference](https://docs.nvidia.com/deploy/nvml-api/latest/nvml-api-reference.html) documents the native `ProgramW6432\NVIDIA Corporation\NVSMI` location and `Windows\System32` for DCH drivers. It does not specify a sufficient environment for every driver. [Windows environment blocks](https://learn.microsoft.com/en-us/windows/win32/procthread/environment-variables) are replaced when a caller supplies its own block. Public documentation and this reproduction support preserving selected Windows locations. They do not support claiming that every retained variable is necessary.

PATH is built from System32 and the selected installation directory. The executable is still an absolute system or native NVIDIA installation path, with the system copy preferred. A missing executable fails. There is no shell or PATH search for the executable, and no retry that inherits the full environment. The child runs from its installation directory to exclude the checkout from the [current-directory DLL search](https://learn.microsoft.com/en-us/windows/win32/dlls/dynamic-link-library-search-order). Configured directory values must be absolute local Windows paths, without traversal, environment expansion, alternate streams or PATH separators.

The five-second timeout, nonzero exit handling and all GPU, VRAM, utilization and Ollama placement checks remain intact. Proxy settings, credentials, arbitrary PATH entries and CUDA/NVML overrides are excluded. No command changes GPU settings, downloads weights or modifies services.

## Identify the necessary variables on the PC

The read-only [environment probe](../scripts/windows_gpu_environment.py) uses the same trusted command, installation directory and timeout as the sampler. It tests the original SystemRoot-only block, each single addition, the controlled block, and sequential removal of optional entries. It then reconfirms the reduced and full controlled blocks. SystemRoot and the constructed PATH remain fixed during removal trials.

This is a deletion experiment on one driver, under a fixed working directory. It reports an inclusion-minimal successful set in its trial order when results are stable. Alternative sufficient sets and driver-version dependencies remain possible. The probe emits variable names and pass/fail results, never values or raw child errors. A failed controlled block or final confirmation exits nonzero.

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

**Target hardware rerun pending.** This development environment has no Windows NVIDIA GPU. Use the saved probe and diagnostic reports to establish whether the controlled environment is sufficient and which retained variables this particular driver requires.

# Train a Phase 1 adapter on the Windows RTX 5080

Use [scripts/train_adapter.py](../scripts/train_adapter.py) for v3, v4 and v5.
Run the following PowerShell blocks in one session on the training PC. Training
runs outside the Lab scheduler. Keep the Agent idle, reserve the GPU for the
trainer and use a local, cloud-disabled Ollama at `127.0.0.1:11434` with the
approved `qwen3.5:9b` Q4_K_M installed. Allow about 80 GB of free disk space
and enough system RAM for a BF16 CPU merge.

## Match the deployed revision

After the change merges, use Lab's existing **Update Everything** flow on both
hosts. The [Windows manager](lab/development-windows.md) deploys the full Git
tree. Use a separate training checkout at that exact commit so updates cannot
move the training files during a run. Keep weights and Python environments
outside the managed checkout.

```powershell
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'VIOLETT\LabDevelopment'
$active = (Get-Content -Raw (Join-Path $root 'state.json') | ConvertFrom-Json).active
$tree = Join-Path $root $active.directory
$sha = git -C $tree rev-parse --verify HEAD
if ($LASTEXITCODE -or $sha -cne $active.commit) { throw 'Check the active Lab revision' }
$repo = Join-Path $HOME "violett-training-$sha"
if (!(Test-Path -LiteralPath $repo)) {
    git clone --no-checkout --single-branch --branch main https://github.com/markl2006/VIOLETT-.git $repo
    if ($LASTEXITCODE) { throw 'Clone failed' }
    git -C $repo switch --detach $sha
    if ($LASTEXITCODE) { throw 'Checkout failed' }
}
$counts = @{
    fixtures = 10
    fixtures_train = 10
    fixtures_train_v2 = 30
    fixtures_train_v3 = 40
    fixtures_train_v4 = 40
    fixtures_heldout = 10
    fixtures_heldout_ext = 30
}
foreach ($path in @($tree, $repo)) {
    $revision = git -C $path rev-parse --verify HEAD
    if ($LASTEXITCODE -or $revision -cne $sha) { throw "Revision mismatch in $path" }
    $changes = git -C $path status --porcelain '--untracked-files=all'
    if ($LASTEXITCODE -or $changes) { throw "Check local changes in $path" }
    foreach ($name in $counts.Keys) {
        $files = @(git -C $path ls-files -- "benchmarks/phase_1_adapter/$name/*.json")
        if ($LASTEXITCODE -or $files.Count -ne $counts[$name]) { throw "Check $name in $path" }
    }
}
Set-Location -LiteralPath $repo
git rev-parse HEAD
```

## Prepare the training environment

Use Python 3.12 x64 and a driver compatible with the CUDA 12.8 PyTorch build.
The [Windows pins](../training/requirements-5080.txt) are separate from Lab's
environment. Install matching [llama.cpp b13623 source and Windows binaries](https://github.com/ggml-org/llama.cpp/releases/tag/b13623).
Adjust the two tool paths for your installation. Keep the full source tree,
including `conversion` and `gguf-py`.

```powershell
$envDir = Join-Path $HOME 'violett-train-5080'
py -3.12 -m venv $envDir
if ($LASTEXITCODE) { throw 'Training environment creation failed' }
$py = Join-Path $envDir 'Scripts\python.exe'
& $py -m pip install '--only-binary=:all:' -r .\training\requirements-5080.txt
if ($LASTEXITCODE) { throw 'Training dependency installation failed' }
& $py -c "import torch, bitsandbytes, peft; assert torch.cuda.is_available() and torch.cuda.is_bf16_supported(); print(torch.cuda.get_device_name())"
if ($LASTEXITCODE) { throw 'Check the NVIDIA driver and CUDA build' }
$cpp = 'C:\llama.cpp'
$quant = 'C:\llama-bin\llama-quantize.exe'
& $py .\scripts\train_adapter.py --help
```

## Cache once, then train offline

Skip this online step if the pinned base is already cached under this Windows
account. For a new cache, use [snapshot_download](https://huggingface.co/docs/huggingface_hub/en/guides/download)
once. It uses the same repository and immutable revision as the trainer.

```powershell
Remove-Item Env:HF_HUB_OFFLINE -ErrorAction SilentlyContinue
& $py -c "from huggingface_hub import snapshot_download; from train_lora_v3 import BASE, REVISION; print(snapshot_download(BASE, revision=REVISION, allow_patterns=['*.json','*.jinja','*.safetensors','merges.txt'], max_workers=1))"
if ($LASTEXITCODE) { throw 'Base download incomplete. Retry the cache step later.' }
```

Set [HF_HUB_OFFLINE=1](https://huggingface.co/docs/huggingface_hub/en/package_reference/environment_variables#hfhuboffline)
before starting Python. This avoids Hub metadata requests during training and
merge, including the rate-limit failure seen on the PC. A missing file requires
the cache step above. Local Ollama remains available.

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
ollama ps
& $py .\scripts\train_adapter.py --version 5 --repo $repo --check-only
if ($LASTEXITCODE) { throw 'Baseline prompt verification failed' }
& $py .\scripts\train_adapter.py --version 5 --repo $repo --llama-cpp $cpp --quantizer $quant --epochs 3
if ($LASTEXITCODE) { throw 'Training or export failed. Inspect the last completed stage.' }
```

The preflight requires an empty `ollama ps`. It compares every training prompt
and used token ID against the baseline's installed renderer and GGUF vocabulary
with `think=false`. It repeats these checks on the imported tag. The v5 training
fixture SHA-256 for this revision is
`a323614dbcf50fda17b9a979f0772acd78cdf7ee78ed350ff668c0fd6fb25ed8`.
Record it with the Git revision, epoch count, Ollama version and final model digest.

## Recipes and outputs

| Version | Inputs under benchmarks/phase_1_adapter | Examples | Epochs | Learning rate | Updates |
| --- | --- | ---: | ---: | ---: | ---: |
| [3](../train_lora_v3.py) | fixtures_train_v2, fixtures_train, fixtures | 50 | 4 | 0.0001 | 40 |
| [4](../train_lora_v4.py) | v3 inputs plus fixtures_train_v3 | 90 | 2 | 0.00005 | 36 |
| [5](../train_lora_v5.py) | v4 inputs plus fixtures_train_v4 | 130 | 3 | 0.00005 | 78 |

Use `--version 3` or `--version 4` and omit `--epochs` to reproduce the older
defaults. Each run starts from the pinned Qwen base. V4 and v5 average one
example per family per update. V5 uses each of the 26 examples in each family
once per epoch. Only the answer and EOS contribute to loss. LoRA uses rank 16,
alpha 32 and dropout 0.05.

The default v5 output is `runtime/adapter-out-v5`. The trainer saves the LoRA,
merges it into fresh BF16 weights, converts to F16 GGUF and quantizes to
`violett-adapter-5-Q4_K_M.gguf`. It preserves the baseline Modelfile template
and parameters, runs `ollama create violett-adapter-5:latest`, verifies the
import and prints the full manifest digest from [Ollama's local inventory](https://docs.ollama.com/api/tags).
It refuses to overwrite an existing tag. If conversion failed after saving the
adapter, repeat the same command with `--export-only` and the same output directory.
If verification failed after creation, inspect the unverified tag before retrying.

Follow the [Windows candidate approval procedure](lab/setup-windows.md#optional-phase-1-candidate)
separately. **Training data check v4** scores the 40 new examples. All versions
exclude `fixtures_heldout` and `fixtures_heldout_ext`. Run those comparisons
separately to assess generalization. The original smoke fixtures are training
inputs, so their scores measure retention on seen examples.

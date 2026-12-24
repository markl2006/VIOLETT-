# Train a Phase 1 adapter on the Windows RTX 5080

Use [scripts/train_adapter.py](../scripts/train_adapter.py) for v11 procedural
training, v10 teacher distillation or versions 3 through 8. Run the setup and your
chosen recipe in one PowerShell session on the training PC. Training
runs outside the Lab scheduler. Keep the Agent idle, reserve the GPU for the
trainer and use a local, cloud-disabled Ollama at `127.0.0.1:11434` with the
approved `qwen3.5:9b` Q4_K_M installed. Allow about 80 GB of free disk space
per build, including intermediate weights, and enough RAM for a BF16 CPU merge.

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
    fixtures_train_v5 = 60
    fixtures_train_v6 = 50
    fixtures_train_v7 = 750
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
```

## Train v11 from procedural gold solutions

Start with no models listed by `ollama ps`. The [v11 recipe](../benchmarks/phase_1_adapter/train_lora_v11.py)
uses 150 examples from one family in `fixtures_train_v7` and joins the solutions
in `fixtures_train_v7.thinking.json` by fixture ID. The trainer reads all 750
training rows to check family counts, unique IDs and matching solutions. It
never generates teacher responses. The [fixture manifest](../benchmarks/phase_1_adapter/fixtures_train_v7_manifest.json)
records the seed, generator hash and counts.

For a single build, set `$families = @('planning')`. The full sequence starts
each family from the pinned base. Each check compares all 150 thinking prompts
with Ollama's render-only output and checks the vocabulary. A mismatch stops
the run before fitting weights.

```powershell
$families = @('memory', 'planning', 'reasoning', 'robustness', 'tools')
foreach ($family in $families) {
    & $py .\scripts\train_adapter.py --version 11 --family $family --repo $repo --check-only
    if ($LASTEXITCODE) { throw "Gold data or prompt check failed for $family" }
    & $py .\scripts\train_adapter.py --version 11 --family $family --repo $repo --llama-cpp $cpp --quantizer $quant
    if ($LASTEXITCODE) { throw "Training or export failed for $family" }
}
```

Look for `150 examples, 3 epochs, 450 updates, LR 5e-05` and `150 prompts matched`
on the base and the imported adapter. As in v10 the prompt ends with
`<|im_start|>assistant\n<think>\n`. V11 masks the prompt and trains on
`{gold solution}\n</think>\n\n{expected}` and the end token. The default
`runtime/adapter-out-v11-<family>` directory holds the LoRA, merged weights and
`violett-adapter-v11-<family>-Q4_K_M.gguf`. Record the full digest printed for
`violett-adapter-v11-<family>:latest` after export.

For a flat copy, place `train_lora_v11.py` beside `train_lora_v3.py` and
`train_lora_v4.py` from this revision. Replace `.\scripts\train_adapter.py --version 11`
in both commands with `C:\violett-adapter-test\train_lora_v11.py`, keeping
`--family` and `--repo`. See [procedural evaluation and self-training](phase-1-procedural.md)
for separate calibration and trace collection commands.

## Train the five v10 family adapters

Start with no models listed by `ollama ps`. V10 uses the same pinned dependencies
as v8. The teacher must advertise thinking and at least 65,536 tokens of context.
Ollama must expose the GGUF vocabulary through verbose `/api/show` and the rendered
template through `/api/chat` with `_debug_render_only=true`.

**The first `--check-only` call generates and caches teacher responses.** It
then verifies the training prompts and exits before fitting weights. To try
one family, set `$families = @('planning')`. Each family starts from the pinned
base in a new process.

```powershell
$families = @('memory', 'planning', 'reasoning', 'robustness', 'tools')
foreach ($family in $families) {
    & $py .\scripts\train_adapter.py --version 10 --family $family --repo $repo --check-only
    if ($LASTEXITCODE) { throw "Teacher or prompt check failed for $family" }
    & $py .\scripts\train_adapter.py --version 10 --family $family --repo $repo --llama-cpp $cpp --quantizer $quant
    if ($LASTEXITCODE) { throw "Training or export failed for $family" }
}
```

For a flat copy, put [train_lora_v10.py](../benchmarks/phase_1_adapter/train_lora_v10.py)
beside `train_lora_v3.py` and `train_lora_v4.py` from **this revision**.
Replace `.\scripts\train_adapter.py --version 10` in both commands with
`C:\violett-adapter-test\train_lora_v10.py`. Keep `--family` and `--repo`.

### What the teacher keeps

V10 selects 36 tasks per family from `fixtures_train` and `fixtures_train_v2`
through `fixtures_train_v5`. It excludes retention (`fixtures`), `fixtures_train_v6`,
`fixtures_train_v7` and every held-out set. The teacher receives one user
message per task with `think=true`, `num_ctx=65536`, `num_predict=49152`,
`temperature=0`, `seed=42`, `top_p=1` and `top_k=1`. The trainer requests a single
JSON response, checks the resident tag, digest and context, then keeps only
completed `stop` responses with nonblank `message.thinking` and `message.content`
equal to the expected string, including whitespace. Look for
`kept N/36 thinking traces` and the skipped count. The run stops if no examples
qualify.

### Cache and resume

Keep `runtime/adapter-out-v10-<family>/thinking-traces.json` private. It contains
the tasks, answers and raw teacher reasoning. Keep it out of source control,
reports and support logs. The first run needs an empty or absent output directory.
Later runs reuse the cache after checking the teacher digest, family, request
settings, ordered fixture fingerprint, retained rows and counts. A mismatch
stops the run. **Caches made with the previous 32,768-token context cannot be
reused with this budget.** Keep the old cache with its original build and pass
the same new, empty `--out` directory to both commands for each family.

Training requires the cache to be the only file in that output directory.
If conversion fails after saving the LoRA, repeat the export command with
`--export-only`, the original cache and the saved weights in the same directory.
The trainer refuses to overwrite existing Ollama tags. When restarting the loop,
include only unfinished families.

### Verify the prompts and imports

For every retained task the pinned tokenizer's `apply_chat_template` with
`add_generation_prompt=True` and `enable_thinking=True` must match Ollama's
render byte for byte, ending with `<|im_start|>assistant\n<think>\n`. Prompt
labels are masked with `-100`. The loss covers
`{thinking}\n</think>\n\n{answer}` followed by the `<|im_end|>` EOS token.
The trainer rejects token boundary mismatches and prompts over 16,384 tokens
or targets over 49,152 tokens, including EOS. Long traces can still exhaust VRAM.

Look for `N prompts matched` on both the base and the imported family tag,
where `N` is the retained count. Record the printed training SHA-256 and full
Ollama digest for each family. The hash covers the retained traces, so it can
differ across teacher builds. Each output directory contains the LoRA, merged
weights and `violett-adapter-v10-<family>-Q4_K_M.gguf`. Import creates
`violett-adapter-v10-<family>:latest` with the base template and parameters.
Training leaves Lab approvals unchanged.

## Reproduce v8 or another historical recipe

```powershell
& $py .\scripts\train_adapter.py --version 8 --repo $repo --check-only
if ($LASTEXITCODE) { throw 'Baseline prompt verification failed' }
& $py .\scripts\train_adapter.py --version 8 --repo $repo --llama-cpp $cpp --quantizer $quant
if ($LASTEXITCODE) { throw 'Training or export failed. Inspect the last completed stage.' }
```

For a flat copy in `C:\violett-adapter-test`, place `train_lora_v8.py` beside
`train_lora_v3.py`, `train_lora_v4.py` and `train_lora_v5.py` from the same
revision. Replace `.\scripts\train_adapter.py --version 8` in each command
with `C:\violett-adapter-test\train_lora_v8.py`. Keep `--repo $repo` pointing
at the checkout that contains the fixtures. The flat script retains the v6
header verbatim, so its standalone `--help` still describes adapter 6. Confirm
the v8 run prints `180 examples, 2 epochs, 72 updates, LR 5e-05`.

For v3 through v8 the preflight requires an empty `ollama ps`. It compares
every training prompt and used token ID against the baseline's installed
renderer and GGUF vocabulary with `think=false`. It repeats these checks on
the imported tag. Record the
training fixture SHA-256 with the Git revision, epoch count, Ollama version
and final model digest.

| Recipe | Training fixture SHA-256 |
| --- | --- |
| v5 | `a323614dbcf50fda17b9a979f0772acd78cdf7ee78ed350ff668c0fd6fb25ed8` |
| v6 | `b79a1a0075dc225fd46fe18cba1d69a76cb293571a4e09845105a119708927f3` |
| v7 | `de4d4f6223162635f35b99d7fcd3388154c24f081558f557d0c789de28ae3094` |
| v8 | `cce23cdf125c97af138cd94fe94909a17ae353f3960866569ed7e3f25e07a6b8` |

## Recipes and outputs

| Version | Inputs under benchmarks/phase_1_adapter | Examples | Epochs | Learning rate | Updates |
| --- | --- | ---: | ---: | ---: | ---: |
| [3](../train_lora_v3.py) | fixtures_train_v2, fixtures_train, fixtures | 50 | 4 | 0.0001 | 40 |
| [4](../train_lora_v4.py) | v3 inputs plus fixtures_train_v3 | 90 | 2 | 0.00005 | 36 |
| [5](../train_lora_v5.py) | v4 inputs plus fixtures_train_v4 | 130 | 3 | 0.00005 | 78 |
| [6](../train_lora_v6.py) | v5 inputs plus fixtures_train_v5 | 190 | 2 | 0.00005 | 76 |
| [7](../benchmarks/phase_1_adapter/train_lora_v7.py) | fixtures_train and fixtures_train_v2 through fixtures_train_v6 | 230 | 2 | 0.00005 | 92 |
| [8](../train_lora_v8.py) | fixtures_train and fixtures_train_v2 through fixtures_train_v5 | 180 | 2 | 0.00005 | 72 |
| [10](../benchmarks/phase_1_adapter/train_lora_v10.py) | v8 inputs filtered to one family, correct teacher responses only | N of 36 | 2 | 0.00005 | 2 × N |
| [11](../benchmarks/phase_1_adapter/train_lora_v11.py) | fixtures_train_v7 and matching gold solutions for one family | 150 | 3 | 0.00005 | 450 |

V10 and v11 require `--family`. Omit `--epochs` to use the selected recipe's
defaults. Each run starts from the pinned Qwen base. Versions 4 through
8 average one example per family per update. V8 uses each of the 36 examples in
each family once per epoch, in a reproducible shuffle. In v3 through v8 only
the answer and EOS contribute to loss. V10 and v11 shuffle the examples from
one family and update once per example. LoRA uses rank 16, alpha 32 and dropout 0.05.

The default v8 output is `runtime/adapter-out-v8`. The trainer saves the LoRA,
merges it into fresh BF16 weights, converts to F16 GGUF and quantizes to
`violett-adapter-8-Q4_K_M.gguf`. It preserves the baseline Modelfile template
and parameters, runs `ollama create violett-adapter-8:latest`, verifies the
import and prints the full manifest digest from [Ollama's local inventory](https://docs.ollama.com/api/tags).
V8 stops if either prompt check matches anything other than 180 examples.
Look for `violett-adapter-8:latest: 180 prompts matched` after import.

The trainer refuses to overwrite an existing tag. If conversion failed after saving the
adapter, repeat the same command with `--export-only` and the same output directory.
If verification failed after creation, inspect the unverified tag before retrying.

## Evaluate in Lab

Follow the [Windows candidate approval procedure](lab/setup-windows.md#optional-phase-1-candidate)
separately. Phase 1 benchmarks now use `think=true` with a 65,536-token
context and 49,152-token generation budget, including for historical adapters.
The gate scores only `message.content`. Compare results under the same thinking
mode.

**Run All** checks nine sets, with 280 fixtures per model. When
`candidate_models_by_family` contains all five approved tags and digests,
Lab also runs the oracle and router diagnostics on the same 40 held-out tasks.
Only the single-adapter `heldout_ext` result determines the gate. The calibrated
set remains a separate evaluation.

The [router](../benchmarks/phase_1_adapter/router.py) fits once per process on
training text from `fixtures_train` through `fixtures_train_v7` (980 tasks in
this checkout). With scikit-learn in the Agent environment it combines word and
character TF-IDF features in a multiclass logistic regression. It falls back to
the approved base when the top probability is below 0.45 or the closest training
task has cosine similarity below 0.30. Without scikit-learn it uses the nearest
word TF-IDF match and the same similarity cutoff. No held-out text enters the fit.

The 50 examples in `fixtures_train_v6` were used to train adapter v7 and are
excluded from adapters v8, v10 and v11. Their diagnostic scores
measure generalization for v8 and performance on seen examples for v7.
All versions exclude every held-out set. Versions 3 through 6 trained on the
ten smoke examples in `fixtures`. V7, v8, v10 and v11 exclude those examples so
the retention check uses unseen data.

## What adapter 6 tests

At revision `1d3f873`, adapter 5 solved 7/8 planning and 6/8 reasoning tasks
in `fixtures_train_v4`. On `fixtures_heldout_ext` it solved 1/6 in each.
The two extended runs agreed on every score. The sole planning success was
the budget selection task. Both models solved the same reasoning implication.
The ten remaining answer keys were checked independently.

| Extended misses | Difference from the v4 training examples | Practice added in fixtures_train_v5 |
| --- | --- | --- |
| Planning 1, 3, 5 | A training chain fixes three items in order. The shorter held-out chain requires interpreting “follow” separately from “immediately after”. Longer orders combine two-way adjacency, exact gaps and exclusions. | Relative order, mirrored positions, circular seating and boundary cases |
| Planning 2, 4 | A departure choice and a single technician's queue differ from comparing complete paths or waiting for the slower of two concurrent sequences. | Routing with required stops, bottleneck costs, parallel jobs and slack |
| Reasoning 1, 3, 6 | A cycle wraps around, an integer total hides a fractional unit weight, and overlapping counts include a triple intersection. The earlier balance and counting problems used whole units and separate groups. | Weekday counting, simultaneous equations, ratios and set membership counts |
| Reasoning 4, 5 | Counting true reports requires evaluating each possible outcome. Three simultaneous rewrites require preserving every symbol of the previous round. | Truth counts, conditional inference and parallel updates on sequences |

Median word counts before the common answer instruction were 61 versus 57 for
planning and 41.5 in both reasoning sets. The observed gap is consistent with
difficulty combining familiar rules in new ways. Exact scores alone cannot
separate a formatting miss from an incorrect computation. These results informed
the v6 design, so reserve fresh tasks for an independent estimate of transfer.

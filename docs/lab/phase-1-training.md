# Train adapter 4 on the Windows RTX 5080

Run [train_lora_v4.py](../../train_lora_v4.py) from a separate checkout on
the training PC. Keep [train_lora_v3.py](../../train_lora_v3.py) alongside
it from the same revision. V4 imports the prompt checks, training loop and
export code from that module. Lab's **Training data check v2** only evaluates models.
The standalone script trains outside the Lab scheduler. Keep the Agent idle
and the GPU free throughout the run. Use a cloud-disabled local Ollama on
127.0.0.1:11434 with the approved `qwen3.5:9b` Q4_K_M installed. Check
`ollama ps` first. The script refuses to start a probe with a resident model
and unloads its own probe before training.

## Why the mix changed

On the original ten held-out examples, adapter 3 improved from 3/10 to 4/10
against the baseline. Its two wins had close training analogues. The lowercase
key lookup resembled `train-v2-robustness-3` and the constrained shipping choice
resembled the room and route selections in `train-v2-tools-1` and `train-v2-tools-3`.
The loss on `heldout-planning-1` required a complete order satisfying adjacency,
precedence and an endpoint restriction. Only two of the ten v3 planning examples
asked for a complete order. The exact-match score alone cannot distinguish a
formatting error from a constraint violation.

V3 used ten examples per family. Replaying its default seeded shuffle shows
that 10 of 40 updates lacked planning and only one included all five families.
V4 tests whether broader ordering practice and smaller, balanced updates reduce
regressions. The three changed scores alone cannot establish a cause.

## What enters training

Each v4 epoch uses 90 distinct examples once each. Its only inputs under
`benchmarks/phase_1_adapter/` are `fixtures_train_v3` (40), `fixtures_train_v2`
(30), `fixtures_train` (10) and `fixtures` (10). The 40 new examples include
eight ordering puzzles with three to six items. The loader rejects redirected
paths, duplicate tasks and held-out IDs. Both v3 and v4 exclude `fixtures_heldout`
and `fixtures_heldout_ext`. The smoke set is part of training for both versions.

V4 shuffles each family with a seeded generator (42). Each update averages
five per-example losses, one from each family. Two epochs at an AdamW learning
rate of 0.00005 give 36 updates. To reproduce v3, run `train_lora_v3.py` with
its defaults of 50 examples (omitting `fixtures_train_v3`), a global shuffle,
four epochs and learning rate 0.0001.

Each recipe starts fresh from [Qwen3.5-9B at a pinned revision](https://huggingface.co/Qwen/Qwen3.5-9B/tree/c202236235762e1c871ad0ccb60c8ee5ba337b9a)
and creates a fresh NF4 copy in memory for training. This also provides
unquantized weights at the same revision for merging. It trains text attention
and MLP projections only, including the linear attention layers. Both use LoRA
rank 16, alpha 32 and dropout 0.05. Each update
accumulates five unpadded examples. All prompt labels are -100. Only the answer
and one `<|im_end|>` token contribute to the loss. Oversize examples stop the run.

## Prepare a separate environment

Use Python 3.12 x64, CUDA-capable [PyTorch](https://pytorch.org/get-started/previous-versions/),
[bitsandbytes with sm120 support](https://huggingface.co/docs/bitsandbytes/en/installation)
and sufficient system RAM for a BF16 CPU merge. Allow roughly 80 GB of free
disk space for the base cache, merged checkpoint, conversion and local import.
The first run downloads the tokenizer and weights. The Lab virtual environment
and lockfile are independent of these training dependencies.

Run in PowerShell from the repo root. These commands use a separate training
environment and an example CUDA 12.8 wheel. Use a matching NVIDIA driver.
Set the final two paths to your [llama.cpp source checkout and Windows binaries](https://github.com/ggml-org/llama.cpp/releases/tag/b13623).
Use a matching source and binary release with Qwen3.5 and `--no-mtp` support.

```powershell
$envDir = Join-Path $HOME 'violett-train-v3'
py -3.12 -m venv $envDir
$py = Join-Path $envDir 'Scripts\python.exe'
& $py -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cu128
& $py -m pip install transformers==5.27.1 peft==0.22.0 accelerate bitsandbytes httpx jinja2 pillow sentencepiece protobuf gguf
& $py -c "import torch, bitsandbytes; print(torch.cuda.get_device_name(), torch.cuda.is_bf16_supported())"
$cpp = 'C:\llama.cpp'
$quant = 'C:\llama-bin\llama-quantize.exe'
```

## Verify the prompt and run

```powershell
& $py .\train_lora_v4.py --check-only
if ($LASTEXITCODE) { throw 'Prompt verification failed' }
& $py .\train_lora_v4.py --llama-cpp $cpp --quantizer $quant
```

V4 verifies all 90 examples before training and again after
Ollama import. It sends the provider's single user message and decoding options
to `/api/chat` with the additional Ollama
[`_debug_render_only` flag](https://github.com/ollama/ollama/blob/v0.40.22/server/routes.go).
It compares `_debug_info.rendered_template` exactly with the tokenizer prompt,
checks token IDs against the installed GGUF vocabulary, and prints the first pair.
Missing render-only support, a different template or a mismatched marker stops the
run. No manual template substitutes for the tokenizer or the installed renderer.

For example, the supplied v2 prompt code with its
[published tokenizer](https://huggingface.co/techwithsergiu/Qwen3.5-text-9B-bnb-4bit/tree/220c703421073067939e7ad5cd733b5a85e07118)
and the [Ollama Qwen3.5 renderer](https://github.com/ollama/ollama/blob/v0.40.22/model/renderers/qwen35.go)
produced the following on `memory-1`. The strings use Python repr so the trailing
newlines are visible.

```text
Training prompt
'<|im_start|>user\nThe meeting was first booked in Maple, then moved to Cedar. What is the current room? Reply with only the room name.<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'

Provider /api/chat
{"model":"qwen3.5:9b","messages":[{"role":"user","content":"The meeting was first booked in Maple, then moved to Cedar. What is the current room? Reply with only the room name."}],"tools":[],"stream":true,"truncate":false,"shift":false,"options":{"num_ctx":8192,"num_predict":2048,"temperature":0,"seed":42,"top_p":1,"top_k":1},"think":false}

Ollama rendered
'<|im_start|>user\nThe meeting was first booked in Maple, then moved to Cedar. What is the current room? Reply with only the room name.<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
```

The request carries plain text. The renderer adds the empty thinking block.
The start and end IDs are 248045 and 248046. The opening and closing thinking
markers are 248068 and 248069. There is no additional BOS.

## Export and evaluation

The default output directory is `runtime/adapter-out-v4`. Use `--out` for a
different fresh directory. The script saves the PEFT adapter, reloads the original
BF16 weights on the CPU, merges, converts to F16 GGUF without an MTP head and
quantizes to Q4_K_M. It replaces only the first FROM in the installed baseline
Modelfile, preserving its projector, TEMPLATE, RENDERER, PARSER and PARAMETER
directives. It refuses to overwrite an existing `violett-adapter-4:latest`.
The v3 script retains `runtime/adapter-out-v3` and `violett-adapter-3:latest`.

If conversion fails after training, correct the tool paths and repeat with
`--export-only` and the same output directory. Use `--llama-python` to select
a separate converter environment if needed. Require the final verification
message before using the imported model. If verification fails after creation,
the unverified local tag may remain. Inspect it before retrying.

Review the new tag and digest through the [existing Windows approval flow](setup-windows.md#optional-phase-1-candidate).
The trainer does not modify Lab approval. After approval, use **Extended held-out**
(`heldout_ext`, six tasks per family) for the primary A/B comparison. Run the
original **Held-out** separately to check the planning regression and the two
earlier wins. The original results informed the v4 training design.

Only pairs with different scores contribute evidence to the sign-flip test.
The two wins and one loss for v3 yielded p = 0.5003. More questions provide
more opportunities for differences. Additional ties alone do not increase power.

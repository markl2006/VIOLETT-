# Set up the Windows RTX 5080 workstation

Do this once on the PC, then launch tests from [VIOLETT Lab on the Mac](setup-macos.md).
The [agent](../../services/lab-agent/agent.py) runs under a standard Windows account.
Keep that account signed in and the PC awake while running experiments. The Mac can
still use its [offline reader](setup-macos.md) with the PC turned off.

**Already paired?** Start with [existing pairings](#existing-pairings).
If you already run `agent.py serve` from the same approved checkout,
skip directly to [ordinary startup](#restart-recover-or-revoke).

## 1. Prepare a reviewed local copy

Use a private, local NTFS directory under a dedicated **non-administrator account**
without PRIME production data, deployment keys or repository write credentials.
Use a trusted Git installation, 64-bit Python 3.11, uv and an existing Tailscale
sign-in. Keep this checkout, its virtual environment, Windows profile and local
processes under your control. The agent runs trusted code with that account's
permissions. Its resource limits cannot isolate untrusted code. Use the same
reviewed revision as the Mac for a paired development setup. Choose one of
the following checkout paths. Stop on any error and keep the same PowerShell
window through configuration and startup. Paste each block as a unit,
including the opening `. {` and closing `}` where shown. This keeps the
checkout variables in the current session and stops the block on a failed check.

### Existing reviewed checkout, including before merge

For hardware acceptance before merge, use a dedicated checkout already pinned to
an independently reviewed and approved SHA. In ordinary PowerShell, adjust the
first path if needed and run the following. The checks leave the revision alone.
Skip the fresh clone below and continue with the interpreter check.

```powershell
. {
  $lab = Join-Path $HOME 'VIOLETT-Lab'
  $ErrorActionPreference = 'Stop'
  if ($env:UV_PROJECT_ENVIRONMENT) { throw 'Use a fresh shell without UV_PROJECT_ENVIRONMENT' }
  Set-Location -LiteralPath $lab
  $revision = Read-Host 'Full SHA of independently reviewed and approved revision'
  if ($revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Expected a full lowercase commit SHA' }
  $current = git rev-parse --verify HEAD
  if ($LASTEXITCODE -ne 0 -or $current -cne $revision) { throw 'Review the checkout revision' }
  $changes = git status --porcelain
  if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Use a clean, dedicated checkout' }
  uv sync --frozen --python 3.11
  if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
}
```

### Fresh install from main

The following first-install example uses an approved commit on `main` **after
review and merge**. Obtain its full 40-character SHA independently from the reviewed
revision. Do not enter an unreviewed PR head or automatically approve whatever is
checked out. In ordinary PowerShell, use a fresh folder. This leaves any existing
development checkout untouched.

```powershell
. {
  $ErrorActionPreference = 'Stop'
  if ($env:UV_PROJECT_ENVIRONMENT) { throw 'Use a fresh shell without UV_PROJECT_ENVIRONMENT' }
  $lab = Join-Path $HOME 'VIOLETT-Lab'
  if (Test-Path -LiteralPath $lab) { throw 'Choose an unused directory for this first install' }
  $revision = Read-Host 'Reviewed commit SHA on main'
  if ($revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Expected a full lowercase commit SHA' }
  git clone --no-checkout --single-branch --branch main https://github.com/markl2006/VIOLETT-.git $lab
  if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
  Set-Location -LiteralPath $lab
  git merge-base --is-ancestor $revision origin/main
  if ($LASTEXITCODE -ne 0) { throw 'Reviewed revision missing from main' }
  git switch --detach $revision
  if ($LASTEXITCODE -ne 0) { throw 'Checkout failed' }
  if (-not (Test-Path 'services/lab-agent/agent.py')) { throw 'Choose a reviewed revision with the Lab agent' }
  uv sync --frozen --python 3.11
  if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
}
```

Dependency setup may download locked packages. Check the local interpreter
from the prepared checkout before proceeding.

```powershell
. {
  .\.venv\Scripts\python.exe -I -c "import sys,struct; assert sys.version_info[:2]==(3,11) and struct.calcsize('P')==8"
  if ($LASTEXITCODE -ne 0) { throw 'Need Python 3.11 x64' }
}
```

The manual Agent never fetches code, installs models or changes branches.
For **Update Everything**, complete pairing first, then follow the
[Windows development manager guide](development-windows.md).
It checks the clean working tree and pinned SHA at startup
and around each run. Keep the directory unchanged during operation.

## 2. Approve the local model

Follow the [Windows hardware runbook](../windows-ollama.md#2-verify-the-test-host)
to verify the trusted, cloud-disabled Ollama server and its installed weights. Only
the IPv4 loopback listener on 11434 is supported. Verify the approved runtime version,
one NVIDIA GeForce RTX 5080 with 16 GB and a working driver. The supported profile uses
Qwen3.5 9B, Q4_K_M, thinking disabled and 8,192 tokens. The default tag below can be
replaced with `qwen3.5:9b-q4_K_M` if that is the installed, approved tag.

Use the **previously approved** SHA-256 digest. The installed tag alone cannot prove
identity. Keep the same PowerShell window for these steps. This command writes
the local checkout and model approval. It does not change the paired owner
or journal. For an existing installation, confirm the tag and digest still
match your original approval before proceeding.

```powershell
. {
  Set-Location -LiteralPath $lab -ErrorAction Stop
  if ($env:VIOLETT_OLLAMA_TOKEN) { throw 'Use a clean, token-free session' }
  $listeners = @(Get-NetTCPConnection -State Listen -LocalPort 11434)
  if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') { throw 'Check Ollama loopback binding' }
  ollama --version
  if ($LASTEXITCODE -ne 0) { throw 'Check Ollama installation' }
  nvidia-smi
  if ($LASTEXITCODE -ne 0) { throw 'Check GPU driver' }
  $tag = 'qwen3.5:9b'
  $approved = Read-Host 'Previously approved full model SHA-256'
  if ($approved -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid model digest' }
  $installed = (Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -Method Get).models
  $approvedModels = @($installed | Where-Object { $_.name -ceq $tag })
  if ($approvedModels.Count -ne 1 -or $approvedModels[0].digest -cne $approved -or $approvedModels[0].details.quantization_level -cne 'Q4_K_M') { throw 'Model mismatch' }
  $inventory = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/ps' -Method Get
  if ($null -eq $inventory.models) { throw 'Missing model inventory' }
  $loaded = @($inventory.models)
  if ($loaded.Count -gt 1 -or ($loaded.Count -eq 1 -and ($loaded[0].digest -cne $approved -or $loaded[0].context_length -ne 8192))) { throw 'Reserve Ollama for the approved profile first' }
  .\.venv\Scripts\python.exe -I services/lab-agent/agent.py configure --commit $revision --digest $approved --model $tag
  if ($LASTEXITCODE -ne 0) { throw 'Review the approval, Git status and Python version' }
}
```

### Optional Phase 1 candidate

The command above saves the baseline alone. For a managed installation, first
[upgrade the manager and Agent](development-windows.md#manager-maintenance)
to a revision that supports candidate approval. To compare an installed adapter,
stop the Agent or development manager and use the same reviewed checkout and
PowerShell session. Obtain the candidate's full SHA-256 independently before
checking the local inventory. The example uses `violett-adapter-1`, which
Ollama lists as `violett-adapter-1:latest`. Both models must support the
approved Q4_K_M profile. No model is downloaded by this command.

```powershell
. {
  $ErrorActionPreference = 'Stop'
  $candidate = 'violett-adapter-1'
  $candidateDigest = Read-Host 'Independently approved full candidate SHA-256'
  if ($candidateDigest -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid candidate digest' }
  $installed = (Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -Method Get).models
  $matching = @($installed | Where-Object { $_.name -ceq "${candidate}:latest" })
  if ($matching.Count -ne 1 -or $matching[0].digest -cne $candidateDigest -or $matching[0].details.quantization_level -cne 'Q4_K_M') { throw 'Candidate mismatch' }
  .\.venv\Scripts\python.exe -I services/lab-agent/agent.py configure --commit $revision --model $tag --digest $approved --candidate-model $candidate --candidate-digest $candidateDigest
  if ($LASTEXITCODE -ne 0) { throw 'Review both model approvals and the checkout revision' }
}
```

Restart the Agent or manager. In **Tests → Phase 1 adapter**, select the candidate
and compare both displayed digests with the approvals. The default selection still
runs A/A. Update both hosts before running the new batched protocol.
Reserve Ollama exclusively for either mode because the Agent explicitly
unloads resident models before each batch and after the run. To remove candidate approval
or roll back to a single-model Agent, repeat the baseline-only configuration
while the Agent is stopped.

### Optional family adapters for Phase 1

[Train and verify the five v10 adapters](../training-pipeline.md) first.
Use a Windows account with access to the reviewed checkout and stop the Agent
or manager. Keep a separate, approved single candidate for the primary gate.
Obtain all six candidate digests independently. Run the following block in
the same PowerShell session as the baseline configuration. It writes the
family map to a temporary UTF-8 file outside the checkout.

```powershell
. {
  $ErrorActionPreference = 'Stop'
  $single = Read-Host 'Approved primary candidate tag'
  $pin = Read-Host 'Independently approved primary candidate SHA-256'
  $map = @{}
  foreach ($family in 'memory','planning','reasoning','robustness','tools') {
    $name = "violett-adapter-v10-${family}:latest"
    $digest = Read-Host "Independently approved SHA-256 for $name"
    $map[$family] = @{ tag = $name; digest = $digest }
  }
  $file = [IO.Path]::GetTempFileName()
  try {
    [IO.File]::WriteAllText($file, ($map | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    .\.venv\Scripts\python.exe -I services/lab-agent/agent.py configure --commit $revision --model $tag --digest $approved --candidate-model $single --candidate-digest $pin --candidate-models-by-family $file
    if ($LASTEXITCODE) { throw 'Check all seven model approvals and the checkout revision' }
  } finally {
    Remove-Item -LiteralPath $file
  }
}
```

The command probes Ollama locally before replacing `approval.json`. Each
family needs its own tag and exact digest, the baseline chat template,
Q4_K_M quantization, matching advertised context and support for thinking
with 32,768 tokens. A mismatch leaves the previous approval in place.
The map is stored as `candidate_models_by_family`. Running `configure` again
without the family flag removes that map. Existing approvals without it
continue to work.

Restart the Agent, verify the family pins on the Mac and run a fresh
diagnostic. **Run All** includes the [two optional diagnostics](protocol.md#optional-mixture-of-lora-diagnostics)
when this map is present.

## 3. Enable private HTTPS

For an existing correct Serve mapping, keep it and skip this step. Proceed
to [ordinary startup](#restart-recover-or-revoke) if paired, or
[first pairing](#4-pair-once-and-verify-on-the-mac) for a new device.

Both devices must be on the same private tailnet. Restrict access to the PC's TCP
port 8844 to the owner's Mac in tailnet policy. Check for existing broader grants
and device shares. The Mac must be a user-owned, **untagged** node. The agent expects
the [Tailscale Serve identity header](https://tailscale.com/kb/1312/serve) on every
request, then separately checks the application credential. It never saves the login
header. Trust local processes on the PC because they can contact loopback directly.

Review [HTTPS certificate setup](https://tailscale.com/kb/1153/enabling-https) before
continuing. MagicDNS and HTTPS certificates must be enabled for the tailnet.
Certificate Transparency logs publicly record the PC's DNS name including the tailnet
name. Choose a non-sensitive name first. This does not grant public access to Lab.

Run these read-only checks and verify port 8844 is unused and TCP 48731 is free.
Do not overwrite an existing proxy.

```powershell
tailscale status
tailscale serve status
Get-NetTCPConnection -State Listen | Where-Object LocalPort -in 8844,48731
```

Explicitly enable just the following [Serve proxy](https://tailscale.com/kb/1242/tailscale-serve).
It persists across reboots. Review any consent screen and leave **Funnel disabled**.
Stop if the destination is public or access requires exposing a port on your LAN.
Do not change Windows Firewall, expose Ollama or forward ports on your router.

```powershell
. {
  tailscale serve --bg --https=8844 http://127.0.0.1:48731
  if ($LASTEXITCODE -ne 0) { throw 'Private Serve setup failed' }
  tailscale serve status
}
```

Confirm a tailnet-only HTTPS address ending in `.ts.net:8844` points at
`http://127.0.0.1:48731`. Keep the device name for the next step.

## 4. Pair once and verify on the Mac

Use this command for first pairing only.

```powershell
.\.venv\Scripts\python.exe -I services/lab-agent/agent.py serve --pair
```

1. Leave the window open. In **Tests** on the Mac, match **Windows device** to the
   Serve name, enter the 12-character code from the PC and click **Pair device**.
   Do not share codes, screenshots of the terminal or credentials. The code expires
   after five minutes or five attempts. If it expires before use, press Ctrl+C and
   repeat the command. Only one Mac can pair at a time.
2. Check the reported SHA, Python, driver, GPU, RAM, approved digest, Ollama version
   and model residency. The first CPU reading requires two samples. A cold model
   has no loaded context or placement yet.
3. Run **Windows compatibility** first. Examine any failed tests locally in
   `runtime\windows-tests`. Only progress counts and summary fields reach the Mac.
4. With permission for live inference, select **Hardware diagnostic** and press
   **Run Diagnostic**. Confirm the device and verified full GPU placement after
   generation, tool evidence, interruption probe and report in History. See
   [acceptance checks](testing.md). A connection alone cannot verify inference.
5. A successful latest diagnostic for this pairing, commit, model, digest and context
   unlocks **Cognitive qualification**. Start with one baseline block. Follow the
   [methodology](../qualification.md) for repeats and held-out evaluation.

## Existing pairings

**Check the launcher first.** An older PC started with `supervise.py run`
can appear connected and still decline new runs. That launcher expected a
separate handshake. When ready to switch, follow all five steps below.
Keep the old `LabSupervisor` folder intact. The manual Agent uses the same
`LabAgent` journal and needs no data import.

1. Let the last run finish and sync to **History**. Stop the idle Windows
   launcher with Ctrl+C. Keep the original Windows account, Tailscale
   node and Serve route. Only one process can own the Agent lock and
   loopback port. If you created a `shell:startup` shortcut to the old
   launcher, move just that shortcut outside the Startup folder so the
   old process stays stopped at the next login.
2. Back up the **whole** stopped `%LOCALAPPDATA%\VIOLETT\LabAgent`
   directory privately, including `approval.json`, `journal.sqlite3` and
   any sidecars. Keep the existing files in place. The journal contains
   the pairing verifier, owner ID, runs and events. Keep the original
   checkout, model tag and independently approved digest available.
3. For a different commit or a switch from the old launcher,
   [prepare a separate checkout](#1-prepare-a-reviewed-local-copy)
   and repeat [local approval](#2-approve-the-local-model) for that full SHA,
   keeping the original model identity. The old launcher selected its own
   revision, so the manual approval may refer to a different checkout.
   Choose an unused folder if the example path is already taken.
4. Check `tailscale serve status` for the existing private route from 8844
   to `http://127.0.0.1:48731`. Use ordinary `serve` below. Do not use
   `serve --pair`, `revoke` or **Forget device** during a rebuild.
5. Confirm the reviewed SHA, previous pairing and approved model on the
   [rebuilt Mac](setup-macos.md#existing-installations). Reopen a known
   experiment, then run **Windows compatibility**. A diagnostic from a
   different revision cannot qualify this checkout. With permission for
   live inference, run a fresh diagnostic before qualification or the
   [standardized smoke presets](../development/PHASE_D_COMPLETION_REPORT.md#physical-acceptance-still-required).

## Restart, recover or revoke

After pairing, use the following for ordinary startup. The command uses the
checkout selected in step 1. In a fresh PowerShell window, enter the absolute
path to that same checkout if prompted. To run it at login, optionally
create a shortcut in the current user's `shell:startup` folder. Set its target to the
full path of this virtual environment's `python.exe` followed by
`-I services/lab-agent/agent.py serve`. Set **Start in** to the checkout's absolute
path. Leave elevation off. The agent never creates a startup entry itself.

```powershell
. {
  if (-not $lab) { $lab = Read-Host 'Full path to the approved Lab checkout' }
  Set-Location -LiteralPath $lab -ErrorAction Stop
  .\.venv\Scripts\python.exe -I services/lab-agent/agent.py serve
}
```

- Losing the Mac connection leaves the Windows job running. Lab catches up on
  reconnect. Cancel from the Mac and wait for a terminal state before shutting
  down with Ctrl+C. A hard agent restart marks unfinished work interrupted. It
  preserves committed events and never restarts the benchmark automatically.
- A Windows Job Object limits benchmark descendants to 32 processes and 4 GiB
  combined committed memory. Deadlines are 15 minutes for diagnostics, 30 minutes
  for compatibility, 90 minutes for each standardized smoke preset and four
  hours for qualification. Ollama runs separately and
  may need time to release GPU work after cancellation. Watch the device readings.
- For `checkout_changed`, inspect `git status` and the revision locally. Preserve
  local work. For a newly approved revision, stop the agent, prepare a reviewed
  checkout, repeat configuration, restart with `serve` and rerun the diagnostic.
  For `gpu_unavailable`, use the [NVML checks](../windows-nvml.md). For a digest
  mismatch, stop and verify the installation against the independent approval.
- The approval, token verifier and private journal live under
  `%LOCALAPPDATA%\VIOLETT\LabAgent`. Keep the Windows profile, disk and backups
  private. Artifacts persist until you remove them locally. No raw bearer token
  is stored on Windows. **Forget device** on the Mac removes the Keychain entry
  only. To invalidate that credential, stop the agent and run the command below
  under the original Windows account. A new pairing cannot access the old pairing's
  Windows records. Existing Mac archives remain accessible.

```powershell
.\.venv\Scripts\python.exe -I services/lab-agent/agent.py revoke
```

To pair again use `serve --pair` and repeat step 4. To retire the agent, also remove
any startup shortcut and disable only Lab's proxy. Verify other services are intact.

```powershell
tailscale serve --bg --https=8844 off
tailscale serve status
```

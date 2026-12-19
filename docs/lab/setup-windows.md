# Set up the Windows RTX 5080 workstation

The Mac-only button leaves Windows unchanged. For [Update Everything](private-updates.md)
and managed Windows
updates, complete pairing once and then use the [supervisor installation
and recovery guide](windows-agent-updates.md). Existing paired users can go
directly to that guide. Only one Windows launcher may run.

Do this once on the PC, then launch tests from [VIOLETT Lab on the Mac](setup-macos.md).
The [agent](../../services/lab-agent/agent.py) runs under a standard Windows account.
Keep that account signed in and the PC awake while running experiments. The Mac can
still use its [offline reader](setup-macos.md) with the PC turned off.

## 1. Prepare a reviewed local copy

Use a private, local NTFS directory under a dedicated **non-administrator account**
without PRIME production data, deployment keys or repository write credentials.
Use a trusted Git installation, 64-bit Python 3.11, uv and an existing Tailscale
sign-in. Keep this checkout, its virtual environment, Windows profile and local
processes under your control. The agent runs trusted code with that account's
permissions. Its resource limits cannot isolate untrusted code.

### Existing reviewed checkout, including before merge

For hardware acceptance before merge, use a dedicated checkout already pinned to
an independently reviewed and approved SHA. In ordinary PowerShell, adjust the
first path if needed and run the following. The checks leave the revision alone.
Continue at step 2 when they pass.

```powershell
$lab = Join-Path $HOME 'VIOLETT-Lab'
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $lab
$revision = Read-Host 'Full SHA of independently reviewed and approved revision'
if ($revision -cnotmatch '^[0-9a-f]{40}$') { throw 'Expected a full lowercase commit SHA' }
$current = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0 -or $current -cne $revision) { throw 'Review the checkout revision' }
$changes = git status --porcelain
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Use a clean, dedicated checkout' }
uv sync --frozen --python 3.11
if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
```

### Fresh install from main

The following first-install example uses an approved commit on `main` **after
review and merge**. Obtain its full 40-character SHA independently from the reviewed
revision. Do not enter an unreviewed PR head or automatically approve whatever is
checked out. In ordinary PowerShell, use a fresh folder. This leaves any existing
development checkout untouched.

```powershell
$ErrorActionPreference = 'Stop'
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
```

Dependency setup may download locked packages. The agent never fetches code, installs
models or changes branches. It checks the clean working tree and pinned SHA at startup
and around each run. Keep the directory unchanged during operation.

## 2. Approve the local model

Follow the [Windows hardware runbook](../windows-ollama.md#2-verify-the-test-host)
to verify the trusted, cloud-disabled Ollama server and its installed weights. Only
the IPv4 loopback listener on 11434 is supported. Verify the approved runtime version,
one NVIDIA GeForce RTX 5080 with 16 GB and a working driver. The supported profile uses
Qwen3.5 9B, Q4_K_M, thinking disabled and 8,192 tokens. The default tag below can be
replaced with `qwen3.5:9b-q4_K_M` if that is the installed, approved tag.

Use the **previously approved** SHA-256 digest. The installed tag alone cannot prove
identity. Keep the same PowerShell window for these steps.

```powershell
if ($env:VIOLETT_OLLAMA_TOKEN) { throw 'Use a clean, token-free session' }
$listeners = @(Get-NetTCPConnection -State Listen -LocalPort 11434)
if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') { throw 'Check Ollama loopback binding' }
ollama --version
nvidia-smi
$approved = Read-Host 'Previously approved full model SHA-256'
if ($approved -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid model digest' }
.\.venv\Scripts\python.exe -I services/lab-agent/agent.py configure --commit $revision --digest $approved --model qwen3.5:9b
if ($LASTEXITCODE -ne 0) { throw 'Review the approval, Git status and Python version' }
```

## 3. Enable private HTTPS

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
tailscale serve --bg --https=8844 http://127.0.0.1:48731
if ($LASTEXITCODE -ne 0) { throw 'Private Serve setup failed' }
tailscale serve status
```

Confirm a tailnet-only HTTPS address ending in `.ts.net:8844` points at
`http://127.0.0.1:48731`. Keep the device name for the next step.

## 4. Pair once and verify on the Mac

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

## Updating a paired Phase B agent

1. Wait for the Mac to save the last result. Stop the idle agent with Ctrl+C.
   Keep the same standard Windows account and private LabAgent directory.
2. Prepare a clean checkout at the independently reviewed B.1 SHA. Use the
   [existing checkout checks](#existing-reviewed-checkout-including-before-merge)
   and [configure](#2-approve-the-local-model) with that SHA and the previously
   approved model tag and digest. The previous revision's diagnostic cannot
   qualify this revision.
3. Check `tailscale serve status` and keep the existing private proxy. Start
   with the ordinary `serve` command below. Leave the pairing and journal intact.
4. Verify the revision and model on the rebuilt Mac app. Run a fresh diagnostic,
   then the [B.1 acceptance checks](testing.md#real-mac-and-rtx-5080-acceptance).
   The new agent records completed schedules even when individual turns fail.
   Older journal records keep their original terminal event.

## Restart, recover or revoke

After pairing, use the following for ordinary startup. To run it at login, optionally
create a shortcut in the current user's `shell:startup` folder. Set its target to the
full path of this virtual environment's `python.exe` followed by
`-I services/lab-agent/agent.py serve`. Set **Start in** to the checkout's absolute
path. Leave elevation off. The agent never creates a startup entry itself.

```powershell
Set-Location -LiteralPath (Join-Path $HOME 'VIOLETT-Lab')
.\.venv\Scripts\python.exe -I services/lab-agent/agent.py serve
```

- Losing the Mac connection leaves the Windows job running. Lab catches up on
  reconnect. Cancel from the Mac and wait for a terminal state before shutting
  down with Ctrl+C. A hard agent restart marks unfinished work interrupted. It
  preserves committed events and never restarts the benchmark automatically.
- A Windows Job Object limits benchmark descendants to 32 processes and 4 GiB
  combined committed memory. Deadlines are 15 minutes for diagnostics, 30 minutes
  for compatibility and four hours for qualification. Ollama runs separately and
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

# Run VIOLETT Prime on Windows

Use **VIOLETT Host Manager** on the Desktop or double-click [VIOLETT Host Manager.cmd](../../../VIOLETT%20Host%20Manager.cmd) in the repository. Choose **Open Prime** for the browser or **Status** for the task and backend state. Closing the manager or browser leaves the host running.

Windows Task Scheduler starts the host under the installing user at Windows sign-in. A locked screen is fine. Windows must be awake and the user must be signed in. This installation uses the interactive GPU, profile, and vault available to that user. Administrator privileges and unattended hosting before sign-in were unavailable during commissioning. The manager wrapper selects Windows PowerShell's `RemoteSigned` policy for its own invocation. Windows and account policy settings are retained.

The Windows PC is the local trust boundary. A person or program with loopback access on this PC can create a local Prime session. Use this setup on a PC whose local users and software you trust.

## Install or restore the host

Run from the VIOLETT repository in a PowerShell window under the Windows account that owns Prime. Installation uses the existing repository as its working directory. Keep it at the installed path and retain its existing `.env`, models, and state. The new web conversation and device session databases live under `%LOCALAPPDATA%\Violett\PrimeHost\data` in the owner's Windows profile. Use [Back up browser conversations](#back-up-browser-conversations) for a conversation-only snapshot.

```powershell
& '.\VIOLETT Host Manager.cmd' Install -StartAfterInstall
```

The default executable is `%LOCALAPPDATA%\Violett\PrimeHost\runtime\python.exe`. The installed Windows task starts `pythonw.exe` from that same directory. If rebuilding on a machine without this runtime, point `-PythonPath` at an installed standalone Python with the existing Prime dependencies, including CUDA-enabled `llama_cpp` and the local ASR/TTS stack. The runtime needs both `python.exe` and `pythonw.exe`. For a portable runtime where a complete compatible Python tree already exists, `-SeedPython` copies that prepared interpreter and dependencies into the Prime-owned runtime folder as part of installation. Use a local software installation as its source. `Install` without `-StartAfterInstall` registers the task paused until the first `Start`.

```powershell
& '.\VIOLETT Host Manager.cmd' Install -PythonPath 'C:\Path\To\Prepared\Python\python.exe' -StartAfterInstall
# Or stage a prepared local interpreter once, then start it as a separate host.
& '.\VIOLETT Host Manager.cmd' Install -SeedPython 'C:\Path\To\Prepared\Python\python.exe' -StartAfterInstall
```

The installer writes the machine-specific configuration under `%LOCALAPPDATA%\Violett\PrimeHost`. See [host.config.example.json](../../../tools/prime_host/host.config.example.json). Prime binds to `127.0.0.1:8765` by default. The loopback URL opens on the Windows PC. See [CONNECT_MAC.md](CONNECT_MAC.md) for app authentication and access through private Tailscale Serve HTTPS.

The installer uses the task name **VIOLETT Prime Host**. Use this task for daily Prime hosting. The earlier **VIOLETT Prime Uptime** task monitors port 8766. The old prototype daemon launches the original combined hub, including its experimental startup path. The Prime supervisor waits when either legacy Prime port is already in use, so resolve any competing listener before starting the new host.

## Daily controls

```powershell
& '.\VIOLETT Host Manager.cmd' Status
& '.\VIOLETT Host Manager.cmd' Start
& '.\VIOLETT Host Manager.cmd' Stop
& '.\VIOLETT Host Manager.cmd' Restart
& '.\VIOLETT Host Manager.cmd' Open
& '.\VIOLETT Host Manager.cmd' Logs
```

`Start` enables the task and submits startup to Windows Task Scheduler. Check `Status` for liveness, model warmup, inference availability, memory, voice, and GPU. `Stop` pauses automatic recovery and startup, including after sign-in, until the next `Start`. If the manager closes during shutdown, `Status` can show `shutdown_pending` and `Start` finishes the interrupted stop before relaunching. Use **Restart** after installing reviewed code changes so the process loads them. The remote configuration command pauses an enabled host before applying its settings and resumes it if no stop was pending.

**View Logs** opens `%LOCALAPPDATA%\Violett\PrimeHost`. `host.log` records startup, process IDs, probe failures, exit codes, and retries. `prime-server.log` records sanitized application readiness and failures. Both use UTC timestamps and rotate at 1 MiB with four prior files. `status.json` gives the latest supervisor state transition and may reflect the last run when the task is idle. Consult the task state and live probe together. Child console output is discarded because native and legacy logs can include private application data. In Task Scheduler, use the named task's **Last Run Result** and **History** if host logs end before liveness. History can also be inspected in Event Viewer under **Applications and Services Logs > Microsoft > Windows > TaskScheduler > Operational** if enabled on the machine.

The supervisor retries a failed child after 2 seconds and doubles the delay up to 60 seconds. Three consecutive failed probes after liveness trigger recovery. The first startup gets up to 90 seconds for liveness, while model warmup is tracked independently by readiness. Explicit stop gives the child up to 40 seconds for graceful shutdown before terminating the owned process. While enabled, a one-minute Windows Task Scheduler trigger restarts a failed supervisor and skips execution when an instance is already running. A Windows job object contains the server and its child processes so a terminated supervisor cannot leave an unmonitored server consuming the GPU. [Windows Task Scheduler trigger documentation](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtasktrigger?view=windowsserver2025-ps)

For a transient model, memory, or speech initialization error, Prime retries the failed component up to three times after the first attempt, using waits of 2, 6, and 15 seconds. Status stays accurate for components that warmed successfully. A persistent failure appears in readiness and in `prime-server.log`.

### Pause Prime’s GPU

Select **Pause GPU** in the header of the signed-in Windows Prime page. Prime stops active generation, waits for any native transcription to finish, and unloads the GPU models. The page stays online with chat history and CPU speech replay available.

The paused setting survives a host restart. Select **Resume GPU** to warm Qwen and Whisper again. If the page shows **Retry GPU pause**, repeat the pause or use **Restart** in Host Manager. A restart honors the saved paused setting.

When no conversation is active, the commissioning check can repeat an actual child-process crash and graceful stop/start. `-ExerciseSupervisorCrash` also tests a supervisor failure and the Task Scheduler recovery path. The check leaves Prime running after success.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\tools\prime_host\verify_lifecycle.ps1 -ExerciseSupervisorCrash
```

To check manager behavior during interrupted stops and recovery without operating the installed task, run the isolated state regression in Windows PowerShell.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\tests\test_prime_host_manager.ps1
```

## Cold-boot and sleep acceptance

1. At your next planned reboot, sign in to Windows as the Prime owner. Open `http://127.0.0.1:8765/` and confirm **Status** shows a new supervisor process and inference readiness. Send a short prompt and confirm the answer streams.
2. Close Host Manager and the browser, lock Windows, then open the previously configured private URL from the Mac. Confirm the answer streams, then unlock Windows and confirm the same conversation appears there.
3. When the PC sleeps or hibernates, wait for the machine to wake and check **Status** again. The host and Mac access depend on the PC staying awake. At commissioning, the PC's Balanced plan set sleep after 15 minutes on AC power or 10 minutes on battery, with automatic hibernation disabled. Inspect current policy with `powercfg /query SCHEME_CURRENT SUB_SLEEP`. Choose any always-on power changes in Windows Settings yourself if you want this PC always reachable.

## Back up browser conversations

From the repository in the Prime owner's shell, take an online SQLite snapshot while Prime is running. The tool writes a new timestamped directory under `%LOCALAPPDATA%\Violett\PrimeHost\backups` and prints the file path, integrity result, and record counts. If the host uses a customized data directory, pass `--state-dir` followed by its path to `backup`.

```powershell
$primePython = Join-Path $env:LOCALAPPDATA 'Violett\PrimeHost\runtime\python.exe'
$backup = & $primePython -B -m tools.prime_host.conversations backup | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Conversation backup failed.' }
$staged = & $primePython -B -m tools.prime_host.conversations verify-restore $backup.file | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Offline restore validation failed.' }
$backup, $staged | Format-Table file, quick_check, conversations, turns
```

The restore check uses a fresh directory under `%LOCALAPPDATA%\Violett\PrimeHost\restore-checks`, applies Prime's existing recovery for interrupted turns, and repeats SQLite integrity and foreign-key checks. Both operations handle only `conversations.sqlite3`. The files contain private chat content and belong in owner-only storage.

For an intentional production restore, use a maintenance window. Rehearse the desired snapshot, take a fresh backup of the current history, and stop Prime. Move the existing `conversations.sqlite3` and any files named `conversations.sqlite3-wal` or `conversations.sqlite3-shm` to a fresh private rollback folder before copying the verified staged `conversations.sqlite3` to the existing data directory. Start Prime and confirm the expected history. Keep rollback copies until you have verified the restore.

## Remove or roll back

Stop the Prime-specific Tailscale proxy using [CONNECT_MAC.md](CONNECT_MAC.md) before removing the host if remote access was commissioned. In the Prime owner's shell, run:

```powershell
& '.\VIOLETT Host Manager.cmd' Uninstall
& '.\VIOLETT Host Manager.cmd' Status
```

Uninstall requests graceful shutdown, unregisters the Prime startup task, and removes its Desktop shortcut. The checked-out code, Python runtime, host configuration, logs, and conversation data remain available. `Install` restores the task and shortcut from the same repository path. If replacing runtime files or reverting code later, stop Prime first, preserve its data directory and approved credential storage, then reinstall or restart it. Leave the earlier uptime and experimental tasks unchanged.

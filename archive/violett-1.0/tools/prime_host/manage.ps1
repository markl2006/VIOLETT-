[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('Install', 'Uninstall', 'Start', 'Stop', 'Restart', 'Status', 'Open', 'Logs', 'ConfigureRemote', 'DisableRemote', 'CopyRemoteUrl', 'Menu')]
    [string]$Action = 'Menu',
    [ValidateRange(1024, 65535)][int]$Port = 8765,
    [string]$PythonPath,
    [string]$SeedPython,
    [string]$Origin,
    [string]$Login,
    [switch]$StartAfterInstall
)

$ErrorActionPreference = 'Stop'
$hostDirectory = Join-Path $env:LOCALAPPDATA 'Violett\PrimeHost'
$configPath = Join-Path $hostDirectory 'config.json'
$statusPath = Join-Path $hostDirectory 'status.json'
$stopPath = Join-Path $hostDirectory 'stop.request'
$hostLockPath = Join-Path $hostDirectory 'host.lock'
$taskName = 'VIOLETT Prime Host'
$repository = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$supervisorPath = Join-Path $PSScriptRoot 'host.py'
$managerPath = Join-Path $repository 'VIOLETT Host Manager.cmd'
$shortcutPath = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'VIOLETT Host Manager.lnk'
Add-Type -AssemblyName System.Net.Http

function Get-PrimeTask {
    Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
}

function Get-PrimeConfig {
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
        throw 'Prime Host is not configured. Run manage.ps1 Install.'
    }
    Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
}

function Save-PrimeConfig($Configuration) {
    $temporary = Join-Path $hostDirectory ([IO.Path]::GetRandomFileName())
    try {
        $json = ConvertTo-Json -InputObject $Configuration -Depth 4
        [IO.File]::WriteAllText($temporary, $json + "`n", [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($configPath)) {
            [IO.File]::Replace($temporary, $configPath, [NullString]::Value)
        } else {
            [IO.File]::Move($temporary, $configPath)
        }
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Initialize-PrimeRuntime([string]$Seed) {
    $seedExecutable = Get-Item -LiteralPath $Seed
    $runtimeDirectory = Join-Path $hostDirectory 'runtime'
    if ((Test-Path -LiteralPath $runtimeDirectory) -or $seedExecutable.Name -ine 'python.exe') {
        throw 'SeedPython must point to python.exe in a redistributable runtime tree, and runtime must not already exist.'
    }
    if (-not (Test-Path -LiteralPath (Join-Path $seedExecutable.DirectoryName 'Lib\site-packages') -PathType Container)) {
        throw 'SeedPython needs a complete installed runtime rather than a launcher or virtual-environment shim.'
    }
    New-Item -ItemType Directory -Path $runtimeDirectory | Out-Null
    & robocopy.exe $seedExecutable.DirectoryName $runtimeDirectory /E /XJ /R:1 /W:1 /MT:12 /NP /NFL /NDL /NJH /NJS `
        /XD __pycache__ .cache /XF .env '*.key' '*.pem' '*.pfx' '*.p12' '*.kdbx' '*.log' | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "Python runtime copy failed with Robocopy status $LASTEXITCODE." }
    # Package-distributed CA trust bundles are public dependencies, not user credentials.
    foreach ($packageBundle in @('botocore\cacert.pem', 'certifi\cacert.pem', 'pip\_vendor\certifi\cacert.pem')) {
        $relative = Join-Path 'Lib\site-packages' $packageBundle
        $bundle = Join-Path $seedExecutable.DirectoryName $relative
        if (Test-Path -LiteralPath $bundle -PathType Leaf) {
            Copy-Item -LiteralPath $bundle -Destination (Join-Path $runtimeDirectory $relative)
        }
    }
    $rejectedPublicCAs = 'Lib\codex-rejected-cas.pem'
    $rejectedPublicCAsSource = Join-Path $seedExecutable.DirectoryName $rejectedPublicCAs
    if (Test-Path -LiteralPath $rejectedPublicCAsSource -PathType Leaf) {
        Copy-Item -LiteralPath $rejectedPublicCAsSource -Destination (Join-Path $runtimeDirectory $rejectedPublicCAs)
    }
}

function Find-PrimeRuntime {
    if (-not $PythonPath) { $candidate = Join-Path $hostDirectory 'runtime\python.exe' }
    else { $candidate = $PythonPath }
    $executable = Get-Item -LiteralPath $candidate -ErrorAction SilentlyContinue
    if (-not $executable -or $executable.Name -ine 'python.exe') {
        throw 'Use Install -SeedPython <complete Python tree launcher> or Install -PythonPath <absolute independent python.exe>.'
    }
    if ($executable.FullName -match '(?i)codex-runtimes|WindowsApps') {
        throw 'Use SeedPython to provision a stable private runtime, or point PythonPath at a regular standalone Python installation.'
    }
    $windowless = Join-Path $executable.DirectoryName 'pythonw.exe'
    if (-not (Test-Path -LiteralPath $windowless -PathType Leaf)) { throw 'This runtime needs pythonw.exe alongside python.exe.' }
    & $executable.FullName -I -c 'import ssl, fastapi, uvicorn, dotenv, numpy, torch, llama_cpp, faster_whisper, soundfile; ssl.create_default_context()' | Out-Host
    if ($LASTEXITCODE) { throw 'The selected Python runtime failed Prime dependency validation.' }
    Write-Host 'Prime Python dependencies and TLS trust are available.'
    [pscustomobject]@{ Console = $executable.FullName; Windowless = $windowless }
}

function Test-OwnedShortcut {
    if (-not (Test-Path -LiteralPath $shortcutPath -PathType Leaf)) { return $false }
    $shell = New-Object -ComObject WScript.Shell
    $shell.CreateShortcut($shortcutPath).TargetPath -ieq $managerPath
}

function Install-Prime {
    if (Get-PrimeTask) { throw 'The VIOLETT Prime Host task is already registered. Use Status or Uninstall first.' }
    if ($SeedPython -and $PythonPath) { throw 'Specify SeedPython or PythonPath.' }
    New-Item -ItemType Directory -Path $hostDirectory -Force | Out-Null
    if ($SeedPython) { Initialize-PrimeRuntime $SeedPython }
    $runtime = Find-PrimeRuntime
    $config = [ordered]@{ port = $Port; python = $runtime.Console; remote_origin = ''; remote_login = '' }
    if (Test-Path -LiteralPath $configPath -PathType Leaf) {
        $previous = Get-PrimeConfig
        $config.remote_origin = [string]$previous.remote_origin
        $config.remote_login = [string]$previous.remote_login
    }
    Save-PrimeConfig $config

    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $taskAction = New-ScheduledTaskAction -Execute $runtime.Windowless -Argument ('"{0}" "{1}"' -f $supervisorPath, $configPath) -WorkingDirectory $repository
    $signIn = New-ScheduledTaskTrigger -AtLogOn -User $owner
    $recovery = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $recovery.Repetition.StopAtDurationEnd = $false
    $principal = New-ScheduledTaskPrincipal -UserId $owner -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -Disable
    Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $taskAction -Trigger @($signIn, $recovery) -Principal $principal `
        -Settings $settings -Description 'Hosts Windows Prime in the owner session, with sign-in startup and one-minute crash recovery when enabled.' | Out-Null

    try {
        if (-not (Test-Path -LiteralPath $shortcutPath -PathType Leaf) -or (Test-OwnedShortcut)) {
            $shell = New-Object -ComObject WScript.Shell
            $shortcut = $shell.CreateShortcut($shortcutPath)
            $shortcut.TargetPath = $managerPath
            $shortcut.WorkingDirectory = $repository
            $shortcut.Description = 'Open, start, stop, restart, or inspect VIOLETT Prime Host'
            $shortcut.Save()
        } else { Write-Warning 'A different desktop shortcut already uses the VIOLETT Host Manager name.' }
    } catch { Write-Warning 'The task was registered. Open VIOLETT Host Manager.cmd from the repository.' }

    Write-Host 'VIOLETT Prime Host is registered. Start enables sign-in startup and automatic recovery.'
    if ($StartAfterInstall) { Start-Prime }
}

function Get-PrimeSnapshot {
    if (Test-Path -LiteralPath $statusPath -PathType Leaf) {
        try { Get-Content -LiteralPath $statusPath -Raw | ConvertFrom-Json }
        catch { return $null }
    }
}

function Get-LocalHealth([int]$LocalPort, [string]$Check) {
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $handler.AllowAutoRedirect = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(2)
    $client.MaxResponseContentBufferSize = 65536
    try {
        $response = $client.GetAsync("http://127.0.0.1:$LocalPort/health/$Check").GetAwaiter().GetResult()
        try {
            if ($response.IsSuccessStatusCode -or ($Check -eq 'ready' -and [int]$response.StatusCode -eq 503)) {
                $response.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
            }
        } finally { $response.Dispose() }
    } catch { return $null }
    finally { $client.Dispose() }
}

function Test-PrimeSupervisorIdle {
    if (-not [IO.File]::Exists($hostLockPath)) { return $true }
    $stream = $null
    try {
        # The Python supervisor owns this same Windows byte-range lock.
        $stream = [IO.File]::Open($hostLockPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::ReadWrite)
        $stream.Lock(0, 1)
        return $true
    } catch [IO.IOException] { return $false }
    finally { if ($stream) { $stream.Dispose() } }
}

function Start-Prime {
    $task = Get-PrimeTask
    if (-not $task) { throw 'Prime Host is not installed.' }
    if ([IO.File]::Exists($stopPath) -and ($task.State -ne 'Disabled' -or -not (Test-PrimeSupervisorIdle))) {
        # A previous manager may have exited after requesting shutdown.
        Stop-Prime
        $task = Get-PrimeTask
    }
    if ($task.State -notin 'Running', 'Queued') {
        [IO.File]::Delete($stopPath)
        if ($task.State -eq 'Disabled') {
            Enable-ScheduledTask -InputObject $task | Out-Null
            $task = Get-PrimeTask
        }
        Start-ScheduledTask -InputObject $task
        Write-Host 'Prime startup requested. Use Status for liveness and readiness.'
    } else {
        Write-Host 'Prime Host is already scheduled or running. Use Status for liveness and readiness.'
    }
}

function Stop-Prime {
    $task = Get-PrimeTask
    if (-not $task) {
        Write-Host 'Prime Host is stopped.'
        return
    }
    [IO.File]::WriteAllText($stopPath, "stop`n")
    $wait = [Diagnostics.Stopwatch]::StartNew()
    do {
        $task = Get-PrimeTask
        if (-not $task -or $task.State -notin 'Running', 'Queued') {
            if ($task -and $task.State -ne 'Disabled') { Disable-ScheduledTask -InputObject $task | Out-Null }
            # A scheduler trigger already accepted before Disable must still see the stop request.
            if (Test-PrimeSupervisorIdle) {
                Write-Host 'Prime Host stopped. Startup and recovery are paused until Start.'
                return
            }
        }
        Start-Sleep -Milliseconds 250
    } while ($wait.Elapsed.TotalSeconds -lt 55)
    throw 'Prime Host did not report a completed stop. Check Status and logs before restarting it.'
}

function Show-PrimeStatus {
    $task = Get-PrimeTask
    if (-not $task) { '{"task":"unregistered"}'; return }
    $configuration = Get-PrimeConfig
    $snapshot = Get-PrimeSnapshot
    $liveness = $null
    $readiness = $null
    if ($task.State -eq 'Running') {
        $liveness = Get-LocalHealth $configuration.port 'live'
        if ($liveness -and $snapshot.run_id -and $liveness.run_id -ceq $snapshot.run_id) {
            $readiness = Get-LocalHealth $configuration.port 'ready'
        } else { $liveness = $null }
    }
    $taskInfo = Get-ScheduledTaskInfo -InputObject $task
    [ordered]@{
        task = [string]$task.State
        scheduler_result = ('0x{0:X8}' -f $taskInfo.LastTaskResult)
        startup = 'current-user-sign-in'
        recovery_interval_seconds = 60
        local_url = "http://127.0.0.1:$($configuration.port)/"
        remote_origin = $configuration.remote_origin
        host = $snapshot
        live = [bool]$liveness
        shutdown_pending = ($task.State -ne 'Disabled' -and [IO.File]::Exists($stopPath))
        readiness = $readiness
    } | ConvertTo-Json -Depth 8
}

function Set-PrimeRemote([bool]$Enable) {
    $task = Get-PrimeTask
    if (-not $task) { throw 'Prime Host is not installed.' }
    $configuration = Get-PrimeConfig
    $priorOrigin = [string]$configuration.remote_origin
    $priorLogin = [string]$configuration.remote_login
    if ($Enable) {
        if ($Origin -notmatch '^https://[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net/?$' -or $Login -notmatch '^[^\s\x00-\x1f]{1,254}$') {
            throw 'Use ConfigureRemote -Origin https://your-pc.your-tailnet.ts.net -Login <Tailscale login>.'
        }
        $configuration.remote_origin = $Origin.TrimEnd('/').ToLowerInvariant()
        $configuration.remote_login = $Login
    } else {
        $configuration.remote_origin = ''
        $configuration.remote_login = ''
    }
    if ($priorOrigin -ceq $configuration.remote_origin -and $priorLogin -ceq $configuration.remote_login) {
        Write-Host 'The requested remote access configuration is already in effect.'
        return
    }
    $enabled = $task.State -ne 'Disabled'
    $resume = $enabled -and (-not [IO.File]::Exists($stopPath))
    if ($enabled) { Stop-Prime }
    Save-PrimeConfig $configuration
    if ($resume) { Start-Prime }
}

function Remove-Prime {
    Stop-Prime
    if (Get-PrimeTask) { Unregister-ScheduledTask -TaskName $taskName -TaskPath '\' -Confirm:$false }
    if (Test-OwnedShortcut) { Remove-Item -LiteralPath $shortcutPath }
    Write-Host 'Prime Host was unregistered. Its configuration, logs, runtime, and conversation data are retained.'
}

function Copy-PrimeUrl {
    $configuration = Get-PrimeConfig
    if (-not $configuration.remote_origin) { throw 'No private Tailscale URL is configured.' }
    Set-Clipboard -Value $configuration.remote_origin
    Write-Host $configuration.remote_origin
}

function Show-PrimeMenu {
    Write-Host 'VIOLETT Host Manager'
    Show-PrimeStatus
    do {
        Write-Host "`n[S]tatus  [O]pen Prime  St[a]rt  Sto[p]  [R]estart  [L]ogs  [C]opy remote URL  [Q]uit"
        $selection = Read-Host 'Choose an action'
        try {
            switch ($selection) {
                's' { Show-PrimeStatus }
                'o' { Invoke-PrimeAction 'Open' }
                'a' { Invoke-PrimeAction 'Start' }
                'p' { Invoke-PrimeAction 'Stop' }
                'r' { Invoke-PrimeAction 'Restart' }
                'l' { Invoke-PrimeAction 'Logs' }
                'c' { Copy-PrimeUrl }
            }
        } catch { Write-Host $_.Exception.Message -ForegroundColor Yellow }
    } while ($selection -ne 'q')
}

function Invoke-PrimeAction([string]$Operation) {
    $mutex = $null
    try {
        if ($Operation -in 'Install', 'Uninstall', 'Start', 'Stop', 'Restart', 'ConfigureRemote', 'DisableRemote') {
            $mutex = [Threading.Mutex]::new($false, 'Local\VIOLETTPrimeHostManager')
            try { $held = $mutex.WaitOne(0) }
            catch [Threading.AbandonedMutexException] { $held = $true }
            if (-not $held) { throw 'Another Host Manager command is running.' }
        }
        switch ($Operation) {
            'Install' { Install-Prime }
            'Uninstall' { Remove-Prime }
            'Start' { Start-Prime }
            'Stop' { Stop-Prime }
            'Restart' { Stop-Prime; Start-Prime }
            'Status' { Show-PrimeStatus }
            'Open' { $configuration = Get-PrimeConfig; Start-Process "http://127.0.0.1:$($configuration.port)/" }
            'Logs' { Invoke-Item -LiteralPath $hostDirectory }
            'ConfigureRemote' { Set-PrimeRemote $true }
            'DisableRemote' { Set-PrimeRemote $false }
            'CopyRemoteUrl' { Copy-PrimeUrl }
            'Menu' { Show-PrimeMenu }
        }
    } finally {
        if ($mutex) {
            if ($held) { $mutex.ReleaseMutex() }
            $mutex.Dispose()
        }
    }
}

Invoke-PrimeAction $Action

[CmdletBinding()]
param(
    [switch]$ExerciseSupervisorCrash,
    [ValidateRange(0, 30)][int]$HoldStoppedSeconds = 0
)

$ErrorActionPreference = 'Stop'
$manager = Join-Path $PSScriptRoot 'manage.ps1'
$directory = Join-Path $env:LOCALAPPDATA 'Violett\PrimeHost'
$configuration = Get-Content -Raw -LiteralPath (Join-Path $directory 'config.json') | ConvertFrom-Json
$snapshot = Join-Path $directory 'status.json'
$hostLog = Join-Path $directory 'host.log'
$base = "http://127.0.0.1:$($configuration.port)"
$pythonw = Join-Path (Split-Path $configuration.python) 'pythonw.exe'

function Measure-Ready($OldRun, [Diagnostics.Stopwatch]$Watch, [int]$Timeout = 100) {
    $liveMs = $null
    do {
        try {
            $identity = Get-Content -Raw -LiteralPath $snapshot | ConvertFrom-Json
            $live = Invoke-RestMethod -Uri "$base/health/live" -TimeoutSec 2
            if ($live.run_id -and $identity.run_id -ceq $live.run_id -and $live.run_id -cne $OldRun) {
                if ($null -eq $liveMs) { $liveMs = $Watch.ElapsedMilliseconds }
                $readiness = Invoke-RestMethod -Uri "$base/health/ready" -TimeoutSec 2
                if ($readiness.inference_ready -and $readiness.gpu_available -and $readiness.memory_ready) {
                    return [pscustomobject]@{
                        Run = $identity.run_id
                        Supervisor = $identity.supervisor_pid
                        Server = $identity.server_pid
                        LiveMs = $liveMs
                        ReadyMs = $Watch.ElapsedMilliseconds
                        Model = $readiness.model
                        GPU = $readiness.gpu
                    }
                }
            }
        } catch { Write-Verbose $_.Exception.GetType().Name }
        Start-Sleep -Milliseconds 250
    } while ($Watch.Elapsed.TotalSeconds -lt $Timeout)
    throw 'No new, GPU-ready supervised process reached readiness before the timeout.'
}

function Stop-OwnedProcess([int]$ProcessId, [string]$CommandPattern, [switch]$IsListener) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId"
    if (-not $process -or $process.ExecutablePath -ine $pythonw -or $process.CommandLine -notmatch $CommandPattern) {
        throw "PID $ProcessId is not the expected Prime-owned process."
    }
    if ($IsListener) {
        $expected = Get-NetTCPConnection -LocalPort $configuration.port -State Listen | Where-Object {
            $_.LocalAddress -eq '127.0.0.1' -and $_.OwningProcess -eq $ProcessId
        }
        if (-not $expected) { throw 'The selected Prime process does not own the expected loopback listener.' }
    }
    Stop-Process -Id $ProcessId -Force
}

Write-Host 'This test interrupts the live Prime host. Run it when no conversation is in progress.'
& $manager Start
$baseline = Measure-Ready '' ([Diagnostics.Stopwatch]::StartNew())
$listeners = @(Get-NetTCPConnection -LocalPort $configuration.port -State Listen)
if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1' -or $listeners[0].OwningProcess -ne $baseline.Server) {
    throw 'Prime is expected to own exactly one loopback listener.'
}

$watch = [Diagnostics.Stopwatch]::StartNew()
Stop-OwnedProcess $baseline.Server ' -m violett\.prime_app(?:\s|$)' -IsListener
$recovered = Measure-Ready $baseline.Run $watch
if ($baseline.Supervisor -ne $recovered.Supervisor -or $baseline.Server -eq $recovered.Server) {
    throw 'The same supervisor did not recover a new server process.'
}

$schedulerRecovered = $null
if ($ExerciseSupervisorCrash) {
    $watch.Restart()
    Stop-OwnedProcess $recovered.Supervisor '[\\/]prime_host[\\/]host\.py"'
    try { Wait-Process -Id $recovered.Server -Timeout 12 -ErrorAction Stop }
    catch {
        if (Get-Process -Id $recovered.Server -ErrorAction SilentlyContinue) { throw 'The old server survived its supervisor.' }
    }
    $schedulerRecovered = Measure-Ready $recovered.Run $watch 130
    if ($schedulerRecovered.Supervisor -eq $recovered.Supervisor) { throw 'Windows did not start a new supervisor.' }
}

if ($schedulerRecovered) { $latest = $schedulerRecovered } else { $latest = $recovered }
$watch.Restart()
& $manager Stop
$stopMs = $watch.ElapsedMilliseconds
$stale = Get-NetTCPConnection -LocalPort $configuration.port -State Listen -ErrorAction SilentlyContinue
if ($stale) { throw 'The Prime port is still listening after Stop.' }
$exitPattern = 'Prime server exited \(pid ' + $latest.Server + ', exit 0\)'
if (-not (Select-String -LiteralPath $hostLog -Pattern $exitPattern -Quiet)) { throw 'No clean server exit status was logged.' }
if ($HoldStoppedSeconds) { Start-Sleep -Seconds $HoldStoppedSeconds }

$watch.Restart()
& $manager Start
$restarted = Measure-Ready $latest.Run $watch

[ordered]@{
    timestamp = [DateTimeOffset]::Now.ToString('o')
    port = $configuration.port
    initial = $baseline | Select-Object Supervisor, Server, Model, GPU
    after_child_crash = $recovered | Select-Object Supervisor, Server, LiveMs, ReadyMs
    after_supervisor_crash = $schedulerRecovered | Select-Object Supervisor, Server, LiveMs, ReadyMs
    graceful_stop_ms = $stopMs
    hold_stopped_seconds = $HoldStoppedSeconds
    after_clean_start = $restarted | Select-Object Supervisor, Server, LiveMs, ReadyMs
} | ConvertTo-Json -Depth 4

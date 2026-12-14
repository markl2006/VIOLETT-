[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Install', 'Status', 'Remove')]
    [string]$Operation = 'Install',

    [string]$Python = (Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/pythonw.exe'),

    [string]$RecoveryConfig
)

$ErrorActionPreference = 'Stop'
Import-Module ScheduledTasks

$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskName = 'VIOLETT Prime Uptime'
$installDir = Join-Path $env:LOCALAPPDATA 'Violett/PrimeDesktop/Uptime'
$installed = Join-Path $installDir 'prime_uptime.py'
$statusFile = Join-Path $installDir 'status.json'
$existing = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue

if ($existing -and ($existing.Actions.Count -ne 1 -or
    -not $existing.Actions[0].Arguments.StartsWith('"' + $installed + '" --status-file "'))) {
    throw "The task name '$taskName' is already in use by another program."
}

switch ($Operation) {
    'Status' {
        if ($existing) {
            $existing | Select-Object TaskName, State
        }
        if (Test-Path -LiteralPath $statusFile -PathType Leaf) {
            Get-Content -LiteralPath $statusFile -Raw
        }
        return
    }
    'Remove' {
        if ($existing -and $PSCmdlet.ShouldProcess($taskName, 'Remove the uptime task')) {
            if ($existing.State -eq 'Running') {
                if ($existing.Actions[0].Arguments.Contains(' --recovery-config ')) {
                    throw 'Pause the recovery supervisor through its host maintenance procedure before removing its task.'
                }
                Stop-ScheduledTask -InputObject $existing
            }
            Unregister-ScheduledTask -InputObject $existing -Confirm:$false
        }
        return
    }
}

$monitor = Join-Path $PSScriptRoot 'prime_uptime.py'
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
if (-not (Test-Path -LiteralPath $monitor -PathType Leaf)) {
    throw 'prime_uptime.py must be beside this installer.'
}
if ($existing -and $existing.State -eq 'Running') {
    throw 'The installed uptime task is running. Remove the app task before replacing it.'
}

$argsLine = '"{0}" --status-file "{1}" --interval 60 --keep-awake-on-ac' -f $installed, $statusFile
if ($RecoveryConfig) {
    $config = (Resolve-Path -LiteralPath $RecoveryConfig).Path
    $argsLine += ' --recovery-config "{0}"' -f $config
}
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument $argsLine -WorkingDirectory $installDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity
$principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -Hidden

if ($PSCmdlet.ShouldProcess($taskName, 'Install and start the independent uptime task')) {
    New-Item -ItemType Directory -Path $installDir -Force | Out-Null
    # Task Scheduler can report a task stopped before its process closes the file lock.
    $lockPath = "$statusFile.lock"
    $deadline = (Get-Date).AddSeconds(12)
    if (Test-Path -LiteralPath $lockPath -PathType Leaf) {
        while ($true) {
            try {
                $stream = [IO.File]::Open($lockPath, 'Open', 'ReadWrite', 'ReadWrite')
                try {
                    $stream.Lock(0, 1)
                }
                finally {
                    $stream.Dispose()
                }
                break
            }
            catch [IO.IOException] {
                if ((Get-Date) -ge $deadline) {
                    throw 'The previous uptime monitor is still exiting.'
                }
                Start-Sleep -Milliseconds 250
            }
        }
    }
    Copy-Item -LiteralPath $monitor -Destination $installed
    Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Description 'Checks VIOLETT Prime on this PC independently of its desktop window.' `
        -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName $taskName -TaskPath '\'
    Get-ScheduledTask -TaskName $taskName -TaskPath '\' | Select-Object TaskName, State
}

# Run in Windows PowerShell. Only the selected manager functions are loaded,
# and the scheduler functions below never address the installed task.
$ErrorActionPreference = 'Stop'
$manager = Join-Path $PSScriptRoot '..\tools\prime_host\manage.ps1'
$parseErrors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($manager, [ref]$null, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors -join [Environment]::NewLine) }
$managerFunctions = @('Start-Prime', 'Stop-Prime', 'Set-PrimeRemote', 'Test-PrimeSupervisorIdle')
$definitions = $ast.FindAll({ param($node)
    $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -in $managerFunctions
}, $false)
if ($definitions.Count -ne $managerFunctions.Count) { throw 'Could not load all manager functions.' }
foreach ($definition in $definitions) { . ([scriptblock]::Create($definition.Extent.Text)) }

$failures = [Collections.Generic.List[string]]::new()
$events = [Collections.Generic.List[string]]::new()
$scratch = Join-Path ([IO.Path]::GetTempPath()) ('prime-manager-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $scratch | Out-Null
$stopPath = Join-Path $scratch 'stop.request'
$hostLockPath = Join-Path $scratch 'host.lock'
$script:testLease = $null

function Assert-Case([bool]$Condition, [string]$Description) {
    if (-not $Condition) { $failures.Add($Description) }
}

function Get-PrimeTask { [pscustomobject]@{ State = $script:taskState } }

function Disable-ScheduledTask($InputObject) {
    Assert-Case ([IO.File]::Exists($stopPath)) 'The stop marker must exist when the scheduler is paused.'
    $events.Add('disable')
    $script:taskState = 'Disabled'
}

function Enable-ScheduledTask($InputObject) {
    $events.Add('enable')
    $script:taskState = 'Ready'
}

function Start-ScheduledTask($InputObject) {
    Assert-Case (-not [IO.File]::Exists($stopPath)) 'Only launch after clearing the stop marker.'
    $events.Add('start')
    $script:taskState = 'Running'
}

function Start-Sleep($Milliseconds) {
    # Simulate the existing supervisor finishing its shutdown.
    if ($script:testLease) {
        $events.Add('wait-for-lease')
        $script:testLease.Dispose()
        $script:testLease = $null
    }
    if ($script:taskState -eq 'Running') { $script:taskState = 'Ready' }
}

function Get-PrimeConfig {
    [pscustomobject]@{ remote_origin = 'https://pc.test.ts.net'; remote_login = 'owner@example.test' }
}

function Save-PrimeConfig($Configuration) {
    Assert-Case ($script:taskState -eq 'Disabled') 'An enabled scheduler may relaunch with old access settings before a configuration change.'
    $events.Add('save')
}

try {
    $script:taskState = 'Ready'
    Stop-Prime
    Assert-Case (($events -join ',') -eq 'disable') 'Stop must pause recovery.'
    Assert-Case ([IO.File]::Exists($stopPath)) 'A previously queued supervisor must still see a stop marker after Stop completes.'

    $events.Clear()
    $script:taskState = 'Running'
    [IO.File]::WriteAllText($stopPath, 'stop')
    Start-Prime
    Assert-Case (($events -join ',') -eq 'disable,enable,start') 'Start must recover an interrupted Stop before requesting startup.'

    $events.Clear()
    $script:taskState = 'Ready'
    [IO.File]::Delete($stopPath)
    Set-PrimeRemote $false
    Assert-Case (($events -join ',') -eq 'disable,save,enable,start') 'Configuration changes must pause and re-arm an enabled recovery task.'

    $events.Clear()
    $script:taskState = 'Ready'
    [IO.File]::WriteAllText($stopPath, 'stop')
    Set-PrimeRemote $false
    Assert-Case (($events -join ',') -eq 'disable,save') 'A configuration change must preserve an interrupted Stop.'
    Assert-Case ([IO.File]::Exists($stopPath)) 'The paused host must keep its stop marker after reconfiguration.'

    $events.Clear()
    $script:taskState = 'Disabled'
    $script:testLease = [IO.File]::Open($hostLockPath, [IO.FileMode]::Create, [IO.FileAccess]::ReadWrite, [IO.FileShare]::ReadWrite)
    $script:testLease.Lock(0, 1)
    Start-Prime
    Assert-Case (($events -join ',') -eq 'wait-for-lease,enable,start') 'Start must wait for an already accepted supervisor even after the task is disabled.'
} finally {
    if ($script:testLease) { $script:testLease.Dispose() }
    [IO.File]::Delete($stopPath)
    [IO.File]::Delete($hostLockPath)
    [IO.Directory]::Delete($scratch)
}

if ($failures.Count) { throw ($failures -join [Environment]::NewLine) }
Write-Output 'Five isolated Prime manager recovery state checks passed.'

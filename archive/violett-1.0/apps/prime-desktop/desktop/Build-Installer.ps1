# Builds a single per-user package without downloading components.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$work = (New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot ('.build/' + [guid]::NewGuid().ToString('N')))).FullName
$dist = (New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot 'dist')).FullName
$launcher = Join-Path $work 'VIOLETT Prime.exe'
$icon = Join-Path $PSScriptRoot 'ViolettPrime.ico'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (!(Test-Path -LiteralPath $compiler -PathType Leaf)) {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework/v4.0.30319/csc.exe'
}

& $compiler '/nologo' '/target:winexe' '/optimize+' "/win32icon:$icon" "/out:$launcher" (Join-Path $PSScriptRoot 'PrimeLauncher.cs')
if ($LASTEXITCODE -ne 0) { throw "Launcher compilation failed ($LASTEXITCODE)." }

@"
.Set CabinetNameTemplate=PrimeDesktop.cab
.Set DiskDirectoryTemplate=.
.Set Cabinet=on
.Set Compress=on
.Set CompressionType=MSZIP
"$launcher" PrimeLauncherExe
"@ | Set-Content -LiteralPath (Join-Path $work 'Cabinet.ddf') -Encoding Ascii
Push-Location -LiteralPath $work
try {
    & "$env:WINDIR/System32/makecab.exe" /F Cabinet.ddf
    if ($LASTEXITCODE -ne 0) { throw "Cabinet creation failed ($LASTEXITCODE)." }
}
finally {
    Pop-Location
}

$msi = Join-Path $work 'VIOLETT Prime Setup.msi'
$engine = New-Object -ComObject WindowsInstaller.Installer
$database = $engine.OpenDatabase($msi, 3)
$summary = $database.SummaryInformation(16)
$summaryFields = @{
    1 = 1252
    2 = 'Installation Database'
    3 = 'VIOLETT Prime'
    4 = 'VIOLETT'
    7 = 'Intel;1033'
    9 = [guid]::NewGuid().ToString('B').ToUpperInvariant()
    14 = 200
    15 = 10  # Compressed payload. Installation does not need elevation.
    19 = 2
}
foreach ($field in $summaryFields.GetEnumerator()) {
    $null = $summary.GetType().InvokeMember('Property', [Reflection.BindingFlags]::SetProperty, $null, $summary, @($field.Key, $field.Value))
}
$summary.Persist()

function Import-Table([string] $Name, [string] $Columns, [string] $Types, [string] $Keys, [string[]] $Rows) {
    # Vertical bars delimit the authored fields. MSI's short-name separator is written as '~PIPE~'.
    $lines = @($Columns, $Types, "$Name|$Keys") + $Rows
    $table = ($lines -replace '\|', "`t" -replace '~PIPE~', '|') -join [Environment]::NewLine
    $filename = $Name + '.idt'
    Set-Content -LiteralPath (Join-Path $work $filename) -Value $table -Encoding Ascii
    $database.Import($work, $filename)
}

Import-Table 'Property' 'Property|Value' 's72|l0' 'Property' @(
    'ProductCode|{8B33326D-0B11-4EB4-BF01-6D3377EC9528}'
    'UpgradeCode|{FE0CAC4A-ED22-43E5-A9DE-AB52B5117BD2}'
    'ProductName|VIOLETT Prime'
    'ProductVersion|1.0.0'
    'ProductLanguage|1033'
    'Manufacturer|VIOLETT'
    'ARPPRODUCTICON|ViolettPrime.ico'
    'ARPNOMODIFY|1'
    'REBOOT|ReallySuppress'
    'MSIRESTARTMANAGERCONTROL|Disable'
)
Import-Table 'Directory' 'Directory|Directory_Parent|DefaultDir' 's72|S72|l255' 'Directory' @(
    'TARGETDIR||SourceDir'
    'LocalAppDataFolder|TARGETDIR|.'
    'ViolettRoot|LocalAppDataFolder|Violett'
    'PrimeDesktopFolder|ViolettRoot|PRIMED~1~PIPE~PrimeDesktop'
    'ProgramMenuFolder|TARGETDIR|.'
)
Import-Table 'Feature' 'Feature|Feature_Parent|Title|Description|Display|Level|Directory_|Attributes' 's38|S38|L64|L255|I2|i2|S72|i2' 'Feature' @(
    'PrimeDesktop||VIOLETT Prime|Open the local Prime workspace|0|1|PrimeDesktopFolder|0'
)
Import-Table 'Component' 'Component|ComponentId|Directory_|Attributes|Condition|KeyPath' 's72|S38|s72|i2|S255|S72' 'Component' @(
    'PrimeLauncher|{E50D4B59-5759-4BAC-A3B4-E804D34FECBD}|PrimeDesktopFolder|0||PrimeLauncherExe'
)
Import-Table 'FeatureComponents' 'Feature_|Component_' 's38|s72' 'Feature_|Component_' @(
    'PrimeDesktop|PrimeLauncher'
)
$launcherBytes = (Get-Item -LiteralPath $launcher).Length
Import-Table 'File' 'File|Component_|FileName|FileSize|Version|Language|Attributes|Sequence' 's72|s72|l255|i4|S72|S20|I2|i2' 'File' @(
    "PrimeLauncherExe|PrimeLauncher|VIOLET~1.EXE~PIPE~VIOLETT Prime.exe|$launcherBytes|1.0.0.0||16384|1"
)
Import-Table 'Media' 'DiskId|LastSequence|DiskPrompt|Cabinet|VolumeLabel|Source' 'i2|i2|L64|S255|S32|S72' 'DiskId' @(
    '1|1||#PrimeDesktop.cab||'
)
Import-Table 'Shortcut' 'Shortcut|Directory_|Name|Component_|Target|Arguments|Description|Hotkey|Icon_|IconIndex|ShowCmd|WkDir' 's72|s72|l128|s72|s72|L255|L255|I2|S72|I2|I2|S72' 'Shortcut' @(
    'PrimeMenuShortcut|ProgramMenuFolder|VIOLET~1~PIPE~VIOLETT Prime|PrimeLauncher|[#PrimeLauncherExe]||Open the local VIOLETT Prime workspace||||1|PrimeDesktopFolder'
)
Import-Table 'Icon' 'Name|Data' 's72|v0' 'Name' @()
Import-Table 'InstallExecuteSequence' 'Action|Condition|Sequence' 's72|S255|I2' 'Action' @(
    'ValidateProductID||700'
    'CostInitialize||800'
    'FileCost||900'
    'CostFinalize||1000'
    'InstallValidate||1400'
    'InstallInitialize||1500'
    'ProcessComponents||1600'
    'UnpublishFeatures||1800'
    'RemoveShortcuts||3200'
    'RemoveFiles||3500'
    'InstallFiles||4000'
    'CreateShortcuts||4500'
    'RegisterUser||6000'
    'RegisterProduct||6100'
    'PublishFeatures||6300'
    'PublishProduct||6400'
    'InstallFinalize||6600'
)

function Add-Stream([string] $Query, [string] $Name, [string] $Path) {
    $view = $database.OpenView($Query)
    try {
        $view.Execute()
        $record = $engine.CreateRecord(2)
        $null = $record.GetType().InvokeMember('StringData', [Reflection.BindingFlags]::SetProperty, $null, $record, @(1, $Name))
        $record.SetStream(2, $Path)
        $view.Modify(1, $record)
    }
    finally {
        $view.Close()
    }
}

Add-Stream 'SELECT `Name`, `Data` FROM `_Streams`' 'PrimeDesktop.cab' (Join-Path $work 'PrimeDesktop.cab')
Add-Stream 'SELECT `Name`, `Data` FROM `Icon`' 'ViolettPrime.ico' $icon
$database.Commit()
$null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($summary)
$null = [Runtime.InteropServices.Marshal]::FinalReleaseComObject($database)

$package = Join-Path $dist 'VIOLETT Prime Setup.msi'
Copy-Item -LiteralPath $msi -Destination $package -Force
Write-Output $package

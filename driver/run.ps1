param([Parameter(Mandatory)][string]$GameDir,
      [switch]$StartClient, [switch]$Cancel, [switch]$LowGraphics, [switch]$Invisible, [switch]$Desktop2, [switch]$CloseClient,
      [switch]$HearingTrial, [switch]$KeepAwake, [switch]$Factory, [switch]$Encounters, [switch]$LongRun, [switch]$Warp,
      [switch]$ScavPair, [switch]$EditorTrial, [ValidatePattern('^[0-9a-f]{32}$')][string]$EditorVerify,
      [switch]$CombatTrial, [switch]$SoundTrial, [switch]$DamageTrial, [switch]$Traversal,
      [switch]$ControlledShooting, [ValidateSet('5','10','25','50')][string]$ShotRange,
      [ValidateSet('Head','Chest')][string]$ShotPart)

$ErrorActionPreference = 'Stop'
$launchOptions = @()
$driverReady = $false
$game = (Get-Item -LiteralPath (Join-Path $GameDir 'EscapeFromTarkov.exe')).DirectoryName
$work = "$game\BepInEx\RaidObserver"
if ($Invisible -and $Desktop2) { throw 'Choose either -Invisible or -Desktop2.' }
if (($Invisible -or $Desktop2 -or $LowGraphics) -and !$StartClient) { throw 'Display options require -StartClient.' }
if ($Invisible -and !$CloseClient) { throw 'Invisible runs require -CloseClient.' }
if ($CloseClient -and !$StartClient) { throw 'Only a client started by this run can be closed.' }
if ($Warp -and ((!$Desktop2 -and !$Invisible) -or !$LowGraphics -or !$CloseClient)) {
    throw 'WARP requires -LowGraphics, -CloseClient and either -Invisible or -Desktop2.'
}
if ($HearingTrial -and !$CloseClient) { throw 'Hearing trials require a fresh client with -CloseClient.' }
if ($Factory -and !$CloseClient) { throw 'Factory requires -CloseClient.' }
if ($Traversal -and !$CombatTrial) { throw 'Use -Traversal with -Factory -CombatTrial.' }
if ($ControlledShooting -and (!$DamageTrial -or !$Invisible)) {
    throw 'Controlled shooting requires -DamageTrial and -Invisible.'
}
if (!$ControlledShooting -and ($ShotRange -or $ShotPart)) { throw 'Shot filters require -ControlledShooting.' }
if ($CombatTrial -or $SoundTrial -or $DamageTrial) {
    if (!$Factory -or $Encounters -or $ScavPair -or $LongRun -or $HearingTrial -or $EditorTrial -or $EditorVerify -or
        ($CombatTrial -and ($SoundTrial -or $DamageTrial)) -or ($SoundTrial -and $DamageTrial)) {
        throw 'Use -Factory with exactly one combat, sound or damage trial.'
    }
}
if ($HearingTrial -and ($EditorTrial -or $EditorVerify -or $Encounters)) { throw 'Run hearing trials separately.' }
if ($Encounters -and !$Factory) { throw 'Controlled encounters require -Factory.' }
if ($ScavPair -and !$Encounters) { throw 'Scav pairs require -Encounters.' }
if ($LongRun -and (!$Factory -or $Encounters -or $HearingTrial -or $EditorTrial -or $EditorVerify)) {
    throw 'Use -LongRun with -Factory and no other trial.'
}
if (($EditorTrial -or $EditorVerify) -and (!$Factory -or $Encounters -or ($EditorTrial -and $EditorVerify))) {
    throw 'Select one editor phase with -Factory and without -Encounters.'
}
if ($KeepAwake) {
    if (!$StartClient -or !$CloseClient -or $Cancel) { throw 'KeepAwake requires a bounded launch and exit.' }
    Add-Type -TypeDefinition @'
using System.Runtime.InteropServices;
public static class RaidPower {
    [DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);
    public const uint Continuous = 0x80000000;
    public const uint SystemRequired = 1;
}
'@
    $previous = [RaidPower]::SetThreadExecutionState([RaidPower]::Continuous -bor [RaidPower]::SystemRequired)
    if (!$previous) { throw 'Windows rejected the temporary system sleep request.' }
    try {
        [void]$PSBoundParameters.Remove('KeepAwake')
        & $PSCommandPath @PSBoundParameters
    } finally {
        if (![RaidPower]::SetThreadExecutionState($previous -bor [RaidPower]::Continuous)) {
            throw 'Windows could not restore the previous thread power request.'
        }
    }
    return
}
if ($StartClient) {
    if ($Cancel -or (Get-Process -Name EscapeFromTarkov -ErrorAction SilentlyContinue)) {
        throw 'StartClient requires EFT to be closed and no cancellation.'
    }
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    $desktop = if ($Invisible) { [guid]::NewGuid() } else { [guid]::Empty }
    if ($Desktop2) {
        $ids = (Get-ItemProperty -LiteralPath 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops').VirtualDesktopIDs
        if ($ids.Length -lt 32) { throw 'Desktop 2 is unavailable.' }
        $desktop = [guid]::new([byte[]]$ids[16..31])
    }
    if ($LowGraphics) {
        $low = Join-Path $work 'LowSettings'
        New-Item -ItemType Directory -Path $low -Force | Out-Null
        Get-ChildItem -LiteralPath "$game\SPT_Runtime\user\sptSettings" -File -Filter *.ini | Copy-Item -Destination $low -Force
        $graphicsFile = Join-Path $low 'Graphics.ini'
        $gfx = Get-Content -LiteralPath $graphicsFile -Raw | ConvertFrom-Json -AsHashtable
        $display = $gfx.DisplaySettings
        $display.FullScreenMode = 3
        $display.Resolution = @{Width=800; Height=600}
        $display.AspectRatio = @{X=4; Y=3}
        foreach ($stored in $gfx.Stored | Where-Object Index -eq $display.Display) {
            $stored.WindowResolution = $display.Resolution
            $stored.WindowAspectRatio = $display.AspectRatio
        }
        $minimum = @{
            GraphicsQuality=$null; TextureQuality=0; ShadowsQuality=0; CloudsQuality='Low'
            LodBias=2.0; OverallVisibility=400.0; VSync=$false; LobbyFramerate=30; GameFramerate=60
            DisableGameFramerateLimit=$false; NVidiaReflex='Off'; AntiAliasing='None'
            SuperSampling='DownX05'; SuperSamplingFactor=0.5; AnisotropicFiltering='Disable'
            Ssao='Off'; SSR='Off'; VolumetricLight='Off'; Sharpen=0.0; HighQualityFog=$false
            GrassShadow=$false; ChromaticAberrations=$false; Noise=$false; ZBlur=$false
            HighQualityColor=$false; DLSSMode='Off'; FSR2Mode='Off'; FSR3Mode='Off'
            DLSSEnabled=$false; FSR2Enabled=$false; FSR3Enabled=$false
        }
        foreach ($key in $minimum.Keys) { $gfx[$key] = $minimum[$key] }
        $gfx | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $graphicsFile -Encoding utf8NoBOM
    }
    $mode = if ($Invisible) { '--invisible' } elseif ($Desktop2) { '--background' } else { '--start' }
    if ($Warp) { $mode += '-warp' }
    if ($Desktop2) {
        $deadline = (Get-Date).AddMinutes(5)
        do {
            $view = Get-ItemProperty -LiteralPath 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops'
            if ($view.VirtualDesktopIDs.Length -lt 32 -or [guid]::new([byte[]]$view.VirtualDesktopIDs[16..31]) -ne $desktop) {
                throw 'Desktop 2 changed.'
            }
            if ([guid]::new([byte[]]$view.CurrentVirtualDesktop) -eq [guid]::new([byte[]]$view.VirtualDesktopIDs[0..15])) { break }
            if ((Get-Date) -ge $deadline) { throw 'Still waiting for Desktop 1. EFT was not started.' }
            Start-Sleep -Seconds 1
        } while ($true)
    }
    if (Get-Process -Name EscapeFromTarkov -ErrorAction SilentlyContinue) { throw 'EFT is already running.' }
    if ($Invisible -or $Desktop2 -or $LowGraphics) { $launchOptions = @("$([bool]$LowGraphics) $desktop $mode") }
    $launchTime = Get-Date
    $clientId = & python -B "$PSScriptRoot\start_client.py" $mode $game @launchOptions
    if ($LASTEXITCODE -or $clientId -notmatch '^[0-9]+$') { throw 'Direct SPT launch failed.' }
    $started = Get-Process -Id $clientId -ErrorAction Stop
    [void]$started.Handle
    for ($retry = 0; !$started.HasExited -and !$started.Path -and $retry -lt 20; $retry++) {
        Start-Sleep -Milliseconds 100
        $started.Refresh()
    }
    if ($started.Path -ne "$game\EscapeFromTarkov.exe") { throw 'Unexpected client executable.' }
    if ($started.StartTime -lt $launchTime) { throw 'Client predates this launch.' }
}
try {
    if ($StartClient) {
        $deadline = (Get-Date).AddSeconds(90)
        do {
            if ($started.HasExited) { throw 'Test client exited before the driver loaded.' }
            $startup = Get-ChildItem -LiteralPath $work -Filter "*-$($started.Id).driver" |
                Where-Object LastWriteTime -ge $started.StartTime | Sort-Object Name | Select-Object -Last 1
            if ($startup) {
                $state = Get-Content -LiteralPath $startup.FullName -Tail 1
                if ($state -match ' Done ') { throw "Driver stopped at startup. $state" }
                if ($state -match ' Idle idle$') {
                    if ($launchOptions.Count -and !(Select-String -LiteralPath $startup.FullName -SimpleMatch "display-accepted $($launchOptions[0])" -Quiet)) {
                        throw 'Driver did not accept the requested launch options.'
                    }
                    break
                }
            }
            if ((Get-Date) -ge $deadline) { throw 'Raid Driver startup timed out.' }
            Start-Sleep -Milliseconds 500
        } while ($true)
        $driverReady = $true
    }
    $client = @(Get-Process -Name EscapeFromTarkov -ErrorAction SilentlyContinue)
    if ($client.Count -ne 1 -or $client[0].Path -ne "$game\EscapeFromTarkov.exe" -or
        ($StartClient -and $client[0].Id -ne $clientId)) {
        throw 'Expected one running local SPT client.'
    }
    $trace = Get-ChildItem -LiteralPath $work -Filter "*-$($client[0].Id).driver" |
        Where-Object LastWriteTime -ge $client[0].StartTime | Sort-Object Name | Select-Object -Last 1
    if (!$trace) { throw 'No Raid Driver trace for this client launch yet.' }
    $request = [IO.Path]::ChangeExtension($trace.FullName, '.request')
    if ($Cancel) {
        Remove-Item -LiteralPath $request -ErrorAction Stop
        return
    }
    if ((Get-Content -LiteralPath $trace.FullName -Tail 1) -notmatch ' Idle idle$') {
        throw 'This client already ran a batch.'
    }
    $capture = [IO.Path]::ChangeExtension($trace.FullName, '.jsonl')
    if (Select-String -LiteralPath $capture -Pattern '"kind":"(world|error|hook_error)"' -Quiet) {
        throw 'A prior world or observer fault was recorded. Start with a fresh client.'
    }
    $payload = '{"profile":"SPTRaidTest","map":"Interchange","raids":2}'
    if ($CloseClient) { $payload = '{"profile":"SPTRaidTest","map":"Interchange","raids":2,"close":true}' }
    if ($HearingTrial) { $payload = '{"profile":"SPTRaidTest","map":"Interchange","raids":2,"close":true,"hearing":true}' }
    if ($Factory) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true}' }
    if ($Factory -and $HearingTrial) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"hearing":true}' }
    if ($Encounters) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"encounters":true}' }
    if ($ScavPair) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"scavPair":true}' }
    if ($LongRun) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"long":true}' }
    if ($CombatTrial) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"combat":true}' }
    if ($Traversal) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"combat":true,"traversal":true}' }
    if ($SoundTrial) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"sound":true}' }
    if ($DamageTrial) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"damage":true}' }
    if ($ControlledShooting) {
        $range = if ($ShotRange) { $ShotRange } else { 'all' }
        $part = if ($ShotPart) { $ShotPart.ToLowerInvariant() } else { 'all' }
        $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"shooting":"' + "$range-$part" + '"}'
    }
    if ($EditorTrial) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"editor":true}' }
    if ($EditorVerify) { $payload = '{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"editorVerify":"' + $EditorVerify + '"}' }
    $temp = "$request.$([guid]::NewGuid().ToString('N')).tmp"
    [IO.File]::WriteAllText($temp, $payload)
    try {
        [IO.File]::Move($temp, $request)
    } finally {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp }
    }
    Write-Output "Requested two $(($payload | ConvertFrom-Json).map) raids. Progress in $($trace.FullName)"
    $deadline = (Get-Date).AddMinutes(20)
    $last = ''
    do {
        $current = Get-Content -LiteralPath $trace.FullName -Tail 1
        if ($current -and $current -ne $last) {
            Write-Output $current
            $last = $current
        }
        if ($current -match ' Done complete$') {
            if ($CloseClient -and !$client[0].WaitForExit(30000)) { throw 'Client still running after menu exit request.' }
            & python -B "$PSScriptRoot\..\observer\verify.py" $capture
            if ($LASTEXITCODE) { throw 'Observer rejected the capture.' }
            if ($Traversal) {
                & python -B "$PSScriptRoot\..\observer\verify_traversal.py" $capture
                if ($LASTEXITCODE) { throw 'Factory traversal failed or incomplete.' }
            }
            if ($Encounters -or $CombatTrial) {
                & python -B "$PSScriptRoot\..\observer\verify_encounters.py" $trace.FullName
                if ($LASTEXITCODE) { throw 'Encounter evidence incomplete.' }
            }
            $probe = [IO.Path]::ChangeExtension($capture, '.sain')
            if ($CombatTrial -or $SoundTrial -or $DamageTrial) {
                foreach ($suffix in '.sain', '.combat', '.shots', '.sounds') {
                    if (!(Test-Path -LiteralPath ([IO.Path]::ChangeExtension($capture, $suffix)))) {
                        throw "Missing $suffix capture. Build both plugins with -CombatProbe."
                    }
                }
            }
            if ($HearingTrial -and !(Test-Path -LiteralPath $probe)) { throw 'Missing SAIN hearing evidence.' }
            if (Test-Path -LiteralPath $probe) {
                $options = @()
                if ($HearingTrial) { $options += '--hearing' }
                & python -B "$PSScriptRoot\..\observer\verify_sain.py" $capture @options
                if ($LASTEXITCODE) { throw 'SAIN probe rejected the capture.' }
            }
            return
        }
        if ($current -match ' Done ' -or $client[0].HasExited) { throw 'Batch stopped before both raids completed.' }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    Remove-Item -LiteralPath $request -ErrorAction SilentlyContinue
    throw 'Batch timed out. Check the last observed client state.'
} finally {
    if ($CloseClient -and ($Invisible -or !$driverReady) -and !$started.HasExited) {
        if (!$Invisible -or !$started.WaitForExit(10000)) {
            Write-Warning "Closing unresponsive test client $clientId."
            $started.Kill()
            if (!$started.WaitForExit(30000)) { throw 'Test client did not exit.' }
        }
    }
}

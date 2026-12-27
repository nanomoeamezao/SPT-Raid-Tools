param(
    [Parameter(Mandatory)][string]$GameDir,
    [switch]$SainProbe,
    [switch]$MixerProbe,
    [switch]$CombatProbe
)

$ErrorActionPreference = 'Stop'
$game = (Resolve-Path -LiteralPath $GameDir).Path
if ((Get-Item -LiteralPath "$game\EscapeFromTarkov.exe").VersionInfo.FilePrivatePart -ne 48982) {
    throw 'Expected EFT build 48982'
}
if ([Reflection.AssemblyName]::GetAssemblyName("$game\SPT_Runtime\SPTarkov.Server.Core.dll").Version -ne [version]'5.0.0.0') {
    throw 'Expected SPT 5.0.0'
}
$sain = $SainProbe -or $MixerProbe -or $CombatProbe
$editor = $sain -and (Get-Item "$game\BepInEx\plugins\SAIN\SAIN.dll").VersionInfo.FileMajorPart -eq 4
foreach ($project in 'observer/RaidObserver.csproj', 'driver/RaidDriver.csproj') {
    dotnet build "$PSScriptRoot/$project" -c Release --disable-build-servers --source $PSScriptRoot "-p:Spt5GameDir=$game" "-p:SainProbe=$sain" "-p:EditorProbe=$editor" "-p:MixerProbe=$([bool]$MixerProbe)" "-p:CombatProbe=$([bool]$CombatProbe)"
    if ($LASTEXITCODE) { throw "Build failed for $project" }
}

$files = 'EscapeFromTarkov.exe', 'GameAssembly.dll', 'EscapeFromTarkov_Data/il2cpp_data/Metadata/global-metadata.dat', 'BepInEx/plugins/sptushonka/SPTushonka.Core.dll'
$hashes = foreach ($file in $files) {
    (Get-FileHash -LiteralPath (Join-Path $game $file) -Algorithm SHA256).Hash
}
$hashes | Set-Content -LiteralPath "$PSScriptRoot/driver/bin/Release/net10.0/install.sha256" -Encoding ascii

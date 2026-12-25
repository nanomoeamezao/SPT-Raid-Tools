param([Parameter(Mandatory)][string]$GameDir)

$ErrorActionPreference = 'Stop'
if ((Get-Item -LiteralPath "$GameDir\EscapeFromTarkov.exe").VersionInfo.FilePrivatePart -ne 48982) {
    throw 'Expected EFT build 48982'
}

$serverPath = "$GameDir\SPT_Runtime\SPTarkov.Server.Core.dll"
if ([Reflection.AssemblyName]::GetAssemblyName($serverPath).Version -ne [version]'5.0.0.0') {
    throw 'Expected SPT 5.0.0'
}

$bepInExPath = Join-Path (Resolve-Path -LiteralPath $GameDir).Path 'BepInEx'
[Reflection.Assembly]::LoadFrom("$bepInExPath\core\Mono.Cecil.dll") | Out-Null
$interop = [Mono.Cecil.AssemblyDefinition]::ReadAssembly("$bepInExPath\interop\Assembly-CSharp.dll")
try {
    $contracts = @{
        'IBotGame' = @(
            'EFT.BotsController IBotGame::get_BotsController()'
            'Il2CppSystem.Threading.Tasks.Task IBotGame::BotDespawn(EFT.BotOwner)'
        )
        'EFT.BotsController' = @(
            'BotsList EFT.BotsController::get_Bots()'
            'EFT.BotSpawner EFT.BotsController::get_BotSpawner()'
            'System.Void EFT.BotsController::DevelopmentTeleportBot(EFT.BotOwner,UnityEngine.Vector3)'
        )
        'BotsList' = 'Il2CppSystem.Collections.Generic.IEnumerable`1<EFT.BotOwner> BotsList::get_BotOwners()'
        'EFT.BotSpawner' = @(
            'Il2CppSystem.Threading.Tasks.Task EFT.BotSpawner::SpawnBotByTypeForce(System.Int32,EFT.WildSpawnType,BotDifficulty,BotSpawnParams)'
            'System.Void EFT.BotSpawner::add_OnBotCreated_Managed(System.Action`1<EFT.BotOwner>)'
            'System.Void EFT.BotSpawner::add_OnBotRemoved_Managed(System.Action`1<EFT.BotOwner>)'
        )
        'EFT.BotOwner' = @(
            'EFT.EBotState EFT.BotOwner::get_BotState()'
            'System.Boolean EFT.BotOwner::get_IsDead()'
            'System.Int32 EFT.BotOwner::get_RaidId()'
            'EFT.Player EFT.BotOwner::get_GetPlayer()'
            'System.Void EFT.BotOwner::add_OnBotStateChange_Managed(System.Action`1<EFT.EBotState>)'
        )
        'EFT.GameWorld' = @(
            'System.Boolean EFT.GameWorld::IsLocalGame()'
            'System.Void EFT.GameWorld::add_OnDispose_Managed(System.Action)'
        )
        'EFT.Player' = @(
            'UnityEngine.Vector3 EFT.Player::get_Position()'
            'System.Void EFT.Player::Teleport(UnityEngine.Vector3,System.Boolean)'
            'System.Void EFT.Player::add_OnPlayerDead_Managed(System.Action`4<EFT.Player,EFT.IPlayer,EFT.Ballistics.DamageInfo,EBodyPart>)'
        )
    }
    foreach ($typeName in $contracts.Keys) {
        $type = $interop.MainModule.GetType($typeName)
        $publicMethods = $type.Methods | Where-Object IsPublic | ForEach-Object FullName
        foreach ($contract in $contracts[$typeName]) {
            if ($contract -cnotin $publicMethods) {
                throw "Missing 48982 interop contract: $contract"
            }
        }
    }
} finally {
    $interop.Dispose()
}

dotnet build "$PSScriptRoot/ScenarioPreflight.csproj" -c Release --disable-build-servers --source $PSScriptRoot
if ($LASTEXITCODE) { throw 'ScenarioPreflight build failed' }

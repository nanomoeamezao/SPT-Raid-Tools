# SPT Raid Tools

Run two solo SPT raids in one client session and check what survives the return to the menu. **Raid Driver** operates EFT's menu and raid controllers. **Raid Observer** records world events, bot state, frame times and cleanup. The Python verifiers can replay the captures without starting the game.

Created by **OpenAI Codex** for testing SPT 5 client mods, originally during the SAIN IL2CPP port. The tools target **SPT 5.0.0 and EFT build 48982** on Windows. The standard build works independently of SAIN. The optional build adds probes for the SAIN 4.5.1 SPT 5 port.

> **Use a disposable solo installation and profile.** The driver skips insurance, leaves both raids early and skips treatment. Expect penalties, lost gear and low health. Use the observer alone for manual play tests. Remove both plugins before ordinary play.

## Isolated test runners

OpenAI Codex added support for separate loopback ports and launch-time display options for the ORBIT navigation survey. Rebuild Raid Driver before using the updated runner. The starter gives only the child process its display request. The runner waits for the driver to confirm the same options before it requests a raid. The driver also accepts the existing per-process launch file for older runners.

The standard runner still requires `SPTRaidTest` on port 6969. A custom driver can import `driver/start_client.py`, use `prepare(game, port=port, profile_name="SAINTest", hashes=hashes)` and pass the returned token to `start(game, token, background=True, warp=True, port=port, display=options)`. The custom driver must enforce the same disposable profile and map checks in the client. The optional hash dictionary uses all four paths in `files` with expected uppercase SHA-256 digests from the trusted installation. Without it, the starter checks the build manifest. For a software-rendered background launch, pass `True <Desktop 2 GUID> --background-warp` as one string after preparing the isolated low graphics settings and checking the desktop order.

For invisible launches, keep `driver/private_desktop.py` next to `start_client.py`. Use `background=True` with `False <new UUID> --invisible` for normal graphics, or `True <new UUID> --invisible-warp` with `warp=True` and the isolated low settings. Generate a fresh UUID for each process. No virtual desktop lookup is needed.

## Build and install

Use PowerShell 7, .NET SDK 10 and Python 3.11 or newer. Prepare SPT with its launcher and run the game once to generate the BepInEx interop assemblies. Close the game. Keep this repository outside the game folder.

Run these commands from the repository root in PowerShell.

```powershell
$game = Read-Host 'Enter the path to your disposable SPT installation'
.\build.ps1 -GameDir $game
```

For SAIN, install the matching client, server and dependencies first. Run `.\build.ps1 -GameDir $game -SainProbe` instead. Use the unmodified Default preset. Both builds write to the same output folders. Install the two DLLs from the same build.

For detailed Factory captures, use `.\build.ps1 -GameDir $game -CombatProbe`. This includes the SAIN probe. Add `-MixerProbe` for Mixer assignment records. Rebuild both plugins whenever you switch SAIN versions. Use the independent build first to establish that the client completes both raids. Leave detailed tracing off for frame timing comparisons.

| Source under the repository | Destination under the game folder |
| --- | --- |
| `observer/bin/Release/net10.0/RaidObserver.dll` | `BepInEx/plugins/RaidObserver/RaidObserver.dll` |
| `driver/bin/Release/net10.0/RaidDriver.dll` | `BepInEx/plugins/RaidDriver/RaidDriver.dll` |

Create the destination folders as needed. For passive recording, install only Raid Observer. Game assemblies, profiles and captures stay outside this repository.

## Run a pair of raids

1. Create a disposable PvE PMC with **both the SPT username and PMC nickname set to `SPTRaidTest`**. Finish character creation. Use the English client for the treatment confirmation prompt.
2. Start the local SPT server on the default loopback endpoint `127.0.0.1:6969`. Leave EFT closed.
3. Check the installation and profile, then run the default Interchange pair.

```powershell
python -B driver/start_client.py --check "$game"
if ($LASTEXITCODE -eq 0) {
    .\driver\run.ps1 -GameDir $game -StartClient -CloseClient
}
```

The check logs in without launching EFT. It verifies the local server certificate, compares the profile with the saved PMC and rejects pending wipes. The build records four file hashes in `driver/bin/Release/net10.0/install.sha256`. The starter checks for changes since that build. Rebuild only after verifying an updated installation.

The starter follows the SPT launcher's [session requests](https://github.com/SP-Tushonka/launcher/blob/0fc76e388d3e078c8886ccf5293dadebf45c3cb3/SPTushonka.Core/Helpers/SessionHelper.cs) and [launch arguments](https://github.com/SP-Tushonka/launcher/blob/0fc76e388d3e078c8886ccf5293dadebf45c3cb3/SPTushonka.Core/Helpers/GameHelper.cs). It does no game patching or downloads. Keep process command lines private because they contain the session token.

The driver accepts one request per launch. It checks solo PvE, the test PMC and SPT's local matching patches. It waits for active bots and advancing tick counters, leaves the raid, checks disposal and repeats after the menu returns. A normal batch requires ten complete samples per raid. `-CloseClient` requests shutdown after the second menu return.

To use a fresh, already open test client at character selection or the menu, run `.\driver\run.ps1 -GameDir $game`. To stop further actions from another shell, run `.\driver\run.ps1 -GameDir $game -Cancel` with the same game path. Cancellation leaves a visible client at its current stage and closes an invisible client. Actions already sent cannot be undone.

## Run without taking focus

Rebuild and install Raid Driver first. `-Invisible` starts EFT on a separate Windows desktop from process creation. The driver checks the desktop name and confirms it receives no user input before accepting the run. Look for `desktop=invisible input=False` in the `.driver` trace.

```powershell
.\driver\run.ps1 -GameDir $game -StartClient -CloseClient -Invisible -LowGraphics -Warp
```

Invisible mode requires `-StartClient -CloseClient`. If the run fails, the runner gives its own client time to exit, then stops it if necessary. It never retries visibly.

**Desktop 2 fallback.** If the game or renderer cannot run on the private desktop, retry with `-Desktop2` in place of `-Invisible`. The runner waits for Desktop 1 to be active. The driver then moves the game to an existing second virtual desktop. EFT can briefly take focus during startup.

```powershell
.\driver\run.ps1 -GameDir $game -StartClient -CloseClient -Desktop2 -LowGraphics -Warp
```

Omit `-Warp` for hardware rendering. `-LowGraphics` uses a copied settings folder and an 800×600 window. `-Warp` uses software rendering and draws once every 60 updates. It requires `-LowGraphics -CloseClient` and either `-Invisible` or `-Desktop2`. `-KeepAwake` temporarily requests system availability for a bounded run.

## Trials

Add options to `.\driver\run.ps1 -GameDir $game -StartClient -CloseClient`. Daytime Factory must already be unlocked on the test PMC.

| Options | What the driver checks |
| --- | --- |
| `-Factory` | Runs daytime Factory and records a digest of 19,500 NavMesh samples per raid. |
| `-Factory -LongRun` | Collects 90 active samples per raid. The SAIN build also records combat transitions. |
| `-Factory -Encounters` | Spawns a BEAR and a USEC, checks placement, then looks for target acquisition, a bullet hit between the pair and removal of both bots. |
| `-Factory -Encounters -ScavPair` | Pairs a Scav with a BEAR, then a USEC. The SAIN build switches Scavs to vanilla behavior in the second raid. |
| `-Factory -CombatTrial` | Requires `-CombatProbe`. Uses the first clear pair of points from four fixed locations. Match the logged fixture index between runs. Observes the PMC and Scav for up to 20 seconds, then allows a surviving PMC time to resume patrol. |
| `-Factory -CombatTrial -Traversal` | Requires the SAIN 4.5.1 combat build. Before spawning the Scav, the driver sends the controlled PMC up the northeast stairs in raid one and the southwest ramp in raid two. The usual combat encounters follow. |
| `-Factory -DamageTrial` | Requires `-CombatProbe`. Places one Scav opposite the vulnerable test PMC and sets the damage coefficient to 0.1. A bullet can still kill the PMC. Restores health once at placement and checks head and chest health. Observes until head and body hits, death or a 20 second deadline. A lethal trial requires world disposal and a verified killed result. The second raid requests vanilla Scavs. |
| `-Factory -DamageTrial -ControlledShooting` | Requires `-Invisible` and the SAIN 4.5.1 `-CombatProbe` build. Commands single shots at the disposable PMC. See the controlled shooting procedure below. |
| `-Factory -SoundTrial` | Requires `-CombatProbe` and an equipped, lowered firearm. Sends a 1.125 m gear cue to check the observer, then seeks a clear spot near a SAIN PMC. Measures silence, aiming, lowering the weapon, walking and an attempted door breach. An unavailable breach leaves that cue inconclusive and preserves the earlier observations. |
| `-HearingTrial` | Requires the SAIN build. Compares weak and loud simulated gunshots across vanilla Scavs and SAIN PMCs on Interchange or with `-Factory`. |
| `-Factory -EditorTrial` | Requires the SAIN 4.5.1 build. The SAIN 5 port lacks these editor controls. Opens the editor, saves a temporary custom preset and checks readback. Keep the `editor-preset-key` from the driver trace. |
| `-Factory -EditorVerify KEY` | On a fresh SAIN launch, checks the saved preset, verifies ownership and deletes that trial preset. Use the 32-character key from the first phase. |

Encounters, combat, sound and long runs set the test PMC's damage coefficient to zero in the local raid. The damage trial requires a positive starting coefficient and sets it to 0.1. The bots remain vulnerable. Interrupted editor trials can leave a temporary server preset. Missing stimuli, unverified spawns and incomplete combat leave a trial inconclusive.

The traversal trial uses a temporary BigBrain layer for the spawned PMC. It requests a sprint through SAIN's mover after grounded placement. SAIN computes the path and drives the bot. The trial releases the layer before paired combat. This exercises the movement guards with a fixed goal. It does not reproduce an enemy's decisions. Keep the preset, navigation plugins and Factory bundle fixed when comparing runs with and without ORBIT.

## Controlled shooting

Use an isolated solo installation, a disposable unarmored `SPTRaidTest` PMC and the matching server. Build and install both plugins with `-CombatProbe`. Keep the Default preset. To request all distances and body parts in a pair of raids, run

```powershell
.\driver\run.ps1 -GameDir $game -StartClient -CloseClient -Invisible -LowGraphics -Warp -Factory -DamageTrial -ControlledShooting
```

The first raid requires a registered assault Scav. The second requires an excluded assault Scav. Only the verified shooter enters the stationary BigBrain layer. The driver searches for grounded, connected positions with clear sight, selects the PMC as the hostile target and aims at the requested collider. It checks the loaded firearm in single-shot mode, restores health and requests one shot. EFT handles projectiles, collisions, damage decisions and health. The driver checks the damage trial's 0.1 coefficient before firing. Hits can still kill the PMC.

The driver tries chest shots at 5, 10, 25 and 50 metres before head shots at the same distances. Each combination ends after two matched impacts, five commands or 12 seconds. A matched denial ends shooting for cleanup. A death ends the raid and requires a verified killed result, world disposal and menu return. Either outcome can leave later combinations untested.

Append `-ShotRange 25`, `-ShotPart Head` or both to repeat a subset in fresh raids. For a reproducible series, run at least two pairs per range. Check the weapon and ammunition template IDs in `.shots` before pooling. Random Scav loadouts may differ or lack single-shot mode. The driver records placement, commands and timeout reasons in `.driver`. Keep the paired `.jsonl`, `.driver`, `.sain` and `.shots` files together.

```powershell
python -B observer/verify_shots.py --controlled FIRST.jsonl RETRY.jsonl
```

Supply distinct captures from the same build and test conditions. The verifier requires two valid hits per combination within 0.35 m of the requested actor separation. It matches each command to a single projectile, the actual body part, decision-time registration and local health change. It reports the miss controller and legacy owner callback separately. The miss controller record includes whether EFT ran (`original`), its result at the first postfix (`initial`) and the final result (`allowed`). Misses, extra projectiles, armor, interference, incomplete records and lethal raids cannot establish a registered refusal. Exit code 0 means complete coverage, 1 indicates a failure and 2 means inconclusive. These commands test damage processing. Use the ordinary encounter trials to assess voluntary aim and firing.

## Check bot personalities

For a single populated navigation raid, use `python -B observer/verify_sain.py PATH.jsonl --personalities --raids 1 --map Woods` with the matching location ID. This requires a paired `.sain` file from the SAIN or Mixer build. The standard runner still checks two raids.

The SAIN observer samples each active bot's assigned personality and checks its settings against the current preset. It reads the live bot without asking SAIN to roll again. Run `python -B observer/verify_sain.py PATH.jsonl --personalities` to require complete coverage, stable choices and matching settings in both raids. Leave this option off for trials that deliberately change personalities.

For the [SAIN Personality Mixer port](https://github.com/nanomoeamezao/SAIN-Personality-Mixer/tree/spt5), build with `./build.ps1 -GameDir $game -MixerProbe`. This includes the SAIN probe and makes Mixer a required plugin for this observer build only. Enable **Log assignments** in Mixer. The probe joins assignment messages to bot records in memory. The `.sain` reports use anonymous bot numbers and include the active Mixer settings, patch status, unmatched roll count and each bot's logged choice. Keep the original BepInEx logs private. The Mixer repository contains the verifier for disabled, forced and default trials.

## Inspect the results

Look under `BepInEx/RaidObserver` in the game folder. Files from one launch share a timestamp and process ID. The runner checks the lifecycle capture automatically and runs the relevant encounter and SAIN checks when applicable.

| Command from the repository root | Evidence required |
| --- | --- |
| `python -B observer/verify.py PATH.jsonl` | Two distinct worlds on the same supported map, active bots, repeated ticks, disposal and menu returns. |
| `python -B observer/verify.py PATH.jsonl --raids 1 --map Woods --empty` | One Woods raid with a local player, advancing world ticks, no observed bot at any stage, disposal and menu return. Omit `--empty` to require active bots and advancing controller ticks. |
| `python -B observer/verify_encounters.py PATH.driver` | Ordered spawn, placement, acquisition, hit and cleanup events for both encounters. |
| `python -B observer/verify_weapons.py PATH.jsonl` | Matching roster and magazine animation records from the paired `.weapons` or `.sain` file. |
| `python -B observer/verify_sain.py PATH.jsonl` | Per-bot lifecycles, firearm tracking, hearing isolation and SAIN teardown. Add `--hearing` for the mixed trial or `--magazine` for the gifter animation check. |
| `python -B observer/verify_vision.py PATH.jsonl` | Mixed vanilla and SAIN look tasks, weather coefficients and visibility checks from a hearing trial. |
| `python -B observer/performance.py PATH.jsonl` | Active frame-time percentiles and process private memory for each raid. |
| `python -B observer/performance.py --comparison PATH.jsonl` | Separates active frames from the two frames before each confirmed bot death through five frames after. Requires complete windows and private memory at both menu visits. |
| `python -B observer/verify_combat.py PATH.jsonl` | Reports all bots first, then the controlled pair from each verified placement until cleanup. Match fixture indices across builds. Other bots cannot supply the pair’s bend, handoff or excluded movement. Review simultaneous inputs and navmesh corrections by bot, layer and frame before attributing a fault. |
| `python -B observer/verify_traversal.py PATH.jsonl` | Checks the same PMC at ordered 3D checkpoints with grounding and floor hits, steering and skipped corrections. A teleport during passage fails even if the bot arrives. The runner checks this automatically with `-Traversal`. Run the combat verifier separately for movement conflicts and handoffs. |
| `python -B observer/verify_shots.py PATH.jsonl --aim` | Requires fresh aim recalculations on both paths, the final offset at firing, target loss and reacquisition, plus an excluded shooter. |
| `python -B observer/verify_shots.py PATH.jsonl --damage` | Joins the controlled Scav's shots to local PMC impacts, controller decisions and health changes. Requires head and body evidence for registered and excluded shooters. Registration at the decision determines attribution. |
| `python -B observer/verify_sounds.py PATH.jsonl` | Matches `.driver` cue windows with playback, delivery and listener records in `.sounds`. |
| `python -B observer/verify_sounds.py PATH.jsonl --grenades` | Links accepted throws to releases and checks for one SAIN collision notification with a 0.35 second timer per bounce. A disabled release fails. Check for actual denied attempts before judging restrictions. |
| `python -B observer/verify_sain.py PATH.jsonl --orbit` | Requires stable preset choices and a matching personality read by ORBIT for every SAIN PMC. A PMC that ORBIT never queries leaves this check incomplete. |

Keep the `.jsonl`, `.driver`, `.sain`, `.combat`, `.shots` and `.sounds` files from each detailed run together. The detailed movement, shot and sound checks use exit code 2 for incomplete evidence and 1 for observations requiring review. Run them separately after the runner's lifecycle checks. Review the pair's recorded positions and roles before comparing runs. Keep software and hardware timing results separate.

Replace `PATH` with the capture path without its extension. A lifecycle pass can coexist with weapon animation errors. Review the separate probe reports. Background rendering, frame caps and instrumentation affect timing. Short runs cannot establish long-raid stability or normal GPU performance.

## Offline checks

The Python tests use synthetic records. No game, account or private capture is required.

```powershell
python -B -m unittest discover -s driver
python -B -m unittest discover -s observer
```

The optional [Factory scenario checker](scenarios/README.md) validates two-bot plans and checks interop signatures separately from the live runner.

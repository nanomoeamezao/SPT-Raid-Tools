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
| `-HearingTrial` | Requires the SAIN build. Compares weak and loud simulated gunshots across vanilla Scavs and SAIN PMCs on Interchange or with `-Factory`. |
| `-Factory -EditorTrial` | Requires the SAIN build. Opens the editor, saves a temporary custom preset and checks readback. Keep the `editor-preset-key` from the driver trace. |
| `-Factory -EditorVerify KEY` | On a fresh SAIN launch, checks the saved preset, verifies ownership and deletes that trial preset. Use the 32-character key from the first phase. |

Encounters and long runs set the test PMC's damage coefficient to zero in the local raid. The bots remain vulnerable. Interrupted editor trials can leave a temporary server preset. Missing stimuli, unverified spawns and incomplete combat leave a trial inconclusive.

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

Replace `PATH` with the capture path without its extension. A lifecycle pass can coexist with weapon animation errors. Review the separate probe reports. Background rendering, frame caps and instrumentation affect timing. Short runs cannot establish long-raid stability or normal GPU performance.

## Offline checks

The Python tests use synthetic records. No game, account or private capture is required.

```powershell
python -B -m unittest discover -s driver
python -B -m unittest discover -s observer
```

The optional [Factory scenario checker](scenarios/README.md) validates two-bot plans and checks interop signatures separately from the live runner.

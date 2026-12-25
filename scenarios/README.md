# Factory scenario preflight

This standalone tool checks a two-bot plan for daytime Factory. The build checks the EFT 48982 interop signatures used for spawning, tracking and cleanup. The executable validates JSON offline. The live [Raid Driver](../README.md#trials) chooses positions on the current NavMesh and does not import these files.

From the repository root, set `$game` to the SPT installation path and run the build and input tests.

```powershell
.\scenarios\build.ps1 -GameDir $game
.\scenarios\test.ps1
```

Save the following example as `request.json`. The coordinates are sample inputs. This check cannot establish reachability or line of sight.

```json
{
  "eftBuild": 48982,
  "map": "factory4_day",
  "first": {"role": "assault", "difficulty": "normal", "position": {"x": 1, "y": 2, "z": 3}},
  "second": {"role": "pmcBEAR", "difficulty": "normal", "position": {"x": 4, "y": 2, "z": 3}},
  "spawnTimeoutSeconds": 45,
  "observeSeconds": 20,
  "cleanupTimeoutSeconds": 20
}
```

Run `.\scenarios\bin\Release\net10.0\ScenarioPreflight.exe .\request.json`. Use two different roles from `assault`, `pmcBEAR` and `pmcUSEC` and distinct positions. Each duration must be between 1 and 120 seconds. Input is limited to 4096 UTF-8 bytes.

Exit code 0 prints a validated plan. Exit code 1 means invalid input. Exit code 2 means incorrect command usage.

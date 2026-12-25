using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using Comfort.Common;
using EFT;
using EFT.UI.Screens;
using Il2CppInterop.Runtime.Injection;
using UnityEngine;
using UnityEngine.AI;
using Unity.AI.Navigation;

namespace RaidDriver;

[BepInPlugin("local.spt.raiddriver", "Raid Driver", "0.1.1")]
[BepInDependency("local.spt.raidobserver", "0.1.1")]
[BepInDependency("com.sptushonka.singleplayer", "5.0.0")]
[BepInDependency("com.sptushonka.custom", "5.0.0")]
#if SAIN_PROBE
[BepInDependency("me.sol.sain")]
#endif
[BepInProcess("EscapeFromTarkov.exe")]
public sealed partial class Driver : BasePlugin
{
    private enum Phase { Idle, Menu, Entry, Raid, Results, Done }

    private Phase phase;
    private string capture = null!, request = null!, trace = null!;
    private StreamReader? reader;
    private long next, deadline, exitAfter;
    private int raid, samples;
    private bool sampledMesh, encounters, longRun, scavPair, protectedObserver;
    private bool selected, mapped, disposed, closeClient, finalMenu;
    private string? previous, lastScreen;
    private TestDisplay? display;
#if SAIN_PROBE
    private bool hearingTrial, changedScavs, editorTrial;
    private string? editorVerify;
    private int cues;

    private void SetVanillaScavs(bool enabled)
    {
        var settings = SAIN.SAINPlugin.LoadedPreset.GlobalSettings.General.VanillaBots;
        if (enabled && settings.VanillaScavs) throw new InvalidOperationException("Expected default Scav settings");
        settings.VanillaScavs = enabled;
        changedScavs = enabled;
        SAIN.BigBrainHandler.BrainAssignment.ToggleVanillaLayersForScavs(enabled);
        Record($"vanilla-scavs={enabled}");
    }

    private void PlayCue(float range)
    {
        var (_, player) = Exit.TestRaid();
        var manager = SAIN.Components.BotManagerComponent.Instance;
        if (manager == null || manager.GameWorld.Pointer != Singleton<GameWorld>.Instance.Pointer)
            throw new InvalidOperationException("Missing current SAIN world");
        manager.BotHearing.PlayAISound(player.ProfileId, SAIN.Preset.Shared.Enums.SAINSoundType.Shot,
            player.Position, range, 1f);
        cues++;
        Record(cues == 1 ? "weak-shot" : "loud-shot");
    }
#endif

    public override void Load()
    {
        var directory = Path.Combine(BepInEx.Paths.BepInExRootPath, "RaidObserver");
        capture = Directory.GetFiles(directory, $"*-{Environment.ProcessId}.jsonl").Max()!;
        request = Path.ChangeExtension(capture, ".request");
        trace = Path.ChangeExtension(capture, ".driver");
        try { display = TestDisplay.Attach(directory, Record); }
        catch (InvalidOperationException error) { Finish($"display-error {error.Message}"); return; }
        catch (Exception error) { Finish($"display-error {error.GetType().Name} {error.HResult:X}"); return; }
        ClassInjector.RegisterTypeInIl2Cpp<DriverLoop>();
        AddComponent<DriverLoop>().Driver = this;
        Record("idle");
    }

    private void Record(string action) =>
        File.AppendAllText(trace, $"{DateTime.UtcNow:O} {raid} {phase} {action}\n");

    private void RecordMesh()
    {
        Exit.TestRaid();
        int registered = 0, surfaces = 0, hits = 0;
        foreach (var surface in NavMeshSurface.activeSurfaces)
        {
            if (surface == null || surface.agentTypeID != 0) continue;
            surfaces++;
            if (surface.navMeshDataInstance.valid) registered++;
        }
        var grid = new byte[65 * 75 * 4];
        anchors.Clear();
        int index = 0;
        for (int x = -50; x < 80; x += 2)
        for (int z = -80; z < 70; z += 2)
        for (int y = -4; y <= 8; y += 4)
        {
            if (NavMesh.SamplePosition(new Vector3(x, y, z), out var hit, 1.5f, NavMesh.AllAreas))
            {
                hits++;
                if (encounters && y == 0 && x % 6 == 0 && z % 6 == 0) anchors.Add(hit.position);
                grid[index] = (byte)(100 + Mathf.RoundToInt((hit.position.y - y) * 10f));
            }
            index++;
        }
        if (hits == 0) throw new InvalidOperationException("No walkable Factory points");
        var digest = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(grid));
        Record($"mesh registered={registered}/{surfaces} walkable={hits}/{index} digest={digest}");
    }

    private void Finish(string reason)
    {
#if SAIN_PROBE
        if (editorTrial) CancelEditorTrial();
        if (changedScavs) SetVanillaScavs(false);
#endif
        phase = Phase.Done;
        reader?.Dispose();
        Record(reason);
        if (display?.Invisible == true || (reason == "complete" && closeClient)) Application.Quit();
    }

    internal void Update()
    {
        long now = Environment.TickCount64;
        if (phase == Phase.Done || now < next) return;
        next = now + 500;
        try
        {
            if (!File.Exists(request))
            {
                if (phase != Phase.Idle) Finish("cancelled");
                return;
            }
            if (phase == Phase.Idle)
            {
                if (new FileInfo(request).Length > 128 || Singleton<GameWorld>.Instance != null)
                {
                    Finish("rejected");
                    return;
                }
                var payload = File.ReadAllText(request);
                scavPair = payload == """{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"scavPair":true}""";
                encounters = scavPair || payload == """{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"encounters":true}""";
                longRun = payload == """{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"long":true}""";
                Entry.Factory = longRun || encounters || payload == """{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true}""";
                closeClient = Entry.Factory || payload == """{"profile":"SPTRaidTest","map":"Interchange","raids":2,"close":true}""";
#if SAIN_PROBE
                const string verifyPrefix = "{\"profile\":\"SPTRaidTest\",\"map\":\"factory4_day\",\"raids\":2,\"close\":true,\"editorVerify\":\"";
                if (payload.StartsWith(verifyPrefix, StringComparison.Ordinal) && payload.EndsWith("\"}", StringComparison.Ordinal)
                    && Guid.TryParseExact(payload[verifyPrefix.Length..^2], "N", out var marker))
                    editorVerify = marker.ToString("N");
                editorTrial = editorVerify != null || payload == """{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"editor":true}""";
                if (editorTrial) Entry.Factory = closeClient = true;
                bool factoryHearing = payload == """{"profile":"SPTRaidTest","map":"factory4_day","raids":2,"close":true,"hearing":true}""";
                Entry.Factory |= factoryHearing;
                hearingTrial = factoryHearing || payload == """{"profile":"SPTRaidTest","map":"Interchange","raids":2,"close":true,"hearing":true}""";
                closeClient |= hearingTrial;
#endif
                if (!closeClient && payload != """{"profile":"SPTRaidTest","map":"Interchange","raids":2}""")
                {
                    Finish("rejected");
                    return;
                }
                if (!Entry.LocalMatchingInstalled()) { Finish("missing-singleplayer-patches"); return; }
                reader = new StreamReader(File.Open(capture, FileMode.Open, FileAccess.Read, FileShare.ReadWrite));
                phase = Phase.Menu;
                deadline = now + 180000;
                Record("accepted");
            }
            if (now > deadline) { Finish("timeout"); return; }
            while (reader!.ReadLine() is { } line)
            {
                using var record = JsonDocument.Parse(line);
                var row = record.RootElement;
                var kind = row.GetProperty("kind").GetString();
                var data = row.GetProperty("data");
                if (kind == "menu" && disposed && row.GetProperty("world").GetInt32() == 2) finalMenu = true;
                if (kind is "error" or "hook_error") { Finish("observer-error"); return; }
                if (kind == "world" && (phase != Phase.Raid || row.GetProperty("world").GetInt32() != raid))
                {
                    Finish("unexpected-world");
                    return;
                }
                if (kind == "map")
                {
                    mapped = string.Equals(data.GetProperty("map").GetString(), Entry.MapId, StringComparison.OrdinalIgnoreCase);
                    if (!mapped) { Finish("unexpected-map"); return; }
                }
                if (kind == "ticks" && phase == Phase.Raid && mapped &&
                    data.GetProperty("status").GetString() == "Started" && data.GetProperty("player").GetBoolean() &&
                    data.GetProperty("active").GetInt32() > 0 && data.GetProperty("updates").GetInt32() > 0 &&
                    data.GetProperty("worldTicks").GetInt32() > 0 && data.GetProperty("hookTicks").GetInt32() > 0 &&
                    data.GetProperty("controllerTicks").GetInt32() > 0) samples++;
                if (kind == "world_end")
                {
                    if (phase != Phase.Results || !data.GetProperty("disposed").GetBoolean())
                    {
                        Finish("unexpected-exit");
                        return;
                    }
                    disposed = true;
                    Record("disposed");
                }
            }
            if (phase == Phase.Raid)
            {
                if ((encounters || longRun) && samples > 0 && !protectedObserver)
                {
                    var (_, observer) = Exit.TestRaid();
                    observer.ActiveHealthController.SetDamageCoeff(0f);
                    protectedObserver = true;
                    Record("test-pmc damage-coefficient=0");
                }
                if (Entry.Factory && !sampledMesh && samples >= 2)
                {
                    RecordMesh();
                    sampledMesh = true;
                }
#if SAIN_PROBE
                if ((encounters || longRun) && samples > 0) ObserveCombat();
#endif
                if (encounters && (samples < 3 || !EncounterStep())) return;
#if SAIN_PROBE
                if (hearingTrial)
                {
                    if (samples >= 2 && cues == 0) PlayCue(1.125f);
                    else if (samples >= 5 && cues == 1) PlayCue(423.125f);
                }
#endif
                if (samples < (longRun ? 90 : 10)) return;
                display?.Check(Record);
                phase = Phase.Results;
                previous = null;
                deadline = now + 120000;
                Record("leave");
                Exit.EndRaid();
                return;
            }
            var screen = EftScreenManager._instance?.CurrentScreenController?.ScreenType.ToString();
            if (screen != lastScreen)
            {
                lastScreen = screen;
                Record($"screen {screen}");
                if (phase == Phase.Entry && Entry.Describe() is { } info) Record(info);
            }
            if (phase == Phase.Results && !disposed) return;
            if (phase == Phase.Menu && !selected && Entry.SelectMode() is { } select)
            {
                selected = true;
                Record(select);
                return;
            }
            if (phase is Phase.Menu or Phase.Results && Entry.Ready())
            {
#if SAIN_PROBE
                if (changedScavs) SetVanillaScavs(false);
#endif
                if (raid == 2 && !finalMenu) return;
                if (raid == 2 && closeClient)
                {
                    if (exitAfter == 0) exitAfter = now + 15000;
                    if (now < exitAfter) return;
                }
                if (display?.WindowReady(Record) == false) return;
#if SAIN_PROBE
                if (raid == 0 && editorTrial && !EditorStep(editorVerify)) return;
#endif
                display?.Check(Record);
                if (raid == 2)
                {
                    if (Singleton<GameWorld>.Instance != null) { Finish("unexpected-world"); return; }
                    if (closeClient) Record("quit-from-menu");
                    Finish("complete");
                    return;
                }
                phase = Phase.Entry;
                raid++;
#if SAIN_PROBE
                combat.Clear();
                if (hearingTrial || (scavPair && raid == 2))
                {
                    cues = 0;
                    SetVanillaScavs(true);
                }
#endif
                samples = 0;
                protectedObserver = false;
                sampledMesh = false;
                mapped = disposed = false;
                previous = null;
                deadline = now + 60000;
                Record("menu");
                next = now + 2000;
                return;
            }
            string? step = phase switch
            {
                Phase.Entry => Entry.Step(previous),
                Phase.Results => Exit.Step(previous),
                _ => null
            };
            if (step == null) return;
            previous = step;
            Record(step);
            if (step == "raid-ready")
            {
                phase = Phase.Raid;
                deadline = now + 300000;
            }
        }
        catch (Exception error)
        {
            phase = Phase.Done;
            Log.LogError($"Driver stopped: {error.GetType().Name} in {error.TargetSite?.Name}");
            if (error is InvalidOperationException && error.TargetSite?.DeclaringType?.Assembly == typeof(Driver).Assembly)
                Log.LogError(error.Message);
            try { Finish($"error {error.GetType().Name} {error.TargetSite?.Name}"); }
            catch (IOException) { }
        }
    }
}

internal sealed class DriverLoop(IntPtr pointer) : MonoBehaviour(pointer)
{
    internal Driver? Driver;
    private void Update() => Driver?.Update();
}

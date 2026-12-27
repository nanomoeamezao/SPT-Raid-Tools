using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using Comfort.Common;
using EFT;
using EFT.UI;
using EFT.UI.Screens;
using HarmonyLib;
using Il2CppInterop.Runtime.Injection;
using UnityEngine;
using Stopwatch = System.Diagnostics.Stopwatch;

namespace RaidObserver;

[BepInPlugin("local.spt.raidobserver", "Raid Observer", "0.1.1")]
[BepInDependency("com.sptushonka.core", "5.0.0")]
[BepInProcess("EscapeFromTarkov.exe")]
public sealed partial class Observer : BasePlugin
{
    private readonly Dictionary<nint, (int Id, EBotState State)> bots = [];
    private readonly HashSet<nint> seen = [];
    private readonly HashSet<int> dead = [];
    private readonly List<(int Id, int Frame)> deaths = [];
    private readonly List<double> frames = [];
    private long previousTick;
    private StreamWriter output = null!;
    private long nextPoll, nextReport;
    private int world, nextBot, updates, worldTicks;
    private static int hookTicks, controllerTicks;
    private static nint worldPtr, controllerPtr;
    private static bool disposeHook;
    private static Observer? instance;
    private bool inMenu, disposeEvent;
    private Il2CppSystem.Action? onDispose;
    private string? map;

    public override void Load()
    {
        var directory = Directory.CreateDirectory(Path.Combine(BepInEx.Paths.BepInExRootPath, "RaidObserver"));
        var path = Path.Combine(directory.FullName, $"{DateTime.UtcNow:yyyyMMdd-HHmmss-fff}-{Environment.ProcessId}.jsonl");
        output = new StreamWriter(File.Open(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read)) { AutoFlush = true };
        Log.LogInfo($"Recording to {path}");
        var harmony = new Harmony("local.spt.raidobserver");
        bool deathHook = Watch(typeof(BotOwner), "OnDied", nameof(BotDied), optional: true);
        Write("loaded", new { timingVersion = 2, deathHook });
        instance = this;
        Watch(typeof(GameWorld), nameof(GameWorld.DoWorldTick), nameof(WorldTick));
        Watch(typeof(BotsController), nameof(BotsController.UpdateByUnity), nameof(ControllerTick));
        Watch(typeof(GameWorld), nameof(GameWorld.Dispose), nameof(WorldDisposed));
        try { StartProbe(path, harmony); }
        catch (Exception error)
        {
            Write("hook_error", new { target = "probe", error = error.GetType().Name });
            Log.LogError($"Could not start probe: {error.Message}");
            return;
        }
        ClassInjector.RegisterTypeInIl2Cpp<Heartbeat>();
        AddComponent<Heartbeat>().Observer = this;

        bool Watch(Type type, string target, string callback, bool optional = false)
        {
            try
            {
                harmony.Patch(AccessTools.Method(type, target), postfix: new HarmonyMethod(typeof(Observer), callback));
                return true;
            }
            catch (Exception error)
            {
                if (!optional) Write("hook_error", new { target, error = error.GetType().Name });
                Log.LogError($"Could not observe {target}: {error.GetType().Name}");
                return false;
            }
        }
    }

    private static void WorldTick(GameWorld __instance)
    {
        if (__instance.Pointer == worldPtr) hookTicks++;
    }

    private static void ControllerTick(BotsController __instance)
    {
        if (__instance.Pointer == controllerPtr) controllerTicks++;
    }

    private static void WorldDisposed(GameWorld __instance)
    {
        if (worldPtr != 0 && __instance.Pointer == worldPtr) disposeHook = true;
    }

    private static void BotDied(BotOwner __instance)
    {
        if (worldPtr == 0 || disposeHook || instance is not { disposeEvent: false } observer
            || !observer.bots.TryGetValue(__instance.Pointer, out var bot) || bot.State != EBotState.Active
            || !__instance.IsDead || !observer.dead.Add(bot.Id)) return;
        observer.deaths.Add((bot.Id, Time.frameCount));
    }

    private void Write(string kind, object? data = null, int? eventFrame = null) =>
        output.WriteLine(JsonSerializer.Serialize(new { utc = DateTime.UtcNow, frame = eventFrame ?? Time.frameCount, world, kind, data }));

    private static long PrivateMiB()
    {
        using var process = System.Diagnostics.Process.GetCurrentProcess();
        return process.PrivateMemorySize64 >> 20;
    }

    internal void Update()
    {
        updates++;
        if (previousTick != 0)
        {
            long tick = Stopwatch.GetTimestamp();
            frames.Add(Math.Round(Stopwatch.GetElapsedTime(previousTick, tick).TotalMilliseconds, 3));
            previousTick = tick;
        }
        long now = Environment.TickCount64;
        if (now < nextPoll) return;
        nextPoll = now + 250;
        try
        {
            foreach (var (id, frame) in deaths) Write("bot_death", new { id }, frame);
            deaths.Clear();
            Poll(now);
        }
        catch (Exception error)
        {
            Log.LogWarning($"Observer poll failed: {error.GetType().Name}");
            nextPoll = now + 5000;
            try { Write("error", new { error = error.GetType().Name }); }
            catch (Exception) { nextPoll = long.MaxValue; }
        }
    }

    private void Poll(long now)
    {
        var current = Singleton<GameWorld>.Instance;
        if (worldPtr != 0 && (current == null || current.Pointer != worldPtr))
        {
            previousTick = 0;
            frames.Clear();
            EndProbeWorld();
            Write("world_end", new { disposed = disposeHook || disposeEvent, disposeHook, disposeEvent,
                eventCleared = GameWorld.OnDisposeField == null, tracked = bots.Count });
            if (onDispose != null) GameWorld.remove_OnDispose(onDispose);
            onDispose = null;
            bots.Clear();
            dead.Clear();
            worldPtr = controllerPtr = 0;
            disposeHook = disposeEvent = false;
        }

        if (current == null)
        {
            var manager = EftScreenManager._instance;
            var menu = manager?.CurrentScreenController?.TryCast<MenuScreen.MainMenuScreenController>()?.Screen;
            bool ready = menu != null && menu.isActiveAndEnabled && !menu._inGameScreenStatus
                && manager!.CheckCurrentScreen(EEftScreenType.MainMenu)
                && menu._playButton is { isActiveAndEnabled: true, Interactable: true };
            if (ready && !inMenu) Write("menu", new { privateMiB = PrivateMiB() });
            inMenu = ready;
            return;
        }

        inMenu = false;
        if (worldPtr == 0)
        {
            if (current.TryCast<ClientLocalGameWorld>() == null || current.TryCast<HideoutGameWorld>() != null
                || current.TryCast<NarrateGameWorld>() != null) return;
            worldPtr = current.Pointer;
            int id = ++world;
            map = null;
            nextBot = updates = worldTicks = hookTicks = controllerTicks = 0;
            nextReport = now + 1000;
            Write("world", new { instance = current.GetInstanceID() });
            onDispose = (Action)(() => { if (world == id && worldPtr != 0) disposeEvent = true; });
            GameWorld.add_OnDispose(onDispose);
            current.OnBeforeWorldTick += _ => { if (world == id && worldPtr != 0) worldTicks++; };
        }
        if (disposeEvent || disposeHook) return;
        if (map == null && !string.IsNullOrWhiteSpace(current.LocationId))
        {
            map = current.LocationId;
            Write("map", new { map });
        }

        var controller = Singleton<IBotGame>.Instance?.BotsController;
        controllerPtr = controller?.Pointer ?? 0;
        var roster = controller?.Bots?.BotOwners;
        int active = 0;
        if (roster != null)
        {
            seen.Clear();
            foreach (BotOwner bot in roster)
            {
                if (bot == null || !seen.Add(bot.Pointer)) continue;
                var state = bot.BotState;
                if (state == EBotState.Active) active++;
                if (!bots.TryGetValue(bot.Pointer, out var previous) || previous.State != state)
                {
                    int id = previous.Id == 0 ? ++nextBot : previous.Id;
                    bots[bot.Pointer] = (id, state);
                    Write("bot", new { id, role = bot.Role.ToString(), state = state.ToString() });
                }
                if (state == EBotState.Active && (now >= nextReport || ForOwner(bot.Pointer).Polls < 2))
                    SampleBot(bot, bots[bot.Pointer].Id);
            }
            foreach (var (pointer, bot) in bots)
            {
                if (seen.Contains(pointer)) continue;
                bots.Remove(pointer);
                Write("left", new { id = bot.Id });
            }
        }
        if (now < nextReport) return;
        var game = Singleton<AbstractGame>.Instance?.TryCast<LocalGame>();
        bool measuring = game?.Status == GameStatus.Started && current.MainPlayer != null && (active > 0 || previousTick != 0);
        long? privateMiB = null;
        if (measuring)
        {
            privateMiB = PrivateMiB();
            if (previousTick == 0) previousTick = Stopwatch.GetTimestamp();
        }
        else previousTick = 0;
        Write("ticks", new { updates, worldTicks, hookTicks, controllerTicks, active,
            privateMiB, frameMs = measuring ? frames : null,
            status = game?.Status.ToString(), player = current.MainPlayer != null });
        frames.Clear();
        updates = worldTicks = hookTicks = controllerTicks = 0;
        nextReport = now + 1000;
    }
}

internal sealed class Heartbeat(IntPtr pointer) : MonoBehaviour(pointer)
{
    internal Observer? Observer;
    private void Update() => Observer?.Update();
}

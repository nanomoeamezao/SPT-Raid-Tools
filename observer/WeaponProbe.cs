using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using EFT;
using HarmonyLib;
using UnityEngine;
using Utility = EFT.Player.FirearmController.UtilityOperation;

namespace RaidObserver;

public sealed partial class Observer
{
    private sealed partial class Stats
    {
        internal int Polls;
        public int UtilityUpdates { get; set; }
        public List<string> UtilityErrors { get; } = [];
        public List<string> MagazineEvents { get; } = [];
        public string Role { get; set; } = "";
        public int Id { get; set; }
        public List<object> Animation { get; } = [];
    }

    private static readonly Dictionary<nint, Stats> counts = [];
    private static Utility? currentUtility;
    private static int unassignedErrors;
    private Application.LogCallback? logCallback;
    private string probePath = null!;

    partial void StartSain(Harmony harmony);
    static partial void SampleSain(BotOwner bot, Stats stats);
    partial void EndSain(ref bool written);

    private void StartProbe(string path, Harmony harmony)
    {
        probePath = Path.ChangeExtension(path, ".weapons");
        StartSain(harmony);
        harmony.Patch(AccessTools.Method(typeof(Utility), nameof(Utility.Update)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(EnterUtility)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(LeaveUtility)));
        harmony.Patch(AccessTools.Method(typeof(Player.FirearmController), nameof(Player.FirearmController.CheckAmmo)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(ControllerCheck)));
        harmony.Patch(AccessTools.Method(typeof(Utility), nameof(Utility.OnUtilityOperationStartEvent)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(UtilityEvent)));
        logCallback = (Action<string, string, LogType>)UtilityError;
        Application.add_logMessageReceived(logCallback);
    }

    private static void Magazine(Player? player, string action)
    {
        if (worldPtr == 0 || player?.AIData?.BotOwner is not { } owner) return;
        var stats = ForOwner(owner.Pointer);
        stats.MagazineEvents.Add($"{Time.frameCount} {action}");
        stats.Animation.Add(new {
            frame = Time.frameCount, action,
            invisible = owner.BotCullingState?.ShouldBeInvisible,
            camera = player.IsVisibleToCamera, arms = (player.EnabledAnimators & Player.EAnimatorMask.Arms) != 0,
            update = player.BodyUpdateMode.ToString()
        });
    }

    private static void ControllerCheck(Player.FirearmController __instance) => Magazine(__instance._player, "controller");

    private static void UtilityEvent(Utility __instance)
    {
        if (__instance._utilityOperationType == Utility.EUtilityType.CheckMagazine) Magazine(__instance.Player, "event");
    }

    private static void EnterUtility(Utility __instance)
    {
        currentUtility = __instance;
        if (__instance.Player?.AIData?.BotOwner is { } owner && counts.TryGetValue(owner.Pointer, out var stats))
            stats.UtilityUpdates++;
    }

    private static void LeaveUtility() => currentUtility = null;

    private static void UtilityError(string message, string stack, LogType type)
    {
        if (type != LogType.Error || !message.StartsWith("UtilityOperationEvent not found", StringComparison.Ordinal)) return;
        if (currentUtility?.Player?.AIData?.BotOwner is { } owner && counts.TryGetValue(owner.Pointer, out var stats))
        {
            stats.UtilityErrors.Add(currentUtility._utilityOperationType.ToString());
            if (currentUtility._utilityOperationType == Utility.EUtilityType.CheckMagazine)
                Magazine(currentUtility.Player, "error");
        }
        else unassignedErrors++;
    }

    private static Stats ForOwner(nint key)
    {
        if (!counts.TryGetValue(key, out var stats)) counts[key] = stats = new();
        return stats;
    }

    private static void SampleBot(BotOwner bot, int id)
    {
        var stats = ForOwner(bot.Pointer);
        stats.Role = bot.Role.ToString();
        stats.Id = id;
        stats.Polls++;
        SampleSain(bot, stats);
    }

    private void EndProbeWorld()
    {
        bool written = false;
        EndSain(ref written);
        if (!written)
        {
            var result = new { world, frame = Time.frameCount, unassignedErrors,
                bots = counts.Values.Where(x => x.Id != 0).OrderBy(x => x.Id).ToArray() };
            File.AppendAllText(probePath, JsonSerializer.Serialize(result) + "\n");
        }
        counts.Clear();
        unassignedErrors = 0;
        currentUtility = null;
    }
}

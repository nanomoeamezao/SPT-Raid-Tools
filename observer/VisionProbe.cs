using System;
using EFT;
using HarmonyLib;

namespace RaidObserver;

public sealed partial class Observer
{
    private sealed partial class Stats
    {
        public VisionStats Vision { get; } = new();
    }

    private sealed class Coefficient
    {
        public int Zero { get; private set; }
        public int One { get; private set; }
        public int Invalid { get; private set; }
        public float? Min { get; private set; }
        public float? Max { get; private set; }

        public void Record(float value)
        {
            if (!float.IsFinite(value)) { Invalid++; return; }
            if (value == 0) Zero++;
            if (value == 1) One++;
            if (Min == null || value < Min) Min = value;
            if (Max == null || value > Max) Max = value;
        }
    }

    private sealed class VisionStats
    {
        public int RegistrationSamples { get; set; }
        public int Registered { get; set; }
        public int VanillaLooks { get; set; }
        public int WeatherCalls { get; set; }
        public int OriginalWeather { get; set; }
        public Coefficient Weather { get; } = new();
        public Coefficient Rain { get; } = new();
        public Coefficient Fog { get; } = new();
        public int Lines { get; set; }
        public int SkippedLines { get; set; }
        public int ClearLines { get; set; }
        public int SkippedClear { get; set; }
        public int SpeedChanges { get; set; }
        public int SkippedChanges { get; set; }
        public int InvalidSpeeds { get; set; }
        public int SightGains { get; set; }
        public int SightLosses { get; set; }
        public int GoalSamples { get; set; }
        public int VisibleGoalSamples { get; set; }
        public int GoalStarts { get; set; }
        private bool hadGoal;

        public void SampleGoal(EnemyInfo? goal)
        {
            if (goal != null)
            {
                if (!hadGoal) GoalStarts++;
                GoalSamples++;
                if (goal._IsVisible_k__BackingField) VisibleGoalSamples++;
            }
            hadGoal = goal != null;
        }
    }

    private static void StartVision(Harmony harmony)
    {
        harmony.Patch(AccessTools.Method(typeof(LookSensor), nameof(LookSensor.UpdateLook)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(VanillaLook)));
        harmony.Patch(AccessTools.Method(typeof(EnemyInfo), nameof(EnemyInfo.GetWeatherK)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(AfterWeather)));
        harmony.Patch(AccessTools.Method(typeof(EnemyPartVision), nameof(EnemyPartVision.CheckLineOfSight)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(BeforeLine)) { priority = Priority.First },
            postfix: new HarmonyMethod(typeof(Observer), nameof(AfterLine)));
        harmony.Patch(AccessTools.Method(typeof(EnemyInfo), nameof(EnemyInfo.SetVisible)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(BeforeSight)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(AfterSight)));
    }

    private static void SampleVision(BotOwner bot, Stats stats)
    {
        var vision = stats.Vision;
        if (bot.LookSensor?.TryCast<IAITaskUpdatable>() is { } sensor &&
            bot.BotsController?.AiTaskManager?._disposeInfoPerUpdatable is { } tasks)
        {
            if (tasks.ContainsKey(sensor)) vision.Registered++;
            vision.RegistrationSamples++;
        }
        vision.SampleGoal(bot.Memory?._goalEnemy);
    }

    private static void VanillaLook(LookSensor __instance)
    {
        if (__instance._botOwner is { } owner && counts.TryGetValue(owner.Pointer, out var stats))
            stats.Vision.VanillaLooks++;
    }

    private static void AfterWeather(EnemyInfo __instance, bool __runOriginal, float __result, float rainK, float fogK)
    {
        if (__instance._Owner_k__BackingField is not { } owner || !counts.TryGetValue(owner.Pointer, out var stats)) return;
        var vision = stats.Vision;
        vision.WeatherCalls++;
        if (__runOriginal) vision.OriginalWeather++;
        vision.Weather.Record(__result);
        vision.Rain.Record(rainK);
        vision.Fog.Record(fogK);
    }

    private static void BeforeLine(float visibilityChangeSpeedK, out float __state) => __state = visibilityChangeSpeedK;

    private static void AfterLine(EnemyPartVision __instance, BotOwner owner, float visibilityChangeSpeedK,
        float __state, bool __runOriginal)
    {
        if (owner == null || !counts.TryGetValue(owner.Pointer, out var stats)) return;
        var vision = stats.Vision;
        vision.Lines++;
        if (!__runOriginal) vision.SkippedLines++;
        if (__instance._HasLineOfSight_k__BackingField)
        {
            vision.ClearLines++;
            if (!__runOriginal) vision.SkippedClear++;
        }
        if (!float.IsFinite(__state) || !float.IsFinite(visibilityChangeSpeedK)) vision.InvalidSpeeds++;
        if (!__state.Equals(visibilityChangeSpeedK))
        {
            vision.SpeedChanges++;
            if (!__runOriginal) vision.SkippedChanges++;
        }
    }

    private static void BeforeSight(EnemyInfo __instance, out bool __state) => __state = __instance._IsVisible_k__BackingField;

    private static void AfterSight(EnemyInfo __instance, bool __state)
    {
        bool visible = __instance._IsVisible_k__BackingField;
        if (visible == __state || __instance._Owner_k__BackingField is not { } owner ||
            !counts.TryGetValue(owner.Pointer, out var stats)) return;
        if (visible) stats.Vision.SightGains++;
        else stats.Vision.SightLosses++;
    }
}

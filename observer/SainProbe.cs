using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using BepInEx;
using EFT;
using HarmonyLib;
using SAIN;
using SAIN.Classes.Bot.Sense.Hearing;
using SAIN.Components;
using SAIN.Components.BotController;
using SAIN.Preset.Server;
using SAIN.SAINComponent.Classes.WeaponFunction;
using UnityEngine;

namespace RaidObserver;

[BepInDependency("me.sol.sain")]
public sealed partial class Observer
{
    private sealed class Cue
    {
        public int Received { get; set; }
        public int Vanilla { get; set; }
        public int Heard { get; set; }
        public int Sain { get; set; }
    }

    private sealed partial class Stats
    {
        public int Adds { get; set; }
        public int Updates { get; set; }
        public int Disposals { get; set; }
        public int VanillaSounds { get; set; }
        public int BeforeActivation { get; set; }
        public int AfterRemoval { get; set; }
        public int SoundCallbacks { get; set; }
        public int SainInputs { get; set; }
        public int SainSounds { get; set; }
        public int Samples { get; set; }
        public string? Personality { get; set; }
        public int PersonalitySamples { get; set; }
        public int PersonalityChanges { get; set; }
        public int PersonalityMismatches { get; set; }
        public int Mismatches { get; set; }
        public int ManagedFirearms { get; set; }
        public int NativeFirearms { get; set; }
        public int LiveMuzzles { get; set; }
        public int TransformMuzzles { get; set; }
        public int TransformFallbacks { get; set; }
        public int RootFallbacks { get; set; }
        public bool Excluded { get; set; }
        public Cue Weak { get; } = new();
        public Cue Loud { get; } = new();
        public Cue? Match(float range) => range switch { 1.125f => Weak, 423.125f => Loud, _ => null };
        public HashSet<string> Layers { get; } = [];
    }

    partial void StartMixer();
    private static readonly bool directHearing = typeof(SAINPlugin).Assembly.GetName().Version?.Major == 5;
    private static BotSpawnController? observedSpawn;
    static partial void SampleMixer(BotOwner bot, Stats stats);
    partial void EndMixer(ref object? report);

    partial void StartSain(Harmony harmony)
    {
        StartMixer();
        StartVision(harmony);
        harmony.Patch(AccessTools.Method(typeof(SAIN.Classes.PlayerTransformClass), "ManualUpdate"),
            postfix: new HarmonyMethod(typeof(Observer), nameof(TransformUpdated)));
        harmony.Patch(AccessTools.Method(typeof(BotSpawnController), "OnBotActivated"),
            postfix: new HarmonyMethod(typeof(Observer), nameof(Added)));
        harmony.Patch(AccessTools.Method(typeof(BotComponent), nameof(BotComponent.ManualUpdate)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(Updated)));
        harmony.Patch(AccessTools.Method(typeof(BotHearingSensor), nameof(BotHearingSensor.OnSoundPlayedInner)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(VanillaSound)));
        harmony.Patch(AccessTools.Method(typeof(BotHearingSensor), nameof(BotHearingSensor.OnSoundPlayed)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(SoundCallback)));
        harmony.Patch(AccessTools.Method(typeof(BotHearingSensor), nameof(BotHearingSensor.SoundHeared)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(SoundHeard)));
        if (directHearing)
            harmony.Patch(AccessTools.Method(typeof(HearingInput), nameof(HearingInput.CheckAddSoundToCache)),
                prefix: new HarmonyMethod(typeof(Observer), nameof(DirectSound)));
        harmony.Patch(AccessTools.Method(typeof(Firemode), "TryCheckWeapon"),
            prefix: new HarmonyMethod(typeof(Observer), nameof(BeforeCheck)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(AfterCheck)));
#if COMBAT_PROBE
        StartCombat(harmony);
        StartShots(Path.ChangeExtension(probePath, ".jsonl"), harmony);
        StartSounds(harmony);
#endif
    }

    private static void BeforeCheck(float ___CheckMagTimer, out float __state) => __state = ___CheckMagTimer;

    private static void AfterCheck(Player __0, float ___CheckMagTimer, float __state)
    {
        if (___CheckMagTimer != __state) Magazine(__0, "sain");
    }

    private static void Added(BotComponent __0)
    {
        var stats = ForOwner(__0.BotOwner.Pointer);
        stats.Adds++;
        __0.OnDispose += () => stats.Disposals++;
        __0.Hearing.OnEnemySoundHeard += (sound, _) =>
        {
            stats.SainSounds++;
#if COMBAT_PROBE
            HeardCue(stats.Id, sound);
#endif
            if (sound.IsGunShot && !sound.IsAI && stats.Match(sound.Sound.Range) is { } cue) cue.Sain++;
        };
    }

    private static void DirectSound(HearingInput __instance, SAIN.Components.PlayerComponentSpace.SoundEvent __0)
    {
        if (__instance.BotOwner is not { } owner || !counts.TryGetValue(owner.Pointer, out var stats)) return;
        stats.SainInputs++;
        if (__0.IsGunShot && __0.PlayerComponent?.Player?.IsYourPlayer == true && stats.Match(__0.Range) is { } cue)
            cue.Received++;
    }

    private static void VanillaSound(BotHearingSensor __instance, IPlayer __0, float __2, AISoundType __3)
    {
        if (__instance._botOwner is { } owner && counts.TryGetValue(owner.Pointer, out var stats))
        {
            stats.VanillaSounds++;
            if (stats.Disposals != 0) stats.AfterRemoval++;
            else if (stats.Adds == 0) stats.BeforeActivation++;
            if (__3 == AISoundType.gun && stats.Match(__2) is { } cue && __0?.IsYourPlayer == true) cue.Vanilla++;
        }
    }

    private static void SoundCallback(BotHearingSensor __instance, IPlayer __0, float __2, AISoundType __3)
    {
        if (__instance._botOwner is { } owner && counts.TryGetValue(owner.Pointer, out var stats))
        {
            stats.SoundCallbacks++;
            if (__3 == AISoundType.gun && stats.Match(__2) is { } cue && __0?.IsYourPlayer == true) cue.Received++;
        }
    }

    private static void SoundHeard(BotHearingSensor __instance, IPlayer __0, float __2, bool __3, AISoundType __4)
    {
        if (__3 && __4 == AISoundType.gun && __instance._botOwner is { } owner &&
            counts.TryGetValue(owner.Pointer, out var stats) && stats.Match(__2) is { } cue &&
            __0?.IsYourPlayer == true) cue.Heard++;
    }

    private static void Updated(BotComponent __instance)
    {
        if (__instance.BotOwner is { } owner) ForOwner(owner.Pointer).Updates++;
    }

    private static void TransformUpdated(SAIN.Classes.PlayerTransformClass __instance, Player __0, bool __1)
    {
        if (!__1 || __0.AIData?.BotOwner is not { } owner || !counts.TryGetValue(owner.Pointer, out var stats)
            || stats.Adds == 0 || stats.Disposals != 0
            || __0.HandsController?.TryCast<Player.FirearmController>()?.CurrentFireport is not { } muzzle) return;
        var weapon = __instance.WeaponData;
        if ((muzzle.position - weapon.WeaponRoot).sqrMagnitude <= 0.0001f) return;
        stats.TransformMuzzles++;
        if (weapon.FirePort == weapon.WeaponRoot) stats.TransformFallbacks++;
    }

    static partial void SampleSain(BotOwner bot, Stats stats)
    {
        stats.Samples++;
        stats.Excluded = SAINEnableClass.IsBotExcluded(bot);
        SampleVision(bot, stats);
        var attached = bot.gameObject.GetComponents<BotComponent>();
        var spawn = BotSpawnController.Instance;
        observedSpawn ??= spawn;
        var registered = spawn?.GetSAIN(bot);
#if COMBAT_PROBE
        SampleCombat(bot, stats, registered);
#endif
        SampleMixer(bot, stats);
        if (registered?.Info is { } info)
        {
            stats.PersonalitySamples++;
            var current = info.Personality.ToString();
            if (stats.Personality != null && stats.Personality != current) stats.PersonalityChanges++;
            stats.Personality = current;
            var preset = SAINPlugin.LoadedPreset.PersonalityManager.PersonalityDictionary;
            if (!preset.TryGetValue(info.Personality, out var settings) || settings == null ||
                !ReferenceEquals(info.PersonalitySettingsClass, settings))
                stats.PersonalityMismatches++;
        }
        var player = bot.GetPlayer;
        var hands = player?.HandsController;
        if (hands is Player.FirearmController) stats.ManagedFirearms++;
        if (hands?.TryCast<Player.FirearmController>() is { } firearm)
        {
            stats.NativeFirearms++;
            if (registered != null && player?.WeaponRoot != null && firearm.CurrentFireport != null &&
                (firearm.CurrentFireport.position - player.WeaponRoot.position).sqrMagnitude > 0.0001f)
            {
                stats.LiveMuzzles++;
                var weapon = registered.Transform.WeaponData;
                if (weapon.FirePort == weapon.WeaponRoot) stats.RootFallbacks++;
            }
        }
        if (stats.Excluded ? attached.Length != 0 || registered != null :
            attached.Length != 1 || registered == null || attached[0].Pointer != registered.Pointer)
            stats.Mismatches++;
        if (registered != null) stats.Layers.Add(registered.ActiveLayer.ToString());
    }

    partial void EndSain(ref bool written)
    {
#if COMBAT_PROBE
        EndCombat();
        EndShots();
        EndSounds();
#endif
        var spawn = observedSpawn;
        observedSpawn = null;
        object? mixer = null;
        EndMixer(ref mixer);
        var result = new {
            mixer,
            directHearing,
            world, frame = Time.frameCount, preset = SAINPlugin.LoadedPreset?.Info?.Name,
            vanillaScavs = SAINPlugin.LoadedPreset?.GlobalSettings.General.VanillaBots.VanillaScavs,
            unassignedErrors,
            defaults = PresetSync.ServerDefaults().Count, socket = PresetSyncWebSocket.Instance?.Connected,
            worldReleased = GameWorldComponent.Instance == null,
            dictionary = spawn?.BotDictionary.Count, activeSet = spawn?.SAINBots.Count,
            groups = spawn?.BotGroup1.Count + spawn?.BotGroup2.Count,
            bots = counts.Values.OrderBy(x => x.Id).ToArray()
        };
        File.AppendAllText(Path.ChangeExtension(probePath, ".sain"), JsonSerializer.Serialize(result) + "\n");
        written = true;
    }
}

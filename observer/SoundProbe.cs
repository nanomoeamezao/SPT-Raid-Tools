using System;
using System.IO;
using System.Text.Json;
using CommonAssets.Scripts.Audio;
using EFT;
using HarmonyLib;
using SAIN;
using SAIN.Components.PlayerComponentSpace;
using SAIN.Preset.Shared.Enums;
using UnityEngine;

namespace RaidObserver;

public sealed partial class Observer
{
    private static StreamWriter sounds = null!;
    private static bool soundError;

    private void StartSounds(Harmony harmony)
    {
        sounds = new StreamWriter(Path.ChangeExtension(probePath, ".sounds"));
        WatchSound(typeof(MovementContext), nameof(MovementContext.OnBreach), nameof(BreachPlayed));
        WatchSound(typeof(WeaponSoundPlayer), nameof(WeaponSoundPlayer.PlayAimingSound), nameof(AimPlayed));
        WatchSound(typeof(Player), nameof(Player.UpdateStepSourceRolloff), nameof(StepPlayed));
        WatchSound(typeof(PlayerComponent), "AddCachedAISoundEvent", nameof(SoundDispatched));
        WatchSound(typeof(BotGrenadeController), nameof(BotGrenadeController.DoThrow), nameof(ThrowDecision));
        WatchSound(typeof(Grenade), nameof(Grenade.SetThrowForce), nameof(GrenadeReleased));
        WatchSound(typeof(Grenade), nameof(Grenade.OnCollisionHandler), nameof(GrenadeBounced));
        WatchSound(typeof(SAIN.Components.GrenadeController), "GrenadeCollided", nameof(CollisionNotified));

        void WatchSound(Type type, string name, string handler) =>
            harmony.Patch(AccessTools.Method(type, name), postfix: new HarmonyMethod(typeof(Observer), handler) { priority = Priority.Last });
    }

    private static void SoundRecord(Func<object?> read)
    {
        if (soundError || worldPtr == 0 || disposeHook || instance is not { disposeEvent: false } observer) return;
        try
        {
            if (read() is { } data)
                sounds.WriteLine(JsonSerializer.Serialize(new { observer.world, frame = Time.frameCount, time = Time.time, data }));
        }
        catch (Exception error)
        {
            soundError = true;
            observer.Log.LogError($"Sound probe failed: {error}");
        }
    }

    private static void BreachPlayed(MovementContext __instance, bool __runOriginal) =>
        SoundRecord(() => __runOriginal && __instance._player is { IsYourPlayer: true } p
            ? new { kind = "played", cue = "Door", position = Point(p.Position),
                range = SAINPlugin.LoadedPreset.GlobalSettings.Hearing.DOOR_KICK_SOUND_RANGE, volume = 1f } : null);

    private static void AimPlayed(WeaponSoundPlayer __instance, float __0, bool __runOriginal) =>
        SoundRecord(() => __runOriginal && __instance.playersBridge?.iPlayer is { IsYourPlayer: true } p
            ? new { kind = "played", cue = "GearSound", position = Point(p.Position),
                range = SAINPlugin.LoadedPreset.GlobalSettings.Hearing.BaseSoundRange_AimingandGearRattle, volume = __0 } : null);

    private static void StepPlayed(Player __instance, EAudioMovementState movementState, bool includeSpeedMult, bool __runOriginal) =>
        SoundRecord(() => __runOriginal && __instance.IsYourPlayer && includeSpeedMult && movementState == EAudioMovementState.Run
            ? new { kind = "played", cue = "FootStep", position = Point(__instance.Position),
                range = SAINPlugin.LoadedPreset.GlobalSettings.Hearing.BaseSoundRange_Footstep } : null);

    private static bool SelectedCue(SAINSoundType type) =>
        type is SAINSoundType.Door or SAINSoundType.GearSound or SAINSoundType.FootStep;

    private static void SoundDispatched(PlayerComponent __instance, SAINSoundType __0, Vector3 __1, float __2, float __3,
        bool __runOriginal) =>
        SoundRecord(() => __runOriginal && SelectedCue(__0) && __instance.Player?.IsYourPlayer == true
            ? new { kind = __instance.AISoundCachedEvents.Exists(e => e.TimeCreated == Time.time
                    && e.SoundType == __0 && e.Position == __1 && e.Range == __2) ? "sent" : "dropped",
                cue = __0.ToString(), position = Point(__1), range = __2, volume = __3 } : null);

    private static void HeardCue(int listener, AISoundData sound) =>
        SoundRecord(() => listener > 0 && SelectedCue(sound.SoundType) && sound.HeardPlayer?.IsYourPlayer == true
            ? new { kind = "heard", cue = sound.SoundType.ToString(), listener, position = Point(sound.Position),
                range = sound.Sound.Range, volume = sound.Sound.Volume, created = sound.Sound.TimeCreated } : null);

    private static void ThrowDecision(BotGrenadeController __instance, bool __result, bool __runOriginal) =>
        SoundRecord(() => __instance._owner is { } bot && counts.TryGetValue(bot.Pointer, out var stats) && stats.Id > 0
            ? new { kind = "throw", id = stats.Id, enabled = SAINPlugin.LoadedPreset.GlobalSettings.General.BotsUseGrenades,
                ran = __runOriginal, accepted = __result } : null);

    private static void GrenadeReleased(Grenade __instance, bool __runOriginal) =>
        SoundRecord(() => __runOriginal && __instance.Player?.iPlayer?.AIData?.BotOwner is { } bot
            && counts.TryGetValue(bot.Pointer, out var stats) && stats.Id > 0
            ? new { kind = "release", id = stats.Id, grenade = __instance.Id,
                enabled = SAINPlugin.LoadedPreset.GlobalSettings.General.BotsUseGrenades } : null);

    private static void GrenadeBounced(Grenade __instance, bool __runOriginal) =>
        SoundRecord(() => __runOriginal ? new { kind = "bounce", grenade = __instance.Id,
            until = __instance.IgnoreCollisionTrackingTimer } : null);

    private static void CollisionNotified(Grenade __0, float __1, bool __runOriginal) =>
        SoundRecord(() => __runOriginal ? new { kind = "collision", grenade = __0.Id, range = __1 } : null);

    private void EndSounds()
    {
        sounds.WriteLine(JsonSerializer.Serialize(new { world, frame = Time.frameCount, data = new { kind = "end", valid = !soundError } }));
        sounds.Flush();
        soundError = false;
    }
}

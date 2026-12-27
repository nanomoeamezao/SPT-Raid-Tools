using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text.Json;
using BepInEx;
using EFT;
using HarmonyLib;
using PlayerMovementController = SAIN.Classes.PlayerMovementController;
using SAIN.Components;
using SAIN.Components.BotController;
using SAIN.Components.PlayerComponentSpace;
using SAIN.SAINComponent.Classes.Mover;
using UnityEngine;
using Stopwatch = System.Diagnostics.Stopwatch;

namespace RaidObserver;

[BepInDependency("com.chazut.orbit", BepInDependency.DependencyFlags.SoftDependency)]
public sealed partial class Observer
{
    private static StreamWriter motion = null!;
    private static bool combatError;
    [ThreadStatic] private static Motion? currentMotion;

    private sealed partial class Stats
    {
        public HashSet<string> OrbitChoices { get; } = [];
    }

    private static void OrbitRead(BotOwner __0, string? __result)
    {
        if (worldPtr == 0 || disposeHook || instance!.disposeEvent || string.IsNullOrEmpty(__result)) return;
        try
        {
            if (__0 != null) ForOwner(__0.Pointer).OrbitChoices.Add(__result);
        }
        catch (Exception error) { CombatFailed(error); }
    }

    private static object? Support(Player player, Vector3 position)
    {
        if (!string.Equals(instance?.map, "factory4_day", StringComparison.OrdinalIgnoreCase)) return null;
        if (!(position.x is > 6 and < 20 && position.z is > 17 and < 27)
            && !(position.x is > -25 and < -16 && position.z is > -20 and < -5)) return null;
        bool hit = Physics.Raycast(position + Vector3.up * 0.45f, Vector3.down, out var floor, 1.5f,
            player.MovementContext.GroundMask, QueryTriggerInteraction.Ignore);
        return new {
            grounded = player.MovementContext.IsGrounded, state = player.MovementContext.CurrentState?.Name.ToString() ?? "",
            floor = hit ? floor.point.y : (float?)null, collider = hit ? floor.collider.name : null
        };
    }

    private sealed class Motion(BotOwner owner, string kind)
    {
        public readonly Motion? Parent = currentMotion;
        public readonly BotOwner Owner = owner;
        public readonly string Kind = kind;
        public readonly Vector3 Before = owner.GetPlayer.Position;
        public readonly object? BeforeSupport = Support(owner.GetPlayer, owner.GetPlayer.Position);
        public int Commands;
    }

    private void StartCombat(Harmony harmony)
    {
        motion = new StreamWriter(Path.ChangeExtension(probePath, ".combat"));
        var orbit = Type.GetType("Orbit.Sain.SainPersonality, ORBIT");
        if (orbit != null)
            harmony.Patch(AccessTools.Method(orbit, "GetBrainName", [typeof(BotOwner)]),
                postfix: new HarmonyMethod(typeof(Observer), nameof(OrbitRead)));
        foreach (var target in new[] { nameof(BotMover.MovePlayer), nameof(BotMover.NavMeshLinker),
                     nameof(BotMover.ManualFixedUpdate), nameof(BotMover.Teleport) })
            harmony.Patch(AccessTools.Method(typeof(BotMover), target),
                prefix: new HarmonyMethod(typeof(Observer), nameof(BeginMover)) { priority = Priority.First },
                postfix: new HarmonyMethod(typeof(Observer), nameof(FinishMotion)) { priority = Priority.Last });
        harmony.Patch(AccessTools.Method(typeof(PlayerMovementController), nameof(PlayerMovementController.SetTargetMoveDirection)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(BeginSteering)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(FinishMotion)));
        harmony.Patch(AccessTools.Method(typeof(Player), nameof(Player.Move), [typeof(Vector2)]),
            postfix: new HarmonyMethod(typeof(Observer), nameof(MoveInput)));
        harmony.Patch(AccessTools.Method(typeof(SAINMoverClass), nameof(SAINMoverClass.CanGoToPoint)),
            prefix: new HarmonyMethod(typeof(Observer), nameof(BeginRoute)),
            postfix: new HarmonyMethod(typeof(Observer), nameof(FinishRoute)));
    }

    private static void BeginRoute(out long __state) => __state = Stopwatch.GetTimestamp();

    private static void FinishRoute(SAINMoverClass __instance, long __state, bool __result, Vector3 __0)
    {
        if (combatError || worldPtr == 0 || __state == 0) return;
        try
        {
            var elapsed = Stopwatch.GetElapsedTime(__state).TotalMilliseconds;
            var owner = __instance.BotOwner;
            if (owner == null || !counts.TryGetValue(owner.Pointer, out var stats) || stats.Id == 0) return;
            motion.WriteLine(JsonSerializer.Serialize(new { world = instance!.world, id = stats.Id, frame = Time.frameCount,
                kind = "route", elapsed, complete = __result, destination = Point(__0) }));
        }
        catch (Exception error) { CombatFailed(error); }
    }

    private static void BeginMover(BotMover __instance, MethodBase __originalMethod, out Motion? __state)
    {
        __state = null;
        if (combatError || worldPtr == 0) return;
        try
        {
            BeginMotion(__instance._owner, __originalMethod.Name switch {
                nameof(BotMover.MovePlayer) => "move",
                nameof(BotMover.NavMeshLinker) => "link",
                nameof(BotMover.ManualFixedUpdate) => "fixed",
                nameof(BotMover.Teleport) => "teleport",
                _ => throw new InvalidOperationException("Unknown movement hook")
            }, out __state);
        }
        catch (Exception error) { CombatFailed(error); }
    }

    private static void BeginSteering(PlayerComponent __2, out Motion? __state)
    {
        __state = null;
        if (combatError || worldPtr == 0) return;
        try { BeginMotion(__2?.BotOwner, "steer", out __state); }
        catch (Exception error) { CombatFailed(error); }
    }

    private static void BeginMotion(BotOwner? owner, string kind, out Motion? state)
    {
        state = null;
        if (owner == null || owner.IsDead || !counts.TryGetValue(owner.Pointer, out var stats)
            || stats.Id == 0 || owner.GetPlayer == null || instance!.disposeEvent || disposeHook) return;
        state = currentMotion = new Motion(owner, kind);
    }

    private static void MoveInput(Player __instance, Vector2 __0, bool __runOriginal)
    {
        if (!__runOriginal || currentMotion is not { } entry || __0.sqrMagnitude <= 0) return;
        try
        {
            if (entry.Owner.GetPlayer?.Pointer == __instance.Pointer) entry.Commands++;
        }
        catch (Exception error) { CombatFailed(error); }
    }

    private static void FinishMotion(Motion? __state, bool __runOriginal)
    {
        if (__state == null) return;
        currentMotion = __state.Parent;
        if (combatError || worldPtr == 0) return;
        try
        {
            var owner = __state.Owner;
            if (owner == null || owner.GetPlayer == null || !counts.TryGetValue(owner.Pointer, out var stats)) return;
            var bot = BotSpawnController.Instance?.GetSAIN(owner);
            WriteMotion(__state, __runOriginal, stats, bot);
        }
        catch (Exception error) { CombatFailed(error); }
    }

    private static float[] Point(Vector3 p) => [p.x, p.y, p.z];

    private static void WriteMotion(Motion eventData, bool ran, Stats stats, BotComponent? bot)
    {
        var owner = eventData.Owner;
        var path = bot?.Mover?.ActivePath;
        int corner = path?.CurrentIndex ?? -1;
        float turn = 0;
        if (path != null && corner >= 0 && corner + 1 < path.PathCorners.Count)
        {
            var previous = corner == 0 ? path.StartPosition : path.PathCorners[corner - 1].Position;
            var point = path.PathCorners[corner].Position;
            turn = Vector3.Angle(point - previous, path.PathCorners[corner + 1].Position - point);
        }
        motion.WriteLine(JsonSerializer.Serialize(new {
            world = instance!.world, frame = Time.frameCount, tick = Time.fixedTime, id = stats.Id, kind = eventData.Kind,
            layer = owner.Brain?.BaseBrain?.CurLayerInfo?.Name() ?? "", registered = bot != null,
            excluded = stats.Excluded, active = bot?.SAINLayersActive == true, sain = bot?.ActiveLayer.ToString(),
            path = path?.TimeStarted, corner, turn, sprint = path?.WantToSprint,
            moving = path?.Moving == true, unit = owner.GetPlayer.GetInstanceID(),
            waypoint = path != null && corner >= 0 && corner < path.PathCorners.Count ? Point(path.PathCorners[corner].Position) : null,
            destination = Point(path?.Destination ?? owner.Mover.RealDestPoint),
            before = Point(eventData.Before), after = Point(owner.GetPlayer.Position), ran, commands = eventData.Commands,
            beforeSupport = eventData.BeforeSupport, afterSupport = Support(owner.GetPlayer, owner.GetPlayer.Position)
        }));
    }

    private static void SampleCombat(BotOwner owner, Stats stats, BotComponent? bot)
    {
        if (combatError || owner.GetPlayer == null) return;
        try
        {
            WriteMotion(new Motion(owner, "sample"), true, stats, bot);
        }
        catch (Exception error) { CombatFailed(error); }
    }

    private static void CombatFailed(Exception error)
    {
        combatError = true;
        instance!.Log.LogError($"Combat observation failed: {error}");
    }

    private void EndCombat()
    {
        motion.WriteLine(JsonSerializer.Serialize(new { world, frame = Time.frameCount, kind = "end",
            valid = !combatError && currentMotion == null }));
        motion.Flush();
        currentMotion = null;
        combatError = false;
    }
}

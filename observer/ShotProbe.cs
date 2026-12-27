#if SAIN_PROBE
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text.Json;
using Comfort.Common;
using EFT;
using EFT.Ballistics;
using HarmonyLib;
using SAIN;
using SAIN.Components.BotController;
using SAIN.Components;
using SAIN.SAINComponent.Classes.EnemyClasses;
using SAIN.SAINComponent.Classes.Mover;
using SAIN.SAINComponent.Classes.WeaponFunction;
using UnityEngine;

namespace RaidObserver;

public sealed partial class Observer
{
    private sealed record AimSample(Vector3 End, Vector3 Real, Vector3 Offset, float Scale);
    private sealed record Recalculation(int Id, int Frame, int Shooter, int Target, AimSample Sample, int Write);
    private sealed record AimWrite(int Id, int Recalc);
    private sealed record AimCommand(nint Aim, SAINSteeringClass Steering, int Target, AimCommand? Previous);
    private sealed record SteeringSample(int Id, int Frame, int Recalc, int Write, int Target);

    private sealed record FiredShot(int Id, int Shooter, int RaidId, int FireIndex, int Fragment);

    private sealed record ImpactSample(int Id, FiredShot Shot, nint Pointer, Player Target, EBodyPart Part,
        float? Before, float? Coefficient, bool Damageable, bool Armor, ImpactSample? Previous)
    {
        internal bool? InitialDecision;
    }

    private sealed record Command(int Id, nint Unit, int Target, EBodyPart Part)
    {
        internal int Count;
        internal bool Hit, Denied, Interference;
    }

    private static Command? command;
    public static int CommandShots => command?.Count ?? 0;
    public static bool CommandDenied => command?.Denied == true;

    public static string? BeginCommand(int id, BotOwner owner, Player target, EBodyPart part, int range,
        Vector3 point, bool clear, string expected)
    {
        if (!ShotActive || command != null) throw new InvalidOperationException("Shot probe unavailable or still armed");
        var actor = owner.GetPlayer;
        var registration = ShotOwner(owner);
        bool acquired = owner.Memory?.GoalEnemy?.Person?.RaidId == target.RaidId;
        bool hostile = owner.BotsGroup.IsEnemy(target.TryCast<IPlayer>());
        var weapon = owner.WeaponManager;
        bool ready = weapon.IsWeaponReady && weapon.HaveBullets && !weapon.Reload.Reloading && owner.ShootData.CanShootByState;
        bool full = target.ActiveHealthController.GetBodyPartHealth(part, false).AtMaximum;
        if (registration.Owner != expected) return $"owner-{registration.Owner}-expected-{expected}";
        if (!acquired || !hostile || !clear || !ready || !full)
            return $"changed acquired={acquired} hostile={hostile} clear={clear} ready={ready} full={full}";
        command = new(id, actor.Pointer, target.RaidId, part);
        ShotWrite("command", new
        {
            command = id, unit = actor.GetInstanceID(), role = owner.Role.ToString(), owner = registration.Owner,
            shooter = ShotPlayer(actor.RaidId), target = ShotPlayer(target.RaidId), part = part.ToString(), range,
            distance = Vector3.Distance(actor.Position, target.Position), point = ShotVector(point),
            full, clear, hostile, acquired, ready, weapon = weapon.CurrentWeapon.TemplateId.ToString()
        });
        return null;
    }

    public static bool EndCommand(bool accepted, bool stable)
    {
        if (command is not { } current) return false;
        command = null;
        if (!ShotActive) return false;
        stable &= !current.Interference;
        ShotWrite("release", new { command = current.Id, accepted, count = current.Count, stable });
        shotTrace!.Flush();
        return accepted && stable && current.Count == 1 && current.Hit;
    }

    private static readonly Dictionary<int, int> shotPlayers = [];
    private static readonly Dictionary<nint, Recalculation> recalcByAim = [];
    private static readonly Dictionary<nint, AimWrite> writeByAim = [];
    private static readonly Dictionary<nint, SteeringSample> steeringByAim = [];
    private static readonly Dictionary<nint, FiredShot> projectileShots = [];
    private static readonly Dictionary<int, int> lastAimTargets = [];
    private static readonly Dictionary<int, (bool Aiming, int Target)> lastAimStates = [];
    private static StreamWriter? shotTrace;
    private static AimCommand? aimCommand;
    private static ImpactSample? currentImpact;
    private static int shotWorld = 1, shotMainThread, nextRecalc, nextWrite, nextSteering, nextProjectile, nextImpact;
    private static bool shotFault;

    private static bool ShotActive => shotTrace != null && !shotFault && worldPtr != 0 &&
        Environment.CurrentManagedThreadId == shotMainThread;

    private static void StartShots(string path, Harmony harmony)
    {
        try
        {
            shotMainThread = Environment.CurrentManagedThreadId;
            shotTrace = new StreamWriter(File.Open(Path.ChangeExtension(path, ".shots"),
                FileMode.CreateNew, FileAccess.Write, FileShare.Read));
            Hook(typeof(BotAimingData), "RecalcTarget", nameof(BeforeRecalc), nameof(AfterRecalc), [typeof(BotAimTarget)]);
            Hook(typeof(BotAimingData), "CheckDistAndRecalc", nameof(BeforeRecalc), nameof(AfterRecalc), [typeof(BotAimTarget)]);
            Hook(typeof(BotAimingData), "UpdateEndTargetPoint", nameof(BeforeAimWrite), nameof(AfterLegacyAimWrite), Type.EmptyTypes);
            Hook(typeof(BotAimingData), "set_Status", nameof(BeforeAimState), nameof(AfterAimState), [typeof(AimStatus)]);
            Hook(typeof(BotAimingData), "LoseTarget", nameof(BeforeAimState), nameof(AfterAimState), Type.EmptyTypes);
            Hook(typeof(BotAimingData), "SetTarget", nameof(BeforeAimState), nameof(AfterAimState), [typeof(BotAimTarget)]);
            Hook(typeof(AimClass), nameof(AimClass.LoseAimTarget), nameof(BeforeManagedAimState),
                nameof(AfterManagedAimState), Type.EmptyTypes);
            Type[] aimArgs = [typeof(Vector3), typeof(Enemy), typeof(bool).MakeByRefType(), typeof(IBotAiming), typeof(BotComponent)];
            bool managedEndPoint = typeof(AimClass).GetMethod("SetEndPoint", BindingFlags.Static | BindingFlags.NonPublic,
                [typeof(BotAimingData), typeof(bool)]) != null;
            Hook(typeof(AimClass), managedEndPoint ? "AimAtContact" : nameof(AimClass.AimAtTarget),
                nameof(BeforeAimCommand), null, managedEndPoint ? [.. aimArgs, typeof(bool)] : aimArgs, nameof(AfterAimCommand));
            if (managedEndPoint)
                Hook(typeof(AimClass), "SetEndPoint", nameof(BeforeStaticAimWrite), nameof(AfterStaticAimWrite),
                    [typeof(BotAimingData), typeof(bool)]);
            Hook(typeof(SAINSteeringClass), nameof(SAINSteeringClass.LookToPoint), null, nameof(AfterLookToPoint), [typeof(Vector3)]);
            Hook(typeof(BallisticsCalculator), nameof(BallisticsCalculator.Shoot), null, nameof(ShotRegistered), [typeof(Shot)]);
            Hook(typeof(GameWorld), nameof(GameWorld.ShotDelegate), nameof(BeforeImpact), null, [typeof(Shot)], nameof(AfterImpact));
            Hook(typeof(ClientGameWorld), nameof(GameWorld.ShotDelegate), nameof(BeforeImpact), null, [typeof(Shot)], nameof(AfterImpact));
            Type[] damage = [typeof(Player), typeof(DamageInfo), typeof(EBodyPart)];
            harmony.Patch(AccessTools.DeclaredMethod(typeof(BotEnemiesMissController),
                nameof(BotEnemiesMissController.ShouldApplyDamage), damage), postfix: Callback(nameof(InitialMissDecision), Priority.First));
            Hook(typeof(BotEnemiesMissController), nameof(BotEnemiesMissController.ShouldApplyDamage), null, nameof(MissDecision), damage);
            Hook(typeof(BotOwner), nameof(BotOwner.ShouldApplyDamage), null, nameof(LegacyDecision), damage);
            shotTrace.WriteLine(JsonSerializer.Serialize(new { kind = "ready", schema = 2,
                aim = managedEndPoint ? "SetEndPoint" : "recalc", world = 0, frame = Time.frameCount }));
            shotTrace.Flush();
        }
        catch (Exception error) { ShotFault("start", error); }

        void Hook(Type type, string name, string? prefix, string? postfix, Type[] arguments, string? finalizer = null)
        {
            var target = AccessTools.DeclaredMethod(type, name, arguments)
                ?? throw new MissingMethodException(type.Name, name);
            harmony.Patch(target, prefix: Callback(prefix, Priority.First),
                postfix: Callback(postfix, Priority.Last), finalizer: Callback(finalizer, Priority.Last));
        }

        static HarmonyMethod? Callback(string? name, int order) => name == null
            ? null : new HarmonyMethod(typeof(Observer), name) { priority = order };
    }

    private static void EndShots()
    {
        if (shotTrace == null) return;
        try
        {
            ShotWrite("end");
            shotTrace.Flush();
        }
        catch (Exception error) { ShotFault("end", error); }
        shotWorld++;
        shotPlayers.Clear();
        recalcByAim.Clear();
        writeByAim.Clear();
        steeringByAim.Clear();
        projectileShots.Clear();
        lastAimTargets.Clear();
        lastAimStates.Clear();
        currentImpact = null;
        command = null;
        aimCommand = null;
        nextRecalc = nextWrite = nextSteering = nextProjectile = nextImpact = 0;
    }

    private static void ShotWrite(string kind, object? fields = null)
    {
        if (shotTrace == null) return;
        var record = new Dictionary<string, object?> { ["kind"] = kind, ["world"] = shotWorld, ["frame"] = Time.frameCount };
        if (fields != null)
        {
            foreach (var field in fields.GetType().GetProperties())
                record.Add(field.Name, field.GetValue(fields));
        }
        shotTrace.WriteLine(JsonSerializer.Serialize(record));
    }

    private static void ShotFault(string hook, Exception error)
    {
        if (shotFault) return;
        shotFault = true;
        try
        {
            ShotWrite("error", new { hook, error = error.GetType().Name });
            shotTrace?.Flush();
        }
        catch (Exception) { }
    }

    private static int ShotPlayer(int raidId)
    {
        if (raidId < 0) return 0;
        if (!shotPlayers.TryGetValue(raidId, out var id)) shotPlayers.Add(raidId, id = shotPlayers.Count + 1);
        return id;
    }

    private static int ShotTarget(BotOwner owner) => ShotPlayer(owner.Memory?.GoalEnemy?.Person?.RaidId ?? -1);

    private static (string Owner, bool Combat) ShotOwner(BotOwner? owner)
    {
        if (owner == null || owner.IsDead || owner.BotState == EBotState.Disposed) return ("unknown", false);
        var spawn = BotSpawnController.Instance;
        if (spawn == null) return ("unknown", false);
        var registered = spawn.GetSAIN(owner);
        bool excluded = SAINEnableClass.IsBotExcluded(owner);
        if (registered == null && excluded) return ("excluded", false);
        if (!excluded && registered?.BotOwner?.Pointer == owner.Pointer &&
            counts.TryGetValue(owner.Pointer, out var stats) && stats.Adds == 1 && stats.Disposals == 0)
            return ("registered", registered.SAINLayersActive);
        return ("unknown", false);
    }

    private static float? ShotFinite(float value) => float.IsFinite(value) ? value : null;

    private static float[]? ShotVector(Vector3 value) =>
        float.IsFinite(value.x) && float.IsFinite(value.y) && float.IsFinite(value.z) ? [value.x, value.y, value.z] : null;

    private static AimSample ReadAim(BotAimingData aim) =>
        new(aim.EndTargetPoint, aim.RealTargetPoint, aim._offsetStandart, aim._timeCoef);

    private static int AimTarget(BotAimingData aim, BotOwner owner) =>
        aimCommand is { } command && command.Aim == aim.Pointer ? command.Target : ShotTarget(owner);

    private static void BeforeRecalc(BotAimingData __instance, out (AimSample Sample, int Recalc, int Write)? __state)
    {
        __state = null;
        if (!ShotActive) return;
        try
        {
            recalcByAim.TryGetValue(__instance.Pointer, out var route);
            writeByAim.TryGetValue(__instance.Pointer, out var write);
            __state = (ReadAim(__instance), route?.Id ?? 0, write?.Id ?? 0);
        }
        catch (Exception error) { ShotFault("before_recalc", error); }
    }

    private static void AfterRecalc(BotAimingData __instance, MethodBase __originalMethod,
        (AimSample Sample, int Recalc, int Write)? __state, bool __runOriginal)
    {
        if (!ShotActive || __state is not { } before) return;
        try
        {
            if (__instance._owner is not { } owner || owner.GetPlayer is not { } player) return;
            int shooter = ShotPlayer(player.RaidId);
            int target = AimTarget(__instance, owner);
            var sample = ReadAim(__instance);
            recalcByAim.TryGetValue(__instance.Pointer, out var nested);
            writeByAim.TryGetValue(__instance.Pointer, out var write);
            int legacy = write != null && write.Id != before.Write ? write.Id : 0;
            bool updated = !before.Sample.End.Equals(sample.End) || !before.Sample.Real.Equals(sample.Real);
            int delegated = nested != null && nested.Id != before.Recalc && nested.Shooter == shooter &&
                nested.Target == target && nested.Sample.End.Equals(sample.End) &&
                nested.Sample.Real.Equals(sample.Real) ? nested.Id : 0;
            if (__runOriginal && !updated && legacy == 0 && delegated == 0) return;
            var route = new Recalculation(++nextRecalc, Time.frameCount, shooter, target, sample, legacy);
            recalcByAim[__instance.Pointer] = route;
            ShotWrite("recalc", new
            {
                recalc = route.Id, shooter, target, path = __originalMethod.Name, original = __runOriginal, delegated, legacy,
                end = ShotVector(sample.End), real = ShotVector(sample.Real), offset = ShotVector(sample.Offset),
                scale = ShotFinite(sample.Scale), beforeScale = ShotFinite(before.Sample.Scale)
            });
        }
        catch (Exception error) { ShotFault("after_recalc", error); }
    }

    private static void BeforeAimState(BotAimingData __instance, out (bool Aiming, int Target)? __state)
    {
        __state = null;
        if (!ShotActive) return;
        try
        {
            if (__instance._owner is { } owner)
                __state = (__instance.Status != AimStatus.NoTarget, AimTarget(__instance, owner));
        }
        catch (Exception error) { ShotFault("before_aim_state", error); }
    }

    private static void AfterAimState(BotAimingData __instance, (bool Aiming, int Target)? __state)
    {
        if (!ShotActive || __state is not { } before) return;
        try
        {
            if (__instance._owner is not { } owner || owner.GetPlayer is not { } player) return;
            bool aiming = __instance.Status != AimStatus.NoTarget;
            if (aiming == before.Aiming) return;
            int shooter = ShotPlayer(player.RaidId);
            int target = aiming ? AimTarget(__instance, owner) : before.Target;
            if (!aiming && target == 0) lastAimTargets.TryGetValue(shooter, out target);
            WriteAimState(__instance, shooter, target, aiming);
        }
        catch (Exception error) { ShotFault("after_aim_state", error); }
    }

    private static void WriteAimState(BotAimingData aim, int shooter, int target, bool aiming)
    {
        if (lastAimStates.TryGetValue(shooter, out var last) && last == (aiming, target)) return;
        if (!aiming)
        {
            recalcByAim.Remove(aim.Pointer);
            writeByAim.Remove(aim.Pointer);
            steeringByAim.Remove(aim.Pointer);
        }
        else if (target > 0) lastAimTargets[shooter] = target;
        lastAimStates[shooter] = (aiming, target);
        ShotWrite("aim_state", new { shooter, target, aiming });
    }

    private static BotAimingData? CurrentShotAim(BotOwner? owner) =>
        owner?.AimingManager?.CurrentAiming?.TryCast<BotAimingData>();

    private static void BeforeManagedAimState(AimClass __instance, out (bool Aiming, int Target)? __state)
    {
        __state = null;
        if (ShotActive && CurrentShotAim(__instance.BotOwner) is { } aim) BeforeAimState(aim, out __state);
    }

    private static void AfterManagedAimState(AimClass __instance, (bool Aiming, int Target)? __state)
    {
        if (ShotActive && CurrentShotAim(__instance.BotOwner) is { } aim) AfterAimState(aim, __state);
    }

    private static void BeforeAimCommand(Enemy __1, IBotAiming __3, BotComponent __4, out AimCommand? __state)
    {
        __state = null;
        if (!ShotActive) return;
        try
        {
            if (__3?.TryCast<BotAimingData>() is not { } aim || __4.Player is not { } player ||
                __1?.EnemyPlayer is not { } enemy) return;
            int shooter = ShotPlayer(player.RaidId), target = ShotPlayer(enemy.RaidId);
            if (aim.Status == AimStatus.NoTarget && lastAimStates.TryGetValue(shooter, out var last) && last.Aiming)
                WriteAimState(aim, shooter, last.Target, false);
            aimCommand = __state = new(aim.Pointer, __4.Steering, target, aimCommand);
        }
        catch (Exception error) { ShotFault("before_aim_command", error); }
    }

    private static void AfterAimCommand(AimCommand? __state)
    {
        if (__state != null) aimCommand = __state.Previous;
    }

    private static void BeforeAimWrite(BotAimingData __instance, out AimSample? __state)
    {
        __state = null;
        if (!ShotActive) return;
        try { __state = ReadAim(__instance); }
        catch (Exception error) { ShotFault("before_aim_write", error); }
    }

    private static void BeforeStaticAimWrite(BotAimingData __0, out AimSample? __state) =>
        BeforeAimWrite(__0, out __state);

    private static void AfterLegacyAimWrite(BotAimingData __instance, AimSample? __state, bool __runOriginal) =>
        RecordAimWrite(__instance, __state, "UpdateEndTargetPoint", __runOriginal, false);

    private static void AfterStaticAimWrite(BotAimingData __0, bool __1, AimSample? __state, bool __runOriginal) =>
        RecordAimWrite(__0, __state, "SetEndPoint", __runOriginal, __1);

    private static void RecordAimWrite(BotAimingData aim, AimSample? before, string source, bool original, bool prepared)
    {
        if (!ShotActive || before == null) return;
        try
        {
            if (aim._owner is not { } owner || owner.GetPlayer is not { } player) return;
            var ownership = ShotOwner(owner);
            int write = ++nextWrite, shooter = ShotPlayer(player.RaidId), target = AimTarget(aim, owner);
            recalcByAim.TryGetValue(aim.Pointer, out var route);
            int recalc = route?.Id ?? 0;
            if ((source == "SetEndPoint" && original) || (source == "UpdateEndTargetPoint" && !original))
                writeByAim[aim.Pointer] = new(write, recalc);
            ShotWrite("aim_write", new
            {
                write, shooter, target, recalc, source, original, prepared, owner = ownership.Owner,
                combat = ownership.Combat, end = ShotVector(aim.EndTargetPoint), real = ShotVector(before.Real),
                offset = ShotVector(before.Offset), scale = ShotFinite(before.Scale)
            });
        }
        catch (Exception error) { ShotFault("aim_write", error); }
    }

    private static void AfterLookToPoint(SAINSteeringClass __instance, Vector3 __0, bool __runOriginal)
    {
        if (!ShotActive || !__runOriginal) return;
        try
        {
            if (__instance.Player is not { } player || CurrentShotAim(__instance.BotOwner) is not { } aim) return;
            steeringByAim.Remove(aim.Pointer);
            if (aimCommand is not { } command || command.Aim != aim.Pointer ||
                !ReferenceEquals(command.Steering, __instance) || aim.Status == AimStatus.NoTarget) return;
            int shooter = ShotPlayer(player.RaidId), target = command.Target;
            WriteAimState(aim, shooter, target, true);
            if (!recalcByAim.TryGetValue(aim.Pointer, out var route) || route.Target != target || route.Shooter != shooter) return;
            writeByAim.TryGetValue(aim.Pointer, out var write);
            int id = ++nextSteering, recalc = route.Id;
            int useWrite = write != null && write.Recalc == recalc ? write.Id : route.Write;
            steeringByAim[aim.Pointer] = new(id, Time.frameCount, recalc, useWrite, target);
            ShotWrite("steer", new
            {
                steer = id, shooter, target, recalc, write = useWrite, point = ShotVector(__0),
                end = ShotVector(aim.EndTargetPoint), real = ShotVector(aim.RealTargetPoint),
                offset = ShotVector(aim._offsetStandart)
            });
        }
        catch (Exception error) { ShotFault("look_to_point", error); }
    }

    private static void ShotRegistered(Shot __0, bool __runOriginal)
    {
        if (!ShotActive || !__runOriginal) return;
        try
        {
            if (__0.Parent != null || Singleton<GameWorld>.Instance is not { } game ||
                game.GetAlivePlayerByRaidID(__0.PlayerRaidId) is not { IsAI: true } player) return;
            int shooter = ShotPlayer(player.RaidId);
            if (shooter == 0) return;
            var fired = new FiredShot(++nextProjectile, shooter, player.RaidId, __0.FireIndex, __0.FragmentIndex);
            projectileShots[__0.Pointer] = fired;
            var owner = player.AIData?.BotOwner;
            var ownership = ShotOwner(owner);
            var controlled = command?.Unit == player.Pointer ? command : null;
            if (controlled != null) controlled.Count++;
            var aim = CurrentShotAim(owner);
            int target = owner == null ? 0 : ShotTarget(owner);
            bool aiming = aim != null && aim.Status != AimStatus.NoTarget;
            int recalc = 0, steer = 0, write = 0;
            if (aim != null && !aiming && lastAimStates.TryGetValue(shooter, out var last) && last.Aiming)
                WriteAimState(aim, shooter, last.Target, false);
            if (aim != null && recalcByAim.TryGetValue(aim.Pointer, out var route) &&
                route.Shooter == shooter && route.Target == target && Time.frameCount - route.Frame <= 2)
            {
                recalc = route.Id;
                write = route.Write;
                if (steeringByAim.TryGetValue(aim.Pointer, out var steering) && steering.Recalc == recalc &&
                    steering.Target == target && Time.frameCount - steering.Frame <= 2)
                {
                    steer = steering.Id;
                    write = steering.Write;
                }
            }
            ShotWrite("fire", new
            {
                shot = fired.Id, shooter, unit = player.GetInstanceID(), role = owner?.Role.ToString(), owner = ownership.Owner,
                command = controlled?.Id ?? 0, distance = controlled == null ? (float?)null :
                    ShotFinite(Vector3.Distance(player.Position, game.MainPlayer.Position)),
                ammo = controlled == null ? null : __0.Ammo?.TemplateId.ToString(),
                origin = controlled == null ? null : ShotVector(__0.StartPosition), fireIndex = fired.FireIndex,
                combat = ownership.Combat, target, aiming, recalc, steer, write, direction = ShotVector(__0.Direction),
                end = aim == null ? null : ShotVector(aim.EndTargetPoint),
                real = aim == null ? null : ShotVector(aim.RealTargetPoint),
                offset = aim == null ? null : ShotVector(aim._offsetStandart),
                scale = aim == null ? null : ShotFinite(aim._timeCoef)
            });
        }
        catch (Exception error) { ShotFault("fire", error); }
    }

    private static void BeforeImpact(GameWorld __instance, Shot __0, out ImpactSample? __state)
    {
        __state = null;
        if (!ShotActive) return;
        try
        {
            if (currentImpact?.Pointer == __0.Pointer ||
                !projectileShots.TryGetValue(__0.Pointer, out var fired) ||
                fired.RaidId != __0.PlayerRaidId || fired.FireIndex != __0.FireIndex || fired.Fragment != __0.FragmentIndex ||
                __0.HittedBallisticCollider?.TryCast<BodyPartCollider>() is not { } collider ||
                collider.Player is not { } person || __instance.GetAlivePlayerByRaidID(person.RaidId) is not { } target ||
                fired.RaidId == person.RaidId) return;
            var part = collider.BodyPartType;
            var health = target.ActiveHealthController;
            float? before = health == null ? null : ShotFinite(health.GetBodyPartHealth(part, false).Current);
            bool damageable = health != null && health.IsAlive && health.DamageCoeff > 0 && before > 0;
            bool armor = __0.BlockedBy.HasValue || __0.DeflectedBy.HasValue || __0.HitArmorItemID.HasValue;
            currentImpact = __state = new(++nextImpact, fired, __0.Pointer, target, part, before,
                health == null ? null : ShotFinite(health.DamageCoeff), damageable, armor, currentImpact);
            if (command is { } current && target.RaidId == current.Target &&
                __instance.GetAlivePlayerByRaidID(fired.RaidId)?.Pointer != current.Unit)
                current.Interference = true;
        }
        catch (Exception error) { ShotFault("before_impact", error); }
    }

    private static void AfterImpact(ImpactSample? __state, Exception? __exception)
    {
        if (__state is not { } impact) return;
        currentImpact = impact.Previous;
        if (!ShotActive) return;
        try
        {
            if (__exception != null)
            {
                ShotFault("impact", __exception);
                return;
            }
            var health = impact.Target.ActiveHealthController;
            ShotWrite("impact", new
            {
                impact = impact.Id, shot = impact.Shot.Id, shooter = impact.Shot.Shooter,
                local = impact.Target.IsYourPlayer, target = ShotPlayer(impact.Target.RaidId),
                part = impact.Part.ToString(), before = impact.Before,
                after = health == null ? null : ShotFinite(health.GetBodyPartHealth(impact.Part, false).Current),
                damageable = impact.Damageable, coefficient = impact.Coefficient, armor = impact.Armor
            });
        }
        catch (Exception error) { ShotFault("after_impact", error); }
    }

    private static void InitialMissDecision(bool __result, bool __runOriginal)
    {
        if (ShotActive && currentImpact != null)
            currentImpact.InitialDecision = __runOriginal ? __result : null;
    }

    private static void MissDecision(BotEnemiesMissController __instance, Player __0, DamageInfo __1, EBodyPart __2,
        bool __result, bool __runOriginal) => RecordDamageDecision(__instance, null, __0, __1, __2, __result, __runOriginal);

    private static void LegacyDecision(BotOwner __instance, Player __0, DamageInfo __1, EBodyPart __2,
        bool __result, bool __runOriginal) => RecordDamageDecision(null, __instance, __0, __1, __2, __result, __runOriginal);

    private static void RecordDamageDecision(BotEnemiesMissController? controller, BotOwner? legacy, Player target,
        DamageInfo damage, EBodyPart part, bool allowed, bool original)
    {
        if (!ShotActive) return;
        try
        {
            var person = damage.Player?.iPlayer;
            if (person is not { IsAI: true }) return;
            var owner = Singleton<GameWorld>.Instance?.GetEverExistedPlayerByID(person.RaidId)?.AIData?.BotOwner;
            bool verified = controller == null ? owner != null && legacy?.Pointer == owner.Pointer :
                owner?.EnemiesController?.MissController?.Pointer == controller.Pointer;
            var impact = currentImpact;
            bool linked = verified && impact != null && impact.Shot.RaidId == person.RaidId &&
                impact.Shot.FireIndex == damage.FireIndex && impact.Target.Pointer == target.Pointer && impact.Part == part;
            var (registration, combat) = verified ? ShotOwner(owner) : ("unknown", false);
            bool armor = damage.BlockedBy.HasValue || damage.DeflectedBy.HasValue || damage.DidArmorDamage > 0;
            if (linked && controller != null && command is { } current && current.Unit == owner?.GetPlayer.Pointer &&
                current.Target == target.RaidId && current.Part == part && !armor && !impact!.Armor && damage.Damage > 0)
            {
                current.Hit = true;
                current.Denied |= !allowed;
            }
            ShotWrite("decision", new
            {
                impact = linked ? impact!.Id : 0, shot = linked ? impact!.Shot.Id : 0,
                shooter = ShotPlayer(person.RaidId), owner = registration, combat, armor,
                target = ShotPlayer(target.RaidId), part = part.ToString(), allowed, original,
                initial = linked && controller != null ? impact!.InitialDecision : null,
                damage = ShotFinite(damage.Damage), fireIndex = damage.FireIndex, type = damage.DamageType.ToString(),
                controller = controller == null ? "legacy" : "miss"
            });
        }
        catch (Exception error) { ShotFault("decision", error); }
    }
}
#endif

#if COMBAT_PROBE && EDITOR_PROBE
using System;
using System.Collections.Generic;
using DrakiaXYZ.BigBrain.Brains;
using EFT;
using EFT.InventoryLogic;
using RaidObserver;
using SAIN.Components.BotController;
using SAIN.Preset.GlobalSettings.Categories;
using UnityEngine;
using UnityEngine.AI;

namespace RaidDriver;

public sealed class ShootingLayer(BotOwner owner, int priority) : CustomLayer(owner, priority)
{
    internal static BotOwner? Actor;
    internal static string? Token;
    public override string GetName() => "Factory shooting";
    public override bool IsActive() => Actor?.Pointer == BotOwner.Pointer && Token != null &&
        BotOwner.SpawnProfileData?.SpawnParams?.Id_spawn == Token;
    public override bool IsCurrentActionEnding() => !IsActive();
    public override Action GetNextAction() => new(typeof(HoldPosition), GetName());
}

public sealed class HoldPosition(BotOwner owner) : CustomLogic(owner)
{
    public override void Update(CustomLayer.ActionData data) { }
}

public sealed partial class Driver
{
    private readonly List<(int Range, EBodyPart Part)> shots = [];
    private int cell, commandId, attempts, hits, candidate;
    private long commandAt, readyAt, aimingSince;
    private Vector3? returnPoint;
    private bool accepted, stable, stopped;
    private string waiting = "";

    private bool SelectShots(string payload)
    {
        const string prefix = "{\"profile\":\"SPTRaidTest\",\"map\":\"factory4_day\",\"raids\":2,\"close\":true,\"shooting\":\"";
        foreach (var part in new[] { EBodyPart.Chest, EBodyPart.Head })
        foreach (int range in new[] { 5, 10, 25, 50 })
        {
            string name = part.ToString().ToLowerInvariant();
            if (payload == prefix + "all-all\"}" || payload == prefix + range + "-all\"}" ||
                payload == prefix + "all-" + name + "\"}" || payload == prefix + range + "-" + name + "\"}")
                shots.Add((range, part));
        }
        if (shots.Count == 0) return false;
        BrainManager.AddCustomLayer(typeof(ShootingLayer), [.. AIBrains.AllowedScavBrains], 110, [WildSpawnType.assault]);
        return true;
    }

    private void ReleaseShooter(bool killed = false)
    {
        if (ShootingLayer.Token == null) return;
        bool held = killed && stable && stopped;
        if (encounter is { Stage: EncounterStage.Positioning or EncounterStage.Observing } &&
            encounter.Pair[0] is { Alive: true } slot && slot.Owner!.GetPlayer.ProfileId == slot.ProfileId)
        {
            slot.Owner.ShootData?.EndShoot();
            held &= slot.Owner.ShootData?.Shooting == false;
        }
        ShootingLayer.Actor = null;
        ShootingLayer.Token = null;
        if (commandAt != 0) Observer.EndCommand(accepted, held);
        commandAt = 0;
    }

    private void ControlledStep(Encounter trial, GameWorld world, Player player, long now)
    {
        var slot = trial.Pair[0];
        var owner = slot.Owner!;
        void FinishTrial(string reason)
        {
            ReleaseShooter();
            if (trial.Stage == EncounterStage.Observing) Record($"damage end frame={Time.frameCount}");
            BeginEncounterCleanup(trial, reason, now);
            if (returnPoint is { } start && Vector3.Distance(start, player.Position) > 1f)
                player.Teleport(start);
        }
        if (!slot.Alive || owner.GetPlayer.ProfileId != slot.ProfileId || owner.Pointer != slot.OwnerPointer ||
            owner.Role != slot.Role || slot.Removed)
        {
            FinishTrial("inconclusive lost-shooter");
            return;
        }
        var actor = owner.GetPlayer;
        if (ShootingLayer.Actor == null)
        {
            ShootingLayer.Actor = owner;
            ShootingLayer.Token = slot.Token;
            returnPoint = null;
            if (player.MovementContext.IsGrounded) returnPoint = player.Position;
            owner.ShootData.EndShoot();
            owner.StopMove();
            BotSpawnController.Instance?.GetSAIN(owner)?.Mover.Stop();
            cell = commandId = candidate = hits = attempts = 0;
            readyAt = aimingSince = 0;
            waiting = "layer";
            trial.StopAt = now + 12000;
        }
        var (range, part) = shots[cell];
        bool active = BrainManager.GetActiveLayer(owner) is ShootingLayer;
        bool placed = trial.Destination is { } dest && Vector3.Distance(actor.Position, trial.Anchor) <= 0.3f &&
            Vector3.Distance(player.Position, dest) <= 0.3f && player.MovementContext.IsGrounded &&
            actor.MovementContext.IsGrounded && MathF.Abs(Vector3.Distance(actor.Position, player.Position) - range) <= 0.35f;
        if (commandAt != 0)
        {
            stable &= placed && active;
            if (!stopped && (Observer.CommandShots != 0 || !accepted || !stable || now - commandAt >= 150))
            {
                owner.ShootData.EndShoot();
                stopped = true;
            }
            if (now - commandAt < 700) return;
            int count = Observer.CommandShots;
            bool denied = Observer.CommandDenied;
            bool matched = Observer.EndCommand(accepted, stable && stopped && !owner.ShootData.Shooting);
            if (matched) hits++;
            else if (hits == 0 && attempts == 2) trial.Destination = null;
            Record($"control release id={commandId} shots={count} hits={hits} stable={stable}");
            commandAt = 0;
            if (matched && denied)
            {
                FinishTrial("review-denied-impact");
                return;
            }
            readyAt = now + 100;
            waiting = "settling";
        }
        if (hits >= 2 || attempts >= 5 || now >= trial.StopAt)
        {
            string reason = hits >= 2 ? "sampled" : attempts >= 5 ? "attempt-limit" : waiting;
            Record($"control cell range={range} part={part} attempts={attempts} matches={hits} result={reason}");
            if (++cell == shots.Count)
            {
                FinishTrial("controlled-shooting-complete");
                return;
            }
            if (range != shots[cell].Range) trial.Destination = null;
            aimingSince = 0;
            attempts = hits = candidate = 0;
            trial.StopAt = now + 12000;
            waiting = "placement";
            return;
        }
        if (!active) { waiting = "layer"; return; }
        owner.MovementPause(0.5f);
        owner.SetPose(1f);
        if (trial.Destination == null)
        {
            waiting = "no-clear-lane";
            if (!FindLane(trial, world, actor, player, range) || trial.Destination is not { } destination) return;
            owner.BotsController.DevelopmentTeleportBot(owner, trial.Anchor);
            player.Teleport(destination);
            var lane = destination - trial.Anchor;
            float facing = Mathf.Atan2(lane.x, lane.z) * Mathf.Rad2Deg;
            player.Rotate(new Vector2(Mathf.DeltaAngle(player.Rotation.x, facing), -player.Rotation.y), true);
            readyAt = now + 350;
            aimingSince = 0;
            return;
        }
        if (now < readyAt) return;
        if (!placed)
        {
            waiting = "placement-drift";
            trial.Destination = null;
            return;
        }
        if (trial.Stage == EncounterStage.Positioning)
        {
            StartDamage(slot, player);
            trial.Stage = EncounterStage.Observing;
        }
        var target = player.TryCast<IPlayer>();
        if (!owner.BotsGroup.IsEnemy(target) || !owner.EnemiesController.EnemyInfos.TryGetValue(target, out var enemy)
            || enemy.Person?.ProfileId != player.ProfileId)
        {
            waiting = "no-hostile-target";
            return;
        }
        if (owner.Memory.GoalEnemy?.Person?.ProfileId != player.ProfileId)
        {
            owner.Memory.IsPeace = false;
            owner.Memory.GoalEnemy = enemy;
            waiting = "acquiring";
            return;
        }
        var weapon = owner.WeaponManager;
        var firearm = actor.HandsController?.TryCast<Player.FirearmController>();
        if (firearm?.CurrentFireport == null || weapon?.ShootController == null || !weapon.IsWeaponReady ||
            weapon.IsMelee || weapon.Reload.Reloading || weapon.UnderbarrelLauncherController.IsActive ||
            !owner.ShootData.CanShootByState || owner.ShootData.Shooting || firearm.IsTriggerPressed)
        {
            waiting = $"firearm-not-ready hands={firearm != null} ready={weapon?.IsWeaponReady} reload={weapon?.Reload?.Reloading} state={owner.ShootData.CanShootByState} trigger={firearm?.IsTriggerPressed}";
            return;
        }
        if (!weapon.HaveBullets || (weapon.CurrentWeapon.HasChambers && weapon.CurrentWeapon.ChamberAmmoCount == 0))
        {
            if (waiting != "empty") weapon.TryReloadWeaponOrUnderbarrelLauncher();
            waiting = "empty";
            return;
        }
        if (weapon.CurrentWeapon.FireMode.FireMode != Weapon.EFireMode.single)
        {
            if (waiting != "fire-mode") weapon.ShootController.ChangeFireMode(Weapon.EFireMode.single);
            waiting = "fire-mode";
            return;
        }
        var point = AimPoint(player, part);
        if (!point.HasValue) { waiting = "missing-collider"; return; }
        var muzzle = firearm.CurrentFireport.position;
        var direction = (point.Value - muzzle).normalized;
        owner.Steering.LookToDirection(direction);
        var aim = owner.AimingManager.CurrentAiming;
        aim.SetTarget(new BotAimTarget(point.Value, attackEnemy: true));
        if (aim.TryCast<BotAimingData>() is { } aiming) aiming.EndTargetPoint = point.Value;
        float yaw = Mathf.Atan2(direction.x, direction.z) * Mathf.Rad2Deg;
        float pitch = -Mathf.Asin(direction.y) * Mathf.Rad2Deg;
        actor.Rotate(new Vector2(Mathf.DeltaAngle(actor.Rotation.x, yaw), Mathf.DeltaAngle(actor.Rotation.y, pitch)), true);
        if (aimingSince == 0) aimingSince = now;
        if (now - aimingSince < 300) { waiting = "settling-aim"; return; }
        float angle = Vector3.Angle(firearm.WeaponDirection, direction);
        if (!float.IsFinite(angle) || angle > 0.6f || !firearm.CanPressTrigger())
        {
            waiting = FormattableString.Invariant($"aim-or-trigger angle={angle:F2} canPress={firearm.CanPressTrigger()}");
            return;
        }
        int mask = LayersMaskController.HighPolyWithTerrainMask.value | LayersMaskController.PlayerStaticDoorMask.value;
        bool clear = mask != 0 && !Physics.Linecast(muzzle, point.Value, mask, QueryTriggerInteraction.Ignore) &&
            ClearFlight(muzzle, point.Value, mask) &&
            ClearOfOthers(world, actor, player, muzzle, point.Value);
        if (!clear)
        {
            trial.Destination = null;
            waiting = "obstructed";
            return;
        }
        RestoreHealth(player);
        var rejection = Observer.BeginCommand(commandId + 1, owner, player, part, range, point.Value, clear,
            raid == 1 ? "registered" : "excluded");
        if (rejection != null)
        {
            waiting = rejection;
            readyAt = now + 500;
            return;
        }
        commandId++;
        attempts++;
        stable = true;
        stopped = false;
        commandAt = now;
        aimingSince = 0;
        accepted = owner.ShootData.Shoot();
        if (Observer.CommandShots != 0)
        {
            owner.ShootData.EndShoot();
            stopped = true;
        }
        Record(FormattableString.Invariant($"control fire id={commandId} part={part} range={range} distance={Vector3.Distance(actor.Position, player.Position):F3} angle={angle:F2} accepted={accepted} frame={Time.frameCount}"));
    }

    private static Vector3? AimPoint(Player player, EBodyPart part)
    {
        var type = part == EBodyPart.Head ? EBodyPartColliderType.HeadCommon : EBodyPartColliderType.RibcageUp;
        foreach (var hit in player._hitColliders)
            if (hit != null && hit.BodyPartType == part && hit.BodyPartColliderType == type && hit.Collider.enabled)
            {
                var bounds = hit.Collider.bounds;
                return part == EBodyPart.Head ? bounds.center + Vector3.up * (bounds.extents.y * 0.6f) : bounds.center;
            }
        return null;
    }

    private static bool ClearFlight(Vector3 start, Vector3 end, int mask)
    {
        var path = end - start;
        mask |= LayersMaskController.LowPolyColliderLayerMask.value | LayersMaskController.TransparentLayerMask.value |
            LayersMaskController.HitColliderMask.value;
        return !Physics.SphereCast(start + path.normalized * 0.5f, 0.08f, path.normalized, out _,
            path.magnitude - 1f, mask, QueryTriggerInteraction.Collide);
    }

    private static bool ClearOfOthers(GameWorld world, Player actor, Player player, Vector3 start, Vector3 end)
    {
        var path = end - start;
        foreach (var other in world.AllAlivePlayersList)
        {
            if (other == null || other.Pointer == actor.Pointer || other.Pointer == player.Pointer) continue;
            var delta = other.Position + Vector3.up - start;
            if ((delta - path * Mathf.Clamp01(Vector3.Dot(delta, path) / path.sqrMagnitude)).sqrMagnitude < 2.25f)
                return false;
        }
        return true;
    }

    private bool FindLane(Encounter trial, GameWorld world, Player actor, Player player, int range)
    {
        int end = Math.Min(candidate + 192, (anchors.Count + trialPositions.Length) * 72 + 1);
        int mask = LayersMaskController.HighPolyWithTerrainMask.value | LayersMaskController.PlayerStaticDoorMask.value;
        while (candidate < end)
        {
            int i = candidate++ - 1, index = i / 72;
            if (i < 0 && range < 25) continue;
            var start = i < 0 ? (range == 50 ? new Vector3(-18f, 0f, 12f) : trialPositions[1].Start)
                : index < trialPositions.Length ? trialPositions[index].Start : anchors[index - trialPositions.Length];
            var forward = i < 0 ? Vector3.right : Quaternion.Euler(0, i % 72 * 5, 0) * Vector3.forward;
            if (!NavMesh.SamplePosition(start, out var a, 0.5f, NavMesh.AllAreas) ||
                !NavMesh.SamplePosition(a.position + forward * range, out var b, 0.65f, NavMesh.AllAreas) ||
                !ValidPair(world, player, actor, player, a.position, b.position, range) ||
                !ClearFlight(a.position + Vector3.up * 1.4f, b.position + Vector3.up * 1.4f, mask) ||
                !Physics.Raycast(a.position + Vector3.up * 0.35f, Vector3.down, 0.7f, mask, QueryTriggerInteraction.Ignore) ||
                !Physics.Raycast(b.position + Vector3.up * 0.35f, Vector3.down, 0.7f, mask, QueryTriggerInteraction.Ignore) ||
                !ClearOfOthers(world, actor, player, a.position + Vector3.up, b.position + Vector3.up)) continue;
            trial.Anchor = a.position;
            trial.Destination = b.position;
            Record($"control lane range={range} index={i} start={a.position} end={b.position}");
            return true;
        }
        return false;
    }
}
#endif

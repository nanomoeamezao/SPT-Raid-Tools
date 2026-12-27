using System;
using System.Collections.Generic;
using Comfort.Common;
using EFT;
using EFT.Ballistics;
using UnityEngine;
using UnityEngine.AI;
using NativeTask = Il2CppSystem.Threading.Tasks.Task;

namespace RaidDriver;

public sealed partial class Driver
{
    private Encounter? encounter;
    private readonly List<Vector3> anchors = [];
    private static readonly (Vector3 Start, Vector3 End)[] trialPositions = [
        (new(-42f, 1.05f, 36f), new(-42f, 1.05f, 44f)),
        (new(-36f, 1.05f, 48f), new(-38f, 1.22f, 55.7f)),
        (new(59.6f, 0.23f, 43.45f), new(59.6f, 0.36f, 35.5f)),
        (new(10.16f, 0f, -42.6f), new(18.16f, -0.25f, -43.46f))
    ];

    internal bool EncounterStep()
    {
        if (!Entry.Factory) throw new InvalidOperationException("Controlled encounters require daytime Factory.");
        var (game, player) = Exit.TestRaid();
        var world = Singleton<GameWorld>.Instance;
        var botGame = Singleton<IBotGame>.Instance;
        var controller = botGame?.BotsController;
        var spawner = controller?.BotSpawner;
        var roster = controller?.Bots?.BotOwners;
        if (world == null || !string.Equals(world.LocationId, "factory4_day", StringComparison.OrdinalIgnoreCase)
            || botGame?.Pointer != game.Pointer || spawner == null || roster == null)
            throw new InvalidOperationException("Expected the local Factory bot controller.");

        var owners = new List<BotOwner>();
        foreach (var owner in roster)
            if (owner != null) owners.Add(owner);

        long now = Environment.TickCount64;
        if (encounter == null || encounter.Raid != raid)
        {
            if (encounter is { Stage: not EncounterStage.Done })
                throw new InvalidOperationException("The previous encounter did not finish cleanup.");
            encounter = new Encounter(raid, world.Pointer, spawner, owners, scavPair, damageTrial);
        }

        var trial = encounter;
        if (trial.World != world.Pointer || trial.Spawner.Pointer != spawner.Pointer)
            throw new InvalidOperationException("The encounter world or spawner was replaced.");

        try
        {
            trial.Track(owners);
#if COMBAT_PROBE && EDITOR_PROBE
            if (shots.Count != 0 && trial.Stage is EncounterStage.Positioning or EncounterStage.Observing)
            {
                ControlledStep(trial, world, player, now);
                next = now;
                return false;
            }
#endif
            switch (trial.Stage)
            {
                case EncounterStage.Spawning:
#if COMBAT_PROBE && EDITOR_PROBE
                    if (traversal && trial.Spawning == 1 && !Traverse(trial, now))
                    {
                        next = now + 50;
                        break;
                    }
#endif
                    SpawnStep(trial, now);
                    break;
                case EncounterStage.Positioning:
                    PositionStep(trial, world, player, now);
                    next = now + 75;
                    break;
                case EncounterStage.Observing:
                    ObserveEncounter(trial, now);
                    next = now + 75;
                    break;
                case EncounterStage.Cleanup:
                    CleanEncounter(trial, game, world, owners, now);
                    break;
            }
        }
        catch
        {
            trial.Detach();
            throw;
        }

        return trial.Stage == EncounterStage.Done;
    }

    private void SpawnStep(Encounter trial, long now)
    {
        var slot = trial.Pair[trial.Spawning];
        if (slot.Spawn == null)
        {
            if (trial.Spawning > 0 && !trial.Pair[0].Alive)
            {
                BeginEncounterCleanup(trial, "inconclusive first-bot-left-before-pair", now);
                return;
            }
            trial.StopAt = now + 45000;
            slot.Started = true;
            var parameters = new BotSpawnParams { Id_spawn = slot.Token };
            slot.Spawn = trial.Spawner.SpawnBotByTypeForce(1, slot.Role, BotDifficulty.normal, parameters)
                ?? throw new InvalidOperationException("Bot spawn returned no task.");
            Record($"encounter spawn-request slot={trial.Spawning + 1} role={slot.Role}");
            return;
        }

        if (slot.Spawn.IsCompletedSuccessfully && slot.Alive)
        {
            var owner = slot.Owner!;
            var bot = owner.GetPlayer;
            if (!bot.IsAI || string.IsNullOrEmpty(slot.ProfileId) || owner.Role != slot.Role || owner.Side != slot.Side
                || bot.Profile?.Info?.Settings?.BotDifficulty != BotDifficulty.normal)
            {
                BeginEncounterCleanup(trial, "inconclusive unexpected-bot-profile", now);
                return;
            }

            Record($"encounter spawn-verified slot={trial.Spawning + 1} role={slot.Role} side={slot.Side}");
            if (++trial.Spawning == trial.Pair.Length)
            {
                if (trial.Pair.Length == 2 && trial.Pair[0].ProfileId == trial.Pair[1].ProfileId)
                    throw new InvalidOperationException("Controlled spawn profiles overlap.");
                trial.Stage = EncounterStage.Positioning;
                trial.StopAt = now + 3000;
            }
            return;
        }

        if (slot.Spawn.IsCompleted && !slot.Spawn.IsCompletedSuccessfully)
            BeginEncounterCleanup(trial, "inconclusive spawn-failed", now);
        else if (now >= trial.StopAt)
        {
            Record($"encounter spawn-observed slot={trial.Spawning + 1} correlated={slot.Owner != null} other-matching={slot.UnrelatedMatching}");
            BeginEncounterCleanup(trial, slot.Spawn.IsCompleted ? "inconclusive missing-owned-activation" : "inconclusive spawn-pending", now);
        }
    }

    private void PositionStep(Encounter trial, GameWorld world, Player player, long now)
    {
        var first = trial.Pair[0];
        var second = damageTrial ? null : trial.Pair[1];
        if (!first.Alive || second is { Alive: false })
        {
            BeginEncounterCleanup(trial, "inconclusive lost-before-placement", now);
            return;
        }

        var a = first.Owner!.GetPlayer;
        var b = second == null ? player : second.Owner!.GetPlayer;
        if (trial.Destination is { } placed)
        {
            if (Vector3.Distance(a.Position, trial.Anchor) <= 1.5f && Vector3.Distance(b.Position, placed) <= 1.5f
                && (second != null || player.MovementContext.IsGrounded)
                && NavMesh.SamplePosition(a.Position, out var firstPoint, 0.6f, NavMesh.AllAreas)
                && NavMesh.SamplePosition(b.Position, out var secondPoint, 0.6f, NavMesh.AllAreas)
                && ValidPair(world, player, a, b, firstPoint.position, secondPoint.position))
            {
                trial.Stage = EncounterStage.Observing;
                trial.StopAt = now + 20000;
                if (second == null)
                {
                    StartDamage(first, player);
                }
                else
                {
                    if (combatTrial) Record($"combat pair first={a.GetInstanceID()} second={b.GetInstanceID()} frame={Time.frameCount}");
                    Record($"pair hostility first={first.Owner.BotsGroup?.IsEnemy(b.TryCast<IPlayer>())} second={second.Owner!.BotsGroup?.IsEnemy(a.TryCast<IPlayer>())}");
                }
                Record(FormattableString.Invariant($"encounter placement-verified slot1=({a.Position.x:F2},{a.Position.y:F2},{a.Position.z:F2}) slot2=({b.Position.x:F2},{b.Position.y:F2},{b.Position.z:F2})"));
            }
            else if (now >= trial.StopAt)
            {
                Record(FormattableString.Invariant($"placement offset={Vector3.Distance(b.Position, placed):F2} distance={Vector3.Distance(a.Position, b.Position):F2}"));
                BeginEncounterCleanup(trial, "inconclusive placement-unverified", now);
            }
            return;
        }

        if (second != null && (Acquired(first, second) || Acquired(second, first)))
        {
            BeginEncounterCleanup(trial, "inconclusive paired-target-already-known", now);
            return;
        }

        var forward = Vector3.ProjectOnPlane(a.LookDirection, Vector3.up).normalized;
        bool controlled = combatTrial || damageTrial;
        for (int i = 0; i < (controlled ? trialPositions.Length : anchors.Count + 8); i++)
        {
            var start = controlled ? trialPositions[i].Start : i < 8 ? a.Position : anchors[i - 8];
            if (!NavMesh.SamplePosition(start, out var anchor, 0.6f, NavMesh.AllAreas)) continue;
            var direction = i < 8 ? Quaternion.Euler(0, i * 45, 0) * forward : forward;
            var point = controlled ? trialPositions[i].End : anchor.position + direction * 8;
            if (!NavMesh.SamplePosition(point, out var sample, 0.6f, NavMesh.AllAreas)
                || !ValidPair(world, player, a, b, anchor.position, sample.position))
                continue;

            trial.Anchor = anchor.position;
            if (controlled) Record($"fixture index={i}");
            trial.Destination = sample.position;
            trial.StopAt = now + 2500;
            if (!first.Matches(first.Owner) || (second != null && !second.Matches(second.Owner)))
                throw new InvalidOperationException("Lost identity before teleport.");
            if (Vector3.Distance(a.Position, anchor.position) > 0.6f)
                first.Owner.BotsController.DevelopmentTeleportBot(first.Owner, anchor.position);
            if (Vector3.Distance(b.Position, sample.position) > 0.6f)
            {
                if (second == null) player.Teleport(sample.position);
                else second.Owner!.BotsController.DevelopmentTeleportBot(second.Owner, sample.position);
                Record(FormattableString.Invariant($"placement initial-offset={Vector3.Distance(b.Position, sample.position):F2}"));
            }
            if (second != null)
            {
                first.Listen(b.ProfileId);
                second.Listen(a.ProfileId);
            }
            return;
        }

        if (now >= trial.StopAt) BeginEncounterCleanup(trial, "inconclusive no-clear-navmesh-pair", now);
    }

    private void StartDamage(EncounterBot first, Player player)
    {
        RestoreHealth(player);
        Record("damage ready full-health");
        var actor = first.Owner!.GetPlayer;
        first.Listen(actor.ProfileId, player);
        Record($"damage start shooter={actor.GetInstanceID()} frame={Time.frameCount}");
    }

    private static void RestoreHealth(Player player)
    {
        var health = player.ActiveHealthController;
        if (health.DamageCoeff != 0.1f)
            throw new InvalidOperationException("Damage coefficient changed before placement");
        health.RestoreFullHealth();
        if (!health.GetBodyPartHealth(EBodyPart.Head, false).AtMaximum
            || !health.GetBodyPartHealth(EBodyPart.Chest, false).AtMaximum || health.DamageCoeff != 0.1f)
            throw new InvalidOperationException("Test PMC needs full head and chest health before damage");
    }

    private static bool ValidPair(GameWorld world, Player player, Player a, Player b, Vector3 first, Vector3 second, int range = 0)
    {
        float distance = Vector3.Distance(first, second);
        if ((range == 0 ? distance is < 5 or > 12 : MathF.Abs(distance - range) > 0.2f)
            || MathF.Abs(first.y - second.y) > 0.6f
            || (b.Pointer != player.Pointer &&
                (Vector3.Distance(first, player.Position) < 10 || Vector3.Distance(second, player.Position) < 10)))
            return false;

        int geometry = LayersMaskController.HighPolyWithTerrainMask.value | LayersMaskController.PlayerStaticDoorMask.value;
        if (geometry == 0 || Physics.Linecast(first + Vector3.up * 1.4f, second + Vector3.up * 1.4f, geometry, QueryTriggerInteraction.Ignore)
            || Physics.CheckCapsule(first + Vector3.up * 0.4f, first + Vector3.up * 1.55f, 0.25f, geometry, QueryTriggerInteraction.Ignore)
            || Physics.CheckCapsule(second + Vector3.up * 0.4f, second + Vector3.up * 1.55f, 0.25f, geometry, QueryTriggerInteraction.Ignore))
            return false;

        foreach (var other in world.AllAlivePlayersList)
            if (other != null && other.Pointer != a.Pointer && other.Pointer != b.Pointer
                && (Vector3.Distance(first, other.Position) < 5 || Vector3.Distance(second, other.Position) < 5))
                return false;

        var path = new NavMeshPath();
        return NavMesh.CalculatePath(first, second, NavMesh.AllAreas, path) && path.status == NavMeshPathStatus.PathComplete;
    }

    private void ObserveEncounter(Encounter trial, long now)
    {
        var first = trial.Pair[0];
        if (damageTrial)
        {
            if (first.Alive && !(first.HeadHit && first.BodyHit) && now < trial.StopAt) return;
            Record($"damage end frame={Time.frameCount}");
            BeginEncounterCleanup(trial, first.Hit ? "player-hit" : "no-player-hit", now);
            return;
        }
        var second = trial.Pair[1];
        ObserveTarget(first, second, 1);
        ObserveTarget(second, first, 2);
        if ((first.Hit || second.Hit) && (first.Acquired || second.Acquired))
        {
            if (combatTrial && first.Alive && second.Alive && now < trial.StopAt) return;
            BeginEncounterCleanup(trial, "pass paired-acquisition-and-bullet-hit", now);
        }
        else if (!first.Alive || !second.Alive || now >= trial.StopAt)
            BeginEncounterCleanup(trial, "inconclusive incomplete-paired-combat", now);

        void ObserveTarget(EncounterBot actor, EncounterBot target, int index)
        {
            if (actor.Acquired || !actor.Alive || target.ProfileId == null) return;
            if (!Acquired(actor, target)) return;
            actor.Acquired = true;
            Record($"encounter acquired slot={index}");
        }
    }

    private static bool Acquired(EncounterBot bot, EncounterBot target)
    {
        if (target.ProfileId == null) return false;
        if (bot.Owner!.Memory?.GoalEnemy?.Person?.ProfileId == target.ProfileId) return true;
#if SAIN_PROBE
        var sain = SAIN.Components.BotController.BotSpawnController.Instance?.GetSAIN(bot.Owner);
        return sain?.GoalEnemy?.EnemyProfileId == target.ProfileId ||
            sain?.EnemyController?.GetEnemy(target.ProfileId, true)?.IsVisible == true;
#else
        return false;
#endif
    }

    private void BeginEncounterCleanup(Encounter trial, string outcome, long now)
    {
        trial.Outcome = outcome;
        trial.StopAt = now + (combatTrial && outcome.StartsWith("pass ") ? 45000 : 20000);
        trial.Stage = EncounterStage.Cleanup;
        foreach (var bot in trial.Pair) bot.StopListening();
        if (damageTrial)
        {
            Record($"damage cleanup {outcome}");
            return;
        }
        Record($"encounter observed {outcome} acquisition={trial.Pair[0].Acquired || trial.Pair[1].Acquired} paired-hit={trial.Pair[0].Hit || trial.Pair[1].Hit}");
    }

    private void CleanEncounter(Encounter trial, LocalGame game, GameWorld world, List<BotOwner> roster, long now)
    {
        if (now >= trial.StopAt)
        {
            Record("encounter cleanup-timeout");
            throw new InvalidOperationException("Controlled encounter cleanup could not be verified.");
        }

        bool pending = false;
        for (int i = 0; i < trial.Pair.Length; i++)
        {
            var slot = trial.Pair[i];
            if (slot.Cleaned || !slot.Started) continue;
            if (combatTrial && i == 0 && slot.Alive && now < trial.StopAt - 20000)
            {
                pending = true;
                continue;
            }
            if (slot.Spawn?.IsCompleted != true)
            {
                pending = true;
                continue;
            }
            if (slot.Owner == null && slot.OwnerPointer == 0) continue;

            var live = roster.Find(bot => bot.Pointer == slot.OwnerPointer);
            if (live != null)
            {
                if (!slot.Matches(live)) throw new InvalidOperationException("Lost identity before despawn.");
                if (slot.Despawn == null && slot.DespawnAt == 0 && slot.Alive && slot.ProfileId != null)
                {
                    slot.PlayerPointer = live.GetPlayer.Pointer;
                    foreach (var entry in game._bots)
                        if (entry.Value?.Pointer == slot.PlayerPointer) slot.PlayerKey = entry.Key;
                    Record($"pair bot-roster slot={i + 1} matched={slot.PlayerKey != null} count={game._bots.Count}");
                    live.ShootData?.EndShoot();
                    if (live.WeaponManager?.ShootController is { IsAiming: true } weapon)
                    {
                        weapon.SetAim(false);
                        Record($"pair lowered weapon slot={i + 1} aiming={weapon.IsAiming}");
                    }
                    live.Deactivate();
                    live.HearingSensor?.Dispose();
                    slot.DespawnAt = now + 1500;
                }
                else if (slot.Despawn == null && slot.DespawnAt > 0 && now >= slot.DespawnAt)
                {
                    if (live.GetPlayer?.Pointer != slot.PlayerPointer || live.GetPlayer.ProfileId != slot.ProfileId)
                        throw new InvalidOperationException("Controlled player changed before despawn.");
                    slot.Despawn = game.BotDespawn(live)
                        ?? throw new InvalidOperationException("Bot despawn returned no task.");
                    if (!slot.Despawn.IsCompletedSuccessfully) return;
                }
            }
            if (live != null || !CleanupConfirmed(slot, world))
            {
                pending = true;
                continue;
            }
            if (slot.PlayerKey != null && game._bots.TryGetValue(slot.PlayerKey, out var stale))
            {
                if (stale?.Pointer != slot.PlayerPointer)
                    throw new InvalidOperationException("Controlled player registry entry changed.");
                if (stale != null)
                {
                    pending = true;
                    continue;
                }
                if (!game._bots.Remove(slot.PlayerKey))
                    throw new InvalidOperationException("Failed to remove destroyed test player.");
                Record($"removed destroyed player slot={i + 1}");
            }
            slot.Cleaned = true;
            Record($"encounter cleanup-verified slot={i + 1}");
        }

        if (pending) return;
        if (combatTrial) Record($"combat end frame={Time.frameCount}");
        trial.Detach();
        trial.Stage = EncounterStage.Done;
        Record($"encounter outcome {trial.Outcome}");
    }

    private static bool CleanupConfirmed(EncounterBot slot, GameWorld world)
    {
        if (slot.Despawn != null && !slot.Despawn.IsCompletedSuccessfully || !slot.Removed || slot.ProfileId == null)
            return false;
        foreach (var player in world.RegisteredPlayers)
            if (player?.ProfileId == slot.ProfileId) return false;
        foreach (var player in world.AllAlivePlayersList)
            if (player?.ProfileId == slot.ProfileId) return false;
#if SAIN_PROBE
        if (SAIN.Components.BotController.BotSpawnController.Instance?.GetSAIN(slot.ProfileId) != null) return false;
#endif
        return true;
    }

    private enum EncounterStage { Spawning, Positioning, Observing, Cleanup, Done }

    private sealed class Encounter(int raid, nint world, BotSpawner spawner, List<BotOwner> existing, bool scav, bool damage)
    {
        internal readonly int Raid = raid;
        internal readonly nint World = world;
        internal readonly BotSpawner Spawner = spawner;
        internal readonly EncounterBot[] Pair = damage ? [new(WildSpawnType.assault, EPlayerSide.Savage)] : [
            scav && raid == 2 ? new(WildSpawnType.pmcUSEC, EPlayerSide.Usec) : new(WildSpawnType.pmcBEAR, EPlayerSide.Bear),
            scav ? new(WildSpawnType.assault, EPlayerSide.Savage) : new(WildSpawnType.pmcUSEC, EPlayerSide.Usec)];
        private readonly HashSet<nint> original = new(existing.ConvertAll(bot => bot.Pointer));
        private Il2CppSystem.Action<BotOwner>? removedHandler;
        internal EncounterStage Stage;
        internal int Spawning;
        internal long StopAt;
        internal Vector3 Anchor;
        internal Vector3? Destination;
        internal string? Outcome;

        internal void Track(List<BotOwner> owners)
        {
            if (Stage == EncounterStage.Done) return;
            if (removedHandler == null)
            {
                removedHandler = (Action<BotOwner>)(owner =>
                {
                    if (owner == null) return;
                    foreach (var slot in Pair)
                        if (slot.OwnerPointer == owner.Pointer) slot.Removed = true;
                });
                Spawner.add_OnBotRemoved(removedHandler);
            }

            foreach (var slot in Pair)
            {
                if (!slot.Started) continue;
                slot.UnrelatedMatching = 0;
                foreach (var owner in owners)
                {
                    if (original.Contains(owner.Pointer)) continue;
                    if (!slot.Matches(owner))
                    {
                        if (owner.Role == slot.Role) slot.UnrelatedMatching++;
                        continue;
                    }
                    if (slot.OwnerPointer != 0 && slot.OwnerPointer != owner.Pointer)
                        throw new InvalidOperationException("Ambiguous controlled spawn identity.");
                    var profileId = owner.GetPlayer?.ProfileId;
                    if (slot.ProfileId != null && profileId != null && slot.ProfileId != profileId)
                        throw new InvalidOperationException("Controlled spawn profile changed.");
                    slot.Owner = owner;
                    slot.OwnerPointer = owner.Pointer;
                    slot.ProfileId ??= profileId;
                }
            }
        }

        internal void Detach()
        {
            foreach (var slot in Pair) slot.StopListening();
            if (removedHandler != null && Spawner != null) Spawner.remove_OnBotRemoved(removedHandler);
            removedHandler = null;
        }
    }

    private sealed class EncounterBot(WildSpawnType role, EPlayerSide side)
    {
        internal readonly WildSpawnType Role = role;
        internal readonly EPlayerSide Side = side;
        internal readonly string Token = Guid.NewGuid().ToString("N");
        internal NativeTask? Spawn, Despawn;
        internal long DespawnAt;
        internal BotOwner? Owner;
        internal nint OwnerPointer;
        internal nint PlayerPointer;
        internal string? PlayerKey;
        internal string? ProfileId;
        internal int UnrelatedMatching;
        internal bool Started, Acquired, Cleaned;
        internal volatile bool Removed, HeadHit, BodyHit;
        internal bool Hit => HeadHit || BodyHit;
        private Player? hitPlayer;
        private Il2CppSystem.Action<DamageInfo, EBodyPart, float>? hitHandler;

        internal bool Alive => Matches(Owner) && Owner!.BotState == EBotState.Active && !Owner.IsDead
            && Owner.GetPlayer is { } player && player != null && player.HealthController?.IsAlive == true;

        internal bool Matches(BotOwner? owner) => owner != null && owner.SpawnProfileData?.SpawnParams?.Id_spawn == Token;

        internal void Listen(string counterpart, Player? target = null)
        {
            hitPlayer = target ?? Owner!.GetPlayer;
            hitHandler = (Action<DamageInfo, EBodyPart, float>)((damage, part, _) =>
            {
                if (damage.DamageType != EDamageType.Bullet || damage.Player?.iPlayer?.ProfileId != counterpart) return;
                if (part == EBodyPart.Head) HeadHit = true;
                else BodyHit = true;
            });
            hitPlayer.add_BeingHitAction(hitHandler);
        }

        internal void StopListening()
        {
            if (hitPlayer != null && hitHandler != null) hitPlayer.remove_BeingHitAction(hitHandler);
            hitHandler = null;
            hitPlayer = null;
        }
    }
}

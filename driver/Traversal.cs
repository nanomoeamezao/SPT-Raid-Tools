#if COMBAT_PROBE && EDITOR_PROBE
using System;
using DrakiaXYZ.BigBrain.Brains;
using EFT;
using SAIN.Components.BotController;
using SAIN.Layers;
using SAIN.Models.Enums;
using SAIN.Preset.GlobalSettings.Categories;
using UnityEngine;
using UnityEngine.AI;

namespace RaidDriver;

public sealed class TraversalLayer(BotOwner owner, int priority)
    : SAINLayer(owner, priority, BuildLayerName("Factory traversal"), ESAINLayer.Run)
{
    internal static BotOwner? Runner;

    internal static void Register() =>
        BrainManager.AddCustomLayer(typeof(TraversalLayer), [.. AIBrains.AllowedPMCBrains], 110);

    public override bool IsActive()
    {
        bool active = Runner?.Pointer == BotOwner.Pointer && GetBotComponent();
        CheckActiveChanged(active);
        return active;
    }

    public override Action GetNextAction() => new(typeof(TraversalAction), "Factory traversal");
}

public sealed class TraversalAction(BotOwner owner) : BotAction(owner, nameof(TraversalAction))
{
    public override void Update(CustomLayer.ActionData data)
    {
        Bot.Mover.SetTargetPose(1f);
        Bot.Mover.SetTargetMoveSpeed(1f);
    }
}

public sealed partial class Driver
{
    private bool traversal;
    private int traversed;
    private int runnerUnit;
    private bool running;

    private bool Traverse(Encounter trial, long now)
    {
        if (traversed == raid) return true;
        bool End(string result)
        {
            Record($"traversal end unit={runnerUnit} frame={Time.frameCount} result={result}");
            TraversalLayer.Runner = null;
            runnerUnit = 0;
            traversed = raid;
            running = false;
            return true;
        }

        var slot = trial.Pair[0];
        if (!slot.Alive) return End("lost");
        var owner = slot.Owner!;
        var player = owner.GetPlayer;
        var start = raid == 1 ? new Vector3(9.03f, -2.65f, 19.97f) : new Vector3(-19.91f, -3.89f, -7.77f);
        var goal = raid == 1 ? new Vector3(13.69f, 0.227f, 24.124f) : new Vector3(-21.8f, 0.074f, -18.2f);
        var bot = BotSpawnController.Instance?.GetSAIN(owner);
        if (TraversalLayer.Runner == null)
        {
            runnerUnit = player.GetInstanceID();
            int mask = player.MovementContext.GroundMask;
            if (!NavMesh.SamplePosition(start, out var point, 0.45f, NavMesh.AllAreas)
                || !Physics.Raycast(point.position + Vector3.up * 0.45f, Vector3.down, out var floor, 0.9f,
                    mask, QueryTriggerInteraction.Ignore)
                || Physics.CheckCapsule(point.position + Vector3.up * 0.4f, point.position + Vector3.up * 1.55f,
                    0.25f, mask, QueryTriggerInteraction.Ignore)) return End("no-placement");
            Record(FormattableString.Invariant($"traversal place unit={runnerUnit} frame={Time.frameCount} floor={floor.point.y:F3}"));
            TraversalLayer.Runner = owner;
            bot?.Mover.Stop();
            owner.BotsController.DevelopmentTeleportBot(owner, point.position);
            trial.StopAt = now + 4000;
            return false;
        }
        if (player.GetInstanceID() != runnerUnit) return End("lost");
        if (!running)
        {
            if (now >= trial.StopAt) return End("no-placement");
            if (bot == null || !bot.SAINLayersActive || BrainManager.GetActiveLayer(owner) is not TraversalLayer
                || !player.MovementContext.IsGrounded || Vector3.Distance(player.Position, start) > 0.6f
                || Vector3.Distance(bot.NavMeshPosition, start) > 0.6f) return false;
            Record($"traversal start unit={runnerUnit} frame={Time.frameCount}");
            if (!bot.Mover.RunToPoint(goal, true, 0.4f, ESprintUrgency.High, false)) return End("no-path");
            trial.StopAt = now + 20000;
            running = true;
            return false;
        }
        if (player.Position.y < start.y - 1f) return End("unsupported");
        if (player.MovementContext.IsGrounded && Vector3.Distance(player.Position, goal) < 0.65f) return End("arrived");
        return now >= trial.StopAt && End("timeout");
    }
}
#endif

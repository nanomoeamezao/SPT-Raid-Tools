#if COMBAT_PROBE
using System;
using System.Linq;
using Comfort.Common;
using EFT;
using EFT.Interactive;
using SAIN.Components.BotController;
using UnityEngine;
using UnityEngine.AI;

namespace RaidDriver;

public sealed partial class Driver
{
    private Door? trialDoor;
    private Vector3 stand;
    private int soundRaid, soundStage;
    private float soundUntil;

    private void PlaceNearListener(Player player)
    {
        int mask = LayersMaskController.HighPolyWithTerrainMask.value | LayersMaskController.PlayerStaticDoorMask.value;
        foreach (var owner in Singleton<IBotGame>.Instance.BotsController.Bots.BotOwners)
        {
            if (owner == null || owner.IsDead || owner.BotState != EBotState.Active
                || owner.Role is not (WildSpawnType.pmcBEAR or WildSpawnType.pmcUSEC)
                || BotSpawnController.Instance?.GetSAIN(owner) is not { } bot || bot.HasEnemy) continue;
            var behind = bot.Position - Vector3.ProjectOnPlane(bot.Player.LookDirection, Vector3.up).normalized * 1.8f;
            if (mask == 0 || !NavMesh.SamplePosition(behind, out var hit, 0.4f, NavMesh.AllAreas)
                || Vector3.Distance(hit.position, bot.Position) is < 1.3f or > 2.3f
                || Physics.CheckCapsule(hit.position + Vector3.up * 0.4f, hit.position + Vector3.up * 1.55f,
                    0.25f, mask, QueryTriggerInteraction.Ignore)
                || Physics.Linecast(hit.position + Vector3.up, bot.Position + Vector3.up, mask, QueryTriggerInteraction.Ignore))
                continue;
            player.Teleport(hit.position);
            Record($"listener nearby unit={bot.Player.GetInstanceID()} frame={Time.frameCount}");
            return;
        }
        Record("listener placement unavailable");
    }

    private bool SoundStep()
    {
        var (_, player) = Exit.TestRaid();
        if (soundRaid != raid)
        {
            soundRaid = raid;
            soundStage = 0;
            trialDoor = null;
            Record($"sound-control frame={Time.frameCount}");
            SAIN.Components.BotManagerComponent.Instance.BotHearing.PlayAISound(player.TryCast<IPlayer>(),
                SAIN.Preset.Shared.Enums.SAINSoundType.GearSound, player.Position, 1.125f, 1f);
            soundUntil = Time.time + 2;
        }
        if (Time.time < soundUntil)
        {
            if (soundStage == 4)
            {
                player.Move(Vector2.up);
                next = Environment.TickCount64;
            }
            return false;
        }

        void Mark(string cue, float seconds)
        {
            Record($"sound {cue} frame={Time.frameCount}");
            soundUntil = Time.time + seconds;
            soundStage++;
        }

        bool BreachUnavailable(string reason)
        {
            Record($"breach inconclusive {reason}");
            Mark("unavailable", 0);
            trialDoor = null;
            soundStage = 8;
            return true;
        }

        switch (soundStage)
        {
            case 0:
                PlaceNearListener(player);
                Mark("silence", 2);
                break;
            case 1:
                if (player.HandsController?.TryCast<Player.FirearmController>() is not { IsAiming: false } weapon)
                    throw new InvalidOperationException("Sound trial requires an equipped, lowered firearm");
                Mark("aim", 2);
                weapon.SetAim(true);
                break;
            case 2:
                Mark("lower", 2);
                player.HandsController?.TryCast<Player.FirearmController>()?.SetAim(false);
                break;
            case 3:
                Mark("walk", 1.5f);
                next = Environment.TickCount64;
                break;
            case 4:
                player.Move(Vector2.zero);
                Mark("settle", 2);
                break;
            case 5:
                var reference = new Vector3(-35.27f, 1.45f, 9.24f);
                int candidates = 0, sampled = 0;
                foreach (var door in UnityEngine.Object.FindObjectsOfType<Door>()
                    .Where(d => d != null && d.enabled && d.Operatable && d.CanBeBreached && !d.IsBroken
                        && d.CanInteractWithBreach && d.DoorState == EDoorState.Shut && d.TryCast<SlidingDoor>() == null)
                    .OrderBy(d => Vector3.SqrMagnitude(d.transform.position - reference)))
                {
                    candidates++;
                    var axis = WorldInteractiveObject.GetRotationAxis(door.DoorForward, door.transform);
                    foreach (var direction in new[] { axis, -axis })
                    {
                        var point = door.GetBreakInParameters(door.transform.position + direction).InteractionPosition;
                        if (!NavMesh.SamplePosition(point, out var hit, 1.5f, NavMesh.AllAreas)) continue;
                        sampled++;
                        if (Vector3.ProjectOnPlane(point - hit.position, Vector3.up).sqrMagnitude > 0.25f
                            || !door.IsBreachAngle(hit.position) || !door.IsOnBreachSide(hit.position)
                            || Vector3.Distance(hit.position, door.transform.position) > 2.5f) continue;
                        trialDoor = door;
                        stand = hit.position;
                        break;
                    }
                    if (trialDoor != null) break;
                }
                if (trialDoor == null) return BreachUnavailable($"no-door candidates={candidates} sampled={sampled}");
                Mark("place", 2);
                Record(FormattableString.Invariant($"breach position=({stand.x:F2},{stand.y:F2},{stand.z:F2})"));
                player.Teleport(stand);
                break;
            case 6:
                if (trialDoor == null || trialDoor.DoorState != EDoorState.Shut || !player.MovementContext.IsGrounded
                    || !trialDoor.IsBreachAngle(player.Position) || !trialDoor.IsOnBreachSide(player.Position)
                    || Vector3.Distance(player.Position, stand) > 0.5f)
                    return BreachUnavailable("placement-unverified");
                var interaction = Door.Interact(player, EInteractionType.Breach);
                if (!interaction.Succeeded) return BreachUnavailable("interaction-refused");
                Mark("breach", 5);
                player.StartInteraction(trialDoor, interaction.Value, null);
                break;
            case 7:
                Mark("end", 0);
                Record($"breach broken={trialDoor?.IsBroken} state={trialDoor?.DoorState}");
                trialDoor = null;
                return true;
            default:
                return true;
        }
        return false;
    }
}
#endif

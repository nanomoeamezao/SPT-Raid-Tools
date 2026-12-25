#if SAIN_PROBE
using System.Collections.Generic;
using Comfort.Common;
using EFT;
using EFT.Interactive;
using SAIN.Components.BotController;
using UnityEngine;

namespace RaidDriver;

public sealed partial class Driver
{
    private sealed class Activity(int id)
    {
        public readonly int Id = id;
        public string? Target;
        public bool Visible, Lost, Shooting, Medic, Danger, Searching;
        public int? Reload;
        public Door? Door;
    }

    private readonly Dictionary<nint, Activity> combat = [];

    private void ObserveCombat()
    {
        Exit.TestRaid();
        foreach (var owner in Singleton<IBotGame>.Instance.BotsController.Bots.BotOwners)
        {
            if (owner == null || owner.BotState != EBotState.Active || owner.IsDead
                || BotSpawnController.Instance?.GetSAIN(owner) is not { } bot) continue;
            if (!combat.TryGetValue(owner.Pointer, out var state))
            {
                state = new Activity(combat.Count + 1);
                combat.Add(owner.Pointer, state);
                Record($"combat bot={state.Id} role={owner.Role} weapon={bot.Info?.WeaponInfo?.EWeaponClass}");
            }
            void Event(string what) => Record($"combat bot={state.Id} {what}");

            var enemy = bot.GoalEnemy;
            if (state.Target != enemy?.EnemyProfileId)
            {
                state.Target = enemy?.EnemyProfileId;
                state.Visible = state.Lost = false;
            }
            if (enemy != null && state.Visible != enemy.IsVisible)
            {
                state.Visible = enemy.IsVisible;
                if (state.Visible) Event(state.Lost ? "reacquired" : "visible");
                else
                {
                    int mask = LayersMaskController.HighPolyWithTerrainMask.value | LayersMaskController.PlayerStaticDoorMask.value;
                    bool blocked = Physics.Linecast(bot.Position + Vector3.up * 1.4f, enemy.EnemyPosition + Vector3.up * 1.4f,
                        mask, QueryTriggerInteraction.Ignore);
                    Event($"lost blocked={blocked}");
                    state.Lost = true;
                }
            }

            bool shooting = owner.ShootData?.Shooting == true;
            if (shooting && !state.Shooting) Event($"shooting weapon={bot.Info?.WeaponInfo?.EWeaponClass}");
            state.Shooting = shooting;
            if (owner.WeaponManager?.Reload is { } reload)
            {
                if (reload.Reloading) state.Reload ??= reload.BulletCount;
                else if (state.Reload is { } before)
                {
                    Event($"reload before={before} after={reload.BulletCount}");
                    state.Reload = null;
                }
            }
            bool medic = owner.Medecine?.Using == true;
            if (state.Medic != medic) Event(medic ? "meds-start" : "meds-stop");
            state.Medic = medic;
            bool danger = bot.Grenade?.GrenadeDangerPoint != null;
            if (danger && !state.Danger) Event("grenade-danger");
            state.Danger = danger;
            bool searching = bot.Search?.SearchActive == true;
            if (state.Searching != searching) Event(searching ? "search-start" : "search-stop");
            state.Searching = searching;
            if (bot.DoorOpener?.Interacting == true && state.Door == null)
            {
                state.Door = bot.DoorOpener.GetActiveDoor().Door;
                Event($"door action={bot.DoorOpener.InteractionType} state={state.Door?.DoorState}");
            }
            else if (state.Door != null && bot.DoorOpener?.Interacting == false && state.Door.DoorState != EDoorState.Interacting)
            {
                Event($"door-end state={state.Door.DoorState}");
                state.Door = null;
            }
        }
    }
}
#endif

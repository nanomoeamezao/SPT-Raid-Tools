using System;
using System.Collections.Generic;
using System.Linq;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using EFT;
using HarmonyLib;
using SAIN.Models.Preset.Personalities;

namespace RaidObserver;

[BepInDependency(MixerId)]
public sealed partial class Observer
{
    private const string MixerId = "com.chazut.sainpersonalitymixer";
    private static readonly Dictionary<string, (int Count, string Choice)> rolls = new();
    private BasePlugin mixerPlugin = null!;

    private sealed partial class Stats
    {
        public int MixerRolls { get; set; }
        public string? MixerChoice { get; set; }
    }

    partial void StartMixer()
    {
        mixerPlugin = (BasePlugin)IL2CPPChainloader.Instance.Plugins[MixerId].Instance;
        mixerPlugin.Log.LogEvent += (_, entry) =>
        {
            if (entry.Data is not string line || !line.StartsWith("PMC personality: ", StringComparison.Ordinal)) return;
            var pair = line.Split(" -> ");
            if (pair.Length != 2) return;
            var id = pair[0].Split(": ").Last();
            rolls[id] = (rolls.GetValueOrDefault(id).Count + 1, pair[1].Replace(" ", ""));
        };
    }

    static partial void SampleMixer(BotOwner bot, Stats stats)
    {
        if (!rolls.Remove(bot.ProfileId, out var roll)) return;
        stats.MixerRolls += roll.Count;
        stats.MixerChoice = roll.Choice;
    }

    partial void EndMixer(ref object? report)
    {
        var target = AccessTools.Method(typeof(PersonalityDictionary), nameof(PersonalityDictionary.GetPersonality));
        string[] names = ["Normal", "Chad", "Wreckless", "Rat", "Snapping Turtle", "Coward", "Timmy", "GigaChad"];
        var config = mixerPlugin.Config;
        report = new {
            active = Harmony.GetPatchInfo(target)?.Prefixes.Any(p => p.owner == MixerId) == true,
            enabled = config["1. General", "Enabled"].BoxedValue,
            logging = config["1. General", "Log assignments"].BoxedValue,
            weights = names.Select(name => config["2. Personality chances", name].BoxedValue).ToArray(),
            unmatchedRolls = rolls.Values.Sum(roll => roll.Count)
        };
        rolls.Clear();
    }
}

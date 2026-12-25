#if SAIN_PROBE
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection.Emit;
using System.Text.Json;
using System.Text.Json.Nodes;
using BepInEx.Unity.IL2CPP.Configuration;
using HarmonyLib;
using SAIN;
using SAIN.Editor;
using SAIN.Preset.Server;
using SAIN.Preset.Shared.Enums;
using SAIN.Preset.Shared.Models.WS;
using SPTushonka.Common.Http;
using UnityEngine;

namespace RaidDriver;

public sealed partial class Driver
{
    private enum EditorPhase { Start, AwaitRepaint, Save, Done }

    private const string EditorDefaultName = "Default";
    private const string EditorPresetPrefix = "RaidDriver-EditorTrial-";
    private const string EditorPresetCreator = "RaidDriver";
    private const float EditorDefaultGunshotRange = 1f;
    private const float EditorTrialGunshotRange = 1.25f;
    private const string EditorCustomRoute = "/sain/presets/custom/";
    private static readonly JsonSerializerOptions EditorResponseOptions = new() { PropertyNameCaseInsensitive = true };

    private EditorPhase editorPhase;
    private Harmony? editorPatch;
    private static bool editorF6Pending, editorF6Seen, editorRepaint;

    private bool EditorStep(string? token = null)
    {
        if (editorPhase == EditorPhase.Done) return true;
        if (!Entry.Ready()) return false;
        RequireEditorDefault();

        switch (editorPhase)
        {
            case EditorPhase.Start when token != null:
                VerifyAndDeleteEditorPreset(token);
                editorPhase = EditorPhase.Done;
                return true;

            case EditorPhase.Start:
                RequireEditorPermission();
                if (SAINEditor.DisplayingWindow) throw new InvalidOperationException("SAIN editor already open");
                if (SAINPlugin.OpenEditorConfigEntry?.Value is not { MainKey: KeyCode.F6 } shortcut
                    || shortcut.Modifiers?.Any() == true || SAINPlugin.OpenEditorButton?.Value != false)
                    throw new InvalidOperationException("Expected the unmodified F6 editor shortcut");

                editorPatch = new Harmony("local.spt.raiddriver.editor-trial");
                editorPatch.Patch(AccessTools.Method(typeof(SAINEditor), nameof(SAINEditor.ManualUpdate)),
                    transpiler: new HarmonyMethod(typeof(Driver), nameof(InjectEditorShortcut)));
                editorPatch.Patch(AccessTools.Method(typeof(SAINEditor), "MainWindowFunc"),
                    postfix: new HarmonyMethod(typeof(Driver), nameof(ObserveEditorRepaint)));
                editorF6Seen = editorRepaint = false;
                editorF6Pending = true;
                editorPhase = EditorPhase.AwaitRepaint;
                return false;

            case EditorPhase.AwaitRepaint:
                if (!editorRepaint) return false;
                Record("editor-f6-repaint");
                CancelEditorTrial();
                if (SAINEditor.DisplayingWindow) throw new InvalidOperationException("SAIN editor did not close");
                Record("editor-closed");
                editorPhase = EditorPhase.Save;
                return false;

            case EditorPhase.Save:
                SaveEditorPreset();
                editorPhase = EditorPhase.Done;
                return true;

            default:
                throw new InvalidOperationException("Unexpected editor phase");
        }
    }

    private static IEnumerable<CodeInstruction> InjectEditorShortcut(IEnumerable<CodeInstruction> instructions)
    {
        var code = instructions.ToList();
        var original = AccessTools.Method(typeof(KeyboardShortcut), nameof(KeyboardShortcut.IsDown));
        var call = code.Single(instruction => instruction.Calls(original));
        call.opcode = OpCodes.Call;
        call.operand = AccessTools.Method(typeof(Driver), nameof(ReadEditorShortcut));
        return code;
    }

    private static bool ReadEditorShortcut(ref KeyboardShortcut shortcut)
    {
        if (!editorF6Pending || shortcut.MainKey != KeyCode.F6 || shortcut.Modifiers?.Any() == true)
            return shortcut.IsDown();

        editorF6Pending = false;
        editorF6Seen = true;
        return true;
    }

    private static void ObserveEditorRepaint()
    {
        if (editorF6Seen && SAINEditor.DisplayingWindow && Event.current?.type == EventType.Repaint)
            editorRepaint = true;
    }

    private void CancelEditorTrial()
    {
        if (editorPatch == null) return;
        editorF6Pending = false;
        if (editorF6Seen && SAINEditor.DisplayingWindow) SAINEditor.ToggleGUI();
        editorF6Seen = editorRepaint = false;
        editorPatch.UnpatchSelf();
        editorPatch = null;
    }

    private void SaveEditorPreset()
    {
        RequireEditorPermission();
        var bundle = ReadEditorDefault();
        var token = Guid.NewGuid().ToString("N");
        var name = EditorPresetPrefix + token;
        if (ListEditorPresets().Contains(name, StringComparer.OrdinalIgnoreCase) || GetEditorPreset(name) != null)
            throw new InvalidOperationException("Disposable preset already exists");

        var info = bundle["Info"]!;
        info["Name"] = name;
        info["Description"] = EditorPresetDescription(token);
        info["Creator"] = EditorPresetCreator;
        info["DateCreated"] = DateTime.UtcNow.ToString("O");
        info["IsCustom"] = true;
        info["CanEditName"] = true;
        bundle["GlobalSettings"]!["Hearing"]!["GunshotAudioMultiplier"] = EditorTrialGunshotRange;

        Record($"editor-preset-key {token}");
        ServerPresetClient.SaveCustom(name, bundle.ToJsonString());
        RequireOwnedEditorPreset(GetEditorPreset(name), token);
        RequireEditorDefault();
        Record("editor-save-readback-default-retained");
    }

    private void VerifyAndDeleteEditorPreset(string token)
    {
        if (!Guid.TryParseExact(token, "N", out var key) || key.ToString("N") != token)
            throw new InvalidOperationException("Invalid disposable preset token");

        RequireEditorPermission();
        ReadEditorDefault();
        var name = EditorPresetPrefix + token;
        if (!PresetSync.TryGetCustomBundle(name, out var loaded) || loaded.Info is not { IsCustom: true } info
            || info.Name != name || info.Creator != EditorPresetCreator || info.Description != EditorPresetDescription(token)
            || info.BaseSAINDifficulty != SAINDifficulty.hard
            || loaded.GlobalSettings?.Hearing?.GunshotAudioMultiplier != EditorTrialGunshotRange)
            throw new InvalidOperationException("Fresh SAIN preset load did not contain the trial preset");

        RequireOwnedEditorPreset(GetEditorPreset(name), token);
        Record("editor-restart-readback");

        var names = ListEditorPresets();
        if (!names.Contains(name, StringComparer.Ordinal)
            || (names.Length == 1 && !HasDefaultEditorServerConfig()))
            throw new InvalidOperationException("Cannot safely delete the trial preset");

        if (!ServerPresetClient.DeleteCustom(name))
            throw new InvalidOperationException("Server did not confirm trial preset deletion");
        if (GetEditorPreset(name) != null || ListEditorPresets().Contains(name, StringComparer.OrdinalIgnoreCase))
            throw new InvalidOperationException("Trial preset still exists after cleanup");

        PresetSync.ApplyRemoteChange(new SAINPresetSyncMessage { PresetName = name, Change = EPresetSyncChange.Deleted });
        RequireEditorDefault();
        Record("editor-preset-deleted-default-retained");
    }

    private static void RequireEditorPermission()
    {
        if (!RequestHandler.IsLocal || !Uri.TryCreate(RequestHandler.Host, UriKind.Absolute, out var host) || !host.IsLoopback)
            throw new InvalidOperationException("Editor trial requires a local SPT server");

        var config = JsonSerializer.Deserialize<EditorConfig>(RequestHandler.GetJson("/sain/config"), EditorResponseOptions);
        if (config?.EditingAllowed != true || !string.IsNullOrEmpty(config.ForcedPresetName)
            || !ServerConfigClient.EditingAllowed || ServerConfigClient.ForcedActive)
            throw new InvalidOperationException("SAIN server does not permit the editor trial");
    }

    private static void RequireEditorDefault()
    {
        var preset = SAINPlugin.LoadedPreset;
        if (preset?.Info is not { IsCustom: false, Name: EditorDefaultName, BaseSAINDifficulty: SAINDifficulty.hard }
            || preset.GlobalSettings?.Hearing?.GunshotAudioMultiplier != EditorDefaultGunshotRange)
            throw new InvalidOperationException("Expected the unmodified SAIN Default preset");
    }

    private static JsonNode ReadEditorDefault()
    {
        var defaults = JsonNode.Parse(ServerPresetClient.GetGeneratedDefaults())?.AsArray();
        if (defaults?.Count != 6) throw new InvalidOperationException("Expected six generated SAIN presets");

        var preset = defaults.Single(item => item?["Info"]?["Name"]?.GetValue<string>() == EditorDefaultName)!;
        var info = preset["Info"]!;
        if (info["IsCustom"]?.GetValue<bool>() != false || info["BaseSAINDifficulty"]?.GetValue<string>() != "hard"
            || preset["GlobalSettings"]?["Hearing"]?["GunshotAudioMultiplier"]?.GetValue<float>() != EditorDefaultGunshotRange)
            throw new InvalidOperationException("Unexpected server Default preset");

        return preset;
    }

    private static string[] ListEditorPresets() =>
        JsonSerializer.Deserialize<string[]>(RequestHandler.GetJson(EditorCustomRoute + "list"))
        ?? throw new InvalidOperationException("Missing custom preset list");

    private static JsonNode? GetEditorPreset(string name) =>
        ServerPresetClient.GetCustom(name) is { } json ? JsonNode.Parse(json) : null;

    private static void RequireOwnedEditorPreset(JsonNode? bundle, string token)
    {
        var info = bundle?["Info"];
        if (info?["Name"]?.GetValue<string>() != EditorPresetPrefix + token
            || info["Creator"]?.GetValue<string>() != EditorPresetCreator
            || info["Description"]?.GetValue<string>() != EditorPresetDescription(token)
            || info["IsCustom"]?.GetValue<bool>() != true || info["BaseSAINDifficulty"]?.GetValue<string>() != "hard"
            || bundle?["GlobalSettings"]?["Hearing"]?["GunshotAudioMultiplier"]?.GetValue<float>() != EditorTrialGunshotRange)
            throw new InvalidOperationException("Server preset did not match the trial marker and value");
    }

    private static string EditorPresetDescription(string token) => "Disposable SAIN editor roundtrip " + token;

    private static bool HasDefaultEditorServerConfig()
    {
        var folder = Path.Combine(BepInEx.Paths.GameRootPath, "SPT_Runtime", "user", "mods", "Solarint-SAIN-ServerMod");
        if (!File.Exists(Path.Combine(folder, "SAINServerMod.dll"))) return false;
        try { File.GetAttributes(Path.Combine(folder, "ServerConfig.json")); }
        catch (FileNotFoundException) { return true; }
        return false;
    }

    private sealed record EditorConfig(bool? EditingAllowed, string? ForcedPresetName);
}
#endif

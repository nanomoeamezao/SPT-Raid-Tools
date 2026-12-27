using System;
using Comfort.Common;
using EFT;
using EFT.UI;
using EFT.UI.Screens;
using EFT.UI.SessionEnd;

namespace RaidDriver;

internal static class Exit
{
    private const string ProfileName = "SPTRaidTest";
    private const string MainMenu = "results-main-menu";
    private const string HealthNext = "results-health-next";
    private const string HealthSkip = "results-health-skip";
    private const string SkipHealthMessage = "Attention! Your health is low. Skip health treatment and proceed to the MAIN MENU?";

    internal static (LocalGame Game, Player Player) TestRaid()
    {
        var world = Singleton<GameWorld>.Instance;
        var game = Singleton<AbstractGame>.Instance?.TryCast<LocalGame>();
        if (world == null || !world.IsLocalGame()
            || !string.Equals(world.LocationId, Entry.MapId, StringComparison.OrdinalIgnoreCase)
            || game == null || game.Status != GameStatus.Started
            || game._raidSettings is not { mode: ELocalMode.PVE_OFFLINE,
                transitionType: ELocationTransition.None or ELocationTransition.Common })
            throw new InvalidOperationException($"Expected a started local {Entry.MapId} raid.");

        var player = world.MainPlayer;
        if (player == null || !player.IsYourPlayer || player.HealthController?.IsAlive != true
            || player.Profile?.Nickname != ProfileName || string.IsNullOrEmpty(player.ProfileId)
            || player.ProfileId != game.ProfileId)
            throw new InvalidOperationException("Expected the active SPTRaidTest raid player.");

        return (game, player);
    }

    internal static void EndRaid()
    {
        var (game, player) = TestRaid();
        game.Stop(player.ProfileId, ExitStatus.Left, string.Empty, 0);
    }

    internal static string? Step(string? previous, bool killed)
    {
        if (Singleton<GameWorld>.Instance != null) return null;

        var current = EftScreenManager._instance?.CurrentScreenController;
        if (current == null || current.Closed) return null;

        var preloader = PreloaderUI.Instance;
        var itemUi = ItemUiContext.Instance;
        if (preloader?.ErrorScreen is { isActiveAndEnabled: true }
            || itemUi?.ScrolledMessageWindowActive == true)
            return null;

        var message = preloader?.MessageScreen;
        bool windowOpen = itemUi?.MessageWindowActive == true;
        var window = windowOpen ? itemUi!._messageWindow : null;
        bool messageActive = message != null && message.isActiveAndEnabled;
        if (messageActive || windowOpen)
        {
            if (windowOpen && (messageActive || window == null || !window.isActiveAndEnabled)
                || previous is not (MainMenu or HealthNext)
                || current.ScreenType != EEftScreenType.HealthTreatment)
                return null;

            var treatment = current.TryCast<HealthTreatmentScreen.HealthTreatmentScreenController>();
            if (treatment?.Profile?.Nickname != ProfileName
                || treatment.Screen is not { isActiveAndEnabled: true })
                return null;

            var text = messageActive ? message!._messageText?.text : window!._message?.text;
            if (!IsSkipHealthMessage(text)) return null;
            return Click(messageActive ? message!._primaryButton : window!.AcceptButton, HealthSkip, previous);
        }

        var screens = SessionEndUI.Instance;
        if (screens == null) return null;

        return current.ScreenType switch
        {
            EEftScreenType.ExitStatus => AdvanceExitStatus(),
            EEftScreenType.KillList when screens.SessionResultKillList is { isActiveAndEnabled: true } kills
                && current.TryCast<SessionResultKillList.KillListScreenController>()?.Session?.Profile?.Nickname == ProfileName
                => Click(kills._nextButton, "results-kills-next", previous),
            EEftScreenType.SessionStatistics when screens.SessionResultStatistics is { isActiveAndEnabled: true } statistics
                && current.TryCast<SessionResultStatistics.SessionStatisticsScreenController>()?.Profile?.Nickname == ProfileName
                => Click(statistics._nextButton, "results-statistics-next", previous),
            EEftScreenType.SessionExperience when screens.SessionResultExperienceCount is { isActiveAndEnabled: true } experience
                && current.TryCast<SessionResultExperienceCount.SessionExperienceScreenController>()?.Profile?.Nickname == ProfileName
                => Click(experience._nextButton, "results-experience-next", previous),
            EEftScreenType.HealthTreatment when previous != HealthSkip && screens.HealthTreatmentScreen is { isActiveAndEnabled: true } health
                && current.TryCast<HealthTreatmentScreen.HealthTreatmentScreenController>()?.Profile?.Nickname == ProfileName
                => Click(health._nextButton, HealthNext, previous),
            _ => null
        };

        string? AdvanceExitStatus()
        {
            var result = current.TryCast<SessionResultExitStatus.ExitStatusScreenController>();
            if (result?.ActiveProfile?.Nickname != ProfileName || result.ExitStatus != (killed ? ExitStatus.Killed : ExitStatus.Left)
                || screens.SessionResultExitStatus is not { isActiveAndEnabled: true } screen
                || previous != null)
                return null;

            return Click(screen._mainMenuButton, MainMenu, previous)
                ?? Click(screen._nextButton, "results-exit-next", previous);
        }
    }

    private static string? Click(DefaultUIButton? button, string action, string? previous)
    {
        if (action == previous || button == null || !button.isActiveAndEnabled || !button.Interactable
            || button.OnClick == null)
            return null;

        button.OnClick.Invoke();
        return action;
    }

    private static bool IsSkipHealthMessage(string? text) =>
        text != null && string.Join(' ', text.Replace("<b>", "").Replace("</b>", "")
            .Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)) == SkipHealthMessage;
}

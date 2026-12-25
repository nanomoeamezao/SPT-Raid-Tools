using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Text;
using Comfort.Common;
using EFT.Settings;
using EFT.Settings.Graphics;
using UnityEngine;

namespace RaidDriver;

internal sealed class TestDisplay(bool low, Guid target, bool invisible)
{
    internal bool Invisible { get; } = invisible;
    private bool requestedSize;

    [ComImport, Guid("A5CD92FF-29BE-454C-8D04-D82879FB3F1B"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IDesktopManager
    {
        void IsWindowOnCurrentVirtualDesktop(nint window, [MarshalAs(UnmanagedType.Bool)] out bool current);
        void GetWindowDesktopId(nint window, out Guid desktop);
        void MoveWindowToDesktop(nint window, in Guid desktop);
    }

    private delegate bool Visit(nint window, nint state);
    [DllImport("user32.dll")] private static extern bool EnumWindows(Visit callback, nint state);
    [DllImport("user32.dll")] private static extern nint GetForegroundWindow();
    [DllImport("user32.dll")] private static extern bool ShowWindow(nint window, int command);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(nint window, out uint pid);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] private static extern int GetClassName(nint window, StringBuilder name, int length);
    [DllImport("kernel32.dll")] private static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] private static extern nint GetThreadDesktop(uint threadId);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool GetUserObjectInformation(nint handle, int index, StringBuilder value, int bytes, out int needed);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool GetUserObjectInformation(nint handle, int index, out int value, int bytes, out int needed);

    internal static TestDisplay? Attach(string directory, Action<string> record)
    {
        string path = Path.Combine(directory, $"{Environment.ProcessId}.launch");
        var options = Environment.GetEnvironmentVariable("SPT_RAID_DISPLAY");
        if (options == null)
        {
            if (!File.Exists(path)) return null;
            var marker = new FileInfo(path);
            if (marker.Length > 80 || marker.LastWriteTimeUtc < System.Diagnostics.Process.GetCurrentProcess().StartTime.ToUniversalTime())
                throw new InvalidDataException();
            options = File.ReadAllText(path);
            File.Delete(path);
        }
        var parts = options.Split(' ');
        if (parts.Length != 3 || parts[2] is not ("--background-warp" or "--background" or "--start" or "--invisible" or "--invisible-warp"))
            throw new InvalidDataException();
        var renderer = SystemInfo.graphicsDeviceName;
        record($"renderer {renderer}");
        var reduced = bool.Parse(parts[0]);
        var test = new TestDisplay(reduced, Guid.Parse(parts[1]), parts[2] is "--invisible" or "--invisible-warp");
        if (reduced)
        {
            string folder = Path.Combine(directory, "LowSettings");
            if (!File.Exists(Path.Combine(folder, "Graphics.ini"))) throw new FileNotFoundException();
            SettingsManager.OldSettingsFolderPath = SettingsManager.SettingsFolderPath = folder;
            record("graphics isolated");
        }
        Application.runInBackground = true;
        if (OperatingSystem.IsWindows()) test.Place(record);
        if (parts[2] is "--background-warp" or "--invisible-warp")
        {
            if (renderer != "Microsoft Basic Render Driver")
                throw new InvalidOperationException("WARP renderer unavailable");
            UnityEngine.Rendering.OnDemandRendering.renderFrameInterval = 60;
            record($"render interval={UnityEngine.Rendering.OnDemandRendering.renderFrameInterval}");
        }
        record($"display-accepted {options}");
        return test;
    }

    internal bool WindowReady(Action<string> record)
    {
        if (!low || (Screen.fullScreenMode == FullScreenMode.Windowed && Screen.width == 800 && Screen.height == 600))
        {
            requestedSize = false;
            return true;
        }
        if (!requestedSize)
        {
            requestedSize = true;
            record($"window request 800x600 from {Screen.fullScreenMode}");
            Screen.SetResolution(800, 600, FullScreenMode.Windowed);
        }
        return false;
    }

    [SupportedOSPlatform("windows")]
    private void Place(Action<string> record)
    {
        if (Invisible)
        {
            const int objectName = 2, receivesInput = 6;
            var desktop = GetThreadDesktop(GetCurrentThreadId());
            var name = new StringBuilder(64);
            if (desktop == 0 || target == Guid.Empty ||
                !GetUserObjectInformation(desktop, objectName, name, name.Capacity * sizeof(char), out _) ||
                name.ToString() != $"RaidTools-{target:N}" ||
                !GetUserObjectInformation(desktop, receivesInput, out int active, sizeof(int), out _) || active != 0)
                throw new InvalidOperationException("Expected the private non-input desktop");
            record("desktop=invisible input=False");
            return;
        }
        if (target == Guid.Empty) return;
        var type = Type.GetTypeFromCLSID(new Guid("AA509086-5CA9-4C25-8F95-589D3C07B48A"), true)!;
        var manager = (IDesktopManager)Activator.CreateInstance(type)!;
        nint game = 0, console = 0;
        EnumWindows((window, _) =>
        {
            GetWindowThreadProcessId(window, out uint pid);
            if (pid != Environment.ProcessId) return true;
            var name = new StringBuilder(128);
            GetClassName(window, name, name.Capacity);
            if (name.ToString() == "UnityWndClass") game = window;
            if (name.ToString() == "ConsoleWindowClass") console = window;
            return true;
        }, 0);
        if (game == 0) throw new InvalidOperationException("No EFT window");
        if (GetForegroundWindow() == game)
        {
            MoveConsole();
            MoveIfNeeded(game);
        }
        else
        {
            MoveIfNeeded(game);
            MoveConsole();
        }
        manager.IsWindowOnCurrentVirtualDesktop(game, out var current);
        record($"desktop=2 current={current}");

        void MoveConsole()
        {
            if (console == 0) return;
            try { MoveIfNeeded(console); }
            catch (COMException error) { record($"console {error.HResult:X}"); }
        }

        void MoveIfNeeded(nint window)
        {
            manager.GetWindowDesktopId(window, out var actual);
            if (actual == target) return;
            const int minimize = 6, showWithoutActivation = 4;
            bool foreground = GetForegroundWindow() == window;
            if (foreground)
            {
                record(window == game ? "minimize game" : "minimize console");
                ShowWindow(window, minimize);
            }
            try
            {
                if (GetForegroundWindow() == window) throw new InvalidOperationException("EFT still has focus");
                manager.MoveWindowToDesktop(window, in target);
                manager.GetWindowDesktopId(window, out actual);
                if (actual != target) throw new InvalidOperationException("Wrong desktop");
            }
            finally
            {
                if (foreground) ShowWindow(window, showWithoutActivation);
            }
        }
    }

    internal void Check(Action<string> record)
    {
        if (OperatingSystem.IsWindows()) Place(record);
        if (!low) return;
        var settings = Singleton<SettingsManager>.Instance.Graphics.Settings;
        record($"display {Screen.width}x{Screen.height} {Screen.fullScreenMode} background={Application.runInBackground} " +
            $"texture={settings.TextureQuality.Value} shadows={settings.ShadowsQuality.Value} " +
            $"visibility={settings.OverallVisibility.Value} lod={settings.LodBias.Value} " +
            $"sampling={settings.SuperSampling.Value} aa={settings.AntiAliasing.Value} " +
            $"ssao={settings.Ssao.Value} ssr={settings.SSR.Value} light={settings.VolumetricLight.Value} " +
            $"fps={settings.LobbyFramerate.Value}/{settings.GameFramerate.Value} preset-min-ssao={GraphicsPreset._veryLow?._ssao}");
    }
}

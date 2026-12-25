import hashlib
import http.client
import json
import os
import re
import ssl
import subprocess
import sys
import winreg
import zlib
from pathlib import Path
from uuid import UUID


server = "127.0.0.1:6969"
manifest = Path(__file__).parent / "bin/Release/net10.0/install.sha256"
files = (
    "EscapeFromTarkov.exe",
    "GameAssembly.dll",
    "EscapeFromTarkov_Data/il2cpp_data/Metadata/global-metadata.dat",
    "BepInEx/plugins/sptushonka/SPTushonka.Core.dll",
)


def desktop_ready(target=None):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops") as key:
        ids = winreg.QueryValueEx(key, "VirtualDesktopIDs")[0]
        current = winreg.QueryValueEx(key, "CurrentVirtualDesktop")[0]
    return (len(ids) >= 32 and ids[:16] == current
            and (target is None or ids[16:32] == target.bytes_le))


def request(connection, route):
    connection.request("PUT", "/launcher/v2/" + route, zlib.compress(b'{"username":"SPTRaidTest"}'))
    response = connection.getresponse()
    data = response.read()
    if response.status != 200:
        raise ValueError(f"Local SPT {route} failed")
    if data.startswith(b"\x78"):
        data = zlib.decompress(data)
    return json.loads(data)["Response"]


def validate(profile, saved):
    profile_id = profile["profileId"]
    info = saved["info"]
    if (profile["username"] != "SPTRaidTest" or profile["nickname"] != "SPTRaidTest"
            or profile.get("invalidOrUnloadableProfile", False) is not False
            or profile["wipe"] is not False or info["wipe"] is not False
            or info["username"] != "SPTRaidTest" or info["id"] != profile_id
            or saved["characters"]["pmc"]["Info"]["Nickname"] != "SPTRaidTest"
            or saved["characters"]["pmc"]["_id"] != profile_id):
        raise ValueError("Expected the intact local SPTRaidTest copy without a wipe")


def prepare(game):
    user = game / "SPT_Runtime/user"
    hashes = manifest.read_text(encoding="ascii").splitlines()
    for path, digest in zip(files, hashes, strict=True):
        with (game / path).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest().upper() != digest:
                raise ValueError(f"Unexpected {path}. Check your install and rebuild the plugins.")
    context = ssl.create_default_context(cafile=str(user / "certs/server.crt"))
    connection = http.client.HTTPSConnection(server, context=context, timeout=10)
    try:
        if request(connection, "login") is not True:
            raise ValueError("Local SPTRaidTest login failed")
        profile = request(connection, "profile")
    finally:
        connection.close()
    profile_id = profile["profileId"]
    if not re.fullmatch("[0-9a-f]{24}", profile_id):
        raise ValueError("Invalid local profile identifier")
    validate(profile, json.loads((user / "profiles" / (profile_id + ".json")).read_bytes()))
    return profile_id


def start(game, profile_id, background, warp=False, *, display=None):
    target = None
    invisible = False
    if display is not None:
        low, guid, mode = display.split(" ")
        target = UUID(guid)
        invisible = mode in ("--invisible", "--invisible-warp")
        expected = "--start"
        if background:
            expected = "--invisible" if invisible else "--background"
            if warp:
                expected += "-warp"
        if (mode != expected or low not in ("True", "False") or bool(target.int) != background
                or warp and (not background or low != "True")):
            raise ValueError("Inconsistent display options")
    config = "{'BackendUrl':'https://" + server + "','Version':'live','MatchingVersion':'live'}"
    environment = os.environ.copy()
    environment.pop("__COMPAT_LAYER", None)
    environment.pop("SPT_RAID_DISPLAY", None)
    if display is not None:
        environment["SPT_RAID_DISPLAY"] = display
    graphics = ["-force-d3d11", "-force-driver-type-warp", "-force-gfx-direct"] if warp else ["-force-gfx-jobs", "native"]
    if invisible:
        graphics.extend(["-screen-fullscreen", "0"])
    args = [str(game / "EscapeFromTarkov.exe"), *graphics, "-token=" + profile_id, "-config=" + config]
    if invisible:
        import private_desktop

        return private_desktop.launch(args, game, environment, target)
    startup = subprocess.STARTUPINFO()
    if background:
        if not desktop_ready(target):
            raise ValueError("Desktop 1 must be active and Desktop 2 unchanged")
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 4
    process = subprocess.Popen(args, cwd=game, startupinfo=startup,
                               env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return process.pid


if __name__ == "__main__":
    try:
        modes = ("--check", "--start", "--background", "--background-warp", "--invisible", "--invisible-warp")
        if len(sys.argv) not in (3, 4) or sys.argv[1] not in modes:
            sys.exit("Use the test runner or --check GAME_DIR")
        mode = sys.argv[1]
        display = sys.argv[3] if len(sys.argv) == 4 else None
        if (display is None and mode.startswith("--invisible")) or (display is not None and not display.endswith(" " + mode)):
            sys.exit("Missing or inconsistent display options")
        game = Path(sys.argv[2]).resolve(strict=True)
        token = prepare(game)
        if mode == "--check":
            print("Local SPTRaidTest login, file hashes, profile identity and wipe check passed")
        else:
            print(start(game, token, mode != "--start", mode.endswith("-warp"), display=display))
    except FileNotFoundError:
        sys.exit("Missing game file, hash manifest, certificate or profile. Check the install and build first.")
    except Exception as error:
        sys.exit(f"SPT launch preflight failed ({type(error).__name__})")

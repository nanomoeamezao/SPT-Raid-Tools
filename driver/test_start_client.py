import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import start_client


class DirectLaunchTests(unittest.TestCase):
    def test_invisible_child_owns_a_non_input_desktop_after_launch_returns(self):
        from private_desktop import launch

        child = """
import ctypes as c, json, os, sys
from pathlib import Path
user = c.WinDLL("user32", use_last_error=True)
user.GetThreadDesktop.restype = c.c_void_p
handle = c.c_void_p(user.GetThreadDesktop(c.windll.kernel32.GetCurrentThreadId()))
name, active = c.create_unicode_buffer(256), c.c_int()
for index, value in ((2, name), (6, active)):
    if not user.GetUserObjectInformationW(handle, index, c.byref(value), c.sizeof(value), None):
        raise c.WinError(c.get_last_error())
folder = Path.cwd()
os.chdir(folder.parent)
pending = folder / "pending"
pending.write_text(json.dumps([os.getpid(), name.value, active.value, os.environ["SPT_RAID_DISPLAY"], sys.argv[1]]))
pending.rename(folder / "result")
"""
        with tempfile.TemporaryDirectory(prefix="raid test ") as folder:
            target = uuid4()
            display = f"True {target} --invisible-warp"
            args = [sys.executable, "-I", "-B", "-S", "-c", child, "quoted argument 雪"]
            pid = launch(args, Path(folder), dict(os.environ, SPT_RAID_DISPLAY=display), target)
            result = Path(folder) / "result"
            deadline = time.monotonic() + 10
            while not result.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(json.loads(result.read_text()), [pid, "RaidTools-" + target.hex, 0, display, args[-1]])

    def test_invisible_launch_needs_no_virtual_desktop_and_never_retries_visibly(self):
        with patch("private_desktop.launch") as launch, patch("subprocess.Popen") as visible, \
                patch("winreg.OpenKey", side_effect=AssertionError("unexpected virtual desktop query")):
            target = uuid4()
            launch.return_value = 123
            for warp in (True, False):
                mode = "--invisible-warp" if warp else "--invisible"
                display = f"{warp} {target} {mode}"
                pid = start_client.start(Path.cwd(), "1" * 24, True, warp, display=display)
                self.assertEqual(pid, 123)
                args, game, env, actual = launch.call_args.args
                self.assertEqual((game, actual, env["SPT_RAID_DISPLAY"]), (Path.cwd(), target, display))
                self.assertEqual("-force-driver-type-warp" in args, warp)
                self.assertEqual(args[args.index("-screen-fullscreen") + 1], "0")
            launch.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                start_client.start(Path.cwd(), "1" * 24, True, display=display)
            visible.assert_not_called()

    def test_inconsistent_invisible_options_do_not_start_a_client(self):
        with patch("private_desktop.launch") as launch, patch("subprocess.Popen") as visible:
            for background, warp, display in (
                (False, False, f"False {uuid4()} --invisible"),
                (True, True, f"False {uuid4()} --invisible-warp"),
                (True, False, f"True {uuid4()} --invisible-warp"),
                (True, True, f"True {uuid4()} --invisible"),
                (True, False, "False 00000000-0000-0000-0000-000000000000 --invisible"),
            ):
                with self.subTest(display=display), self.assertRaises(ValueError):
                    start_client.start(Path.cwd(), "1" * 24, background, warp, display=display)
            visible.assert_not_called()
            launch.assert_not_called()

    def test_only_the_test_copy_without_a_wipe_is_accepted(self):
        test = "SPTRaidTest"
        identity = "1" * 24
        profile = dict(username=test, nickname=test, profileId=identity, wipe=False)
        info = dict(username=test, id=identity, wipe=False)
        pmc = {"_id": identity, "Info": {"Nickname": test}}
        saved = dict(info=info, characters=dict(pmc=pmc))
        start_client.validate(profile, saved)
        for obj, key, wrong in (
            (profile, "username", "other"), (profile, "nickname", "other"), (profile, "wipe", True),
            (profile, "profileId", "2" * 24), (info, "username", "other"), (info, "wipe", True),
            (pmc, "_id", "2" * 24), (pmc["Info"], "Nickname", "other"),
            (profile, "invalidOrUnloadableProfile", True),
        ):
            with self.subTest(field=key), patch.dict(obj, {key: wrong}), self.assertRaises(ValueError):
                start_client.validate(profile, saved)

    def test_install_changes_stop_before_login(self):
        with tempfile.TemporaryDirectory() as root:
            game = Path(root) / "Test game"
            manifest = Path(root) / "install.sha256"
            hashes = []
            for name in start_client.files:
                path = game / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
                hashes.append(hashlib.sha256(path.read_bytes()).hexdigest().upper())
            with patch.object(start_client, "manifest", manifest), patch("ssl.create_default_context") as tls:
                for rows in (hashes[:-1], hashes + hashes[:1], ["0" * 64] + hashes[1:]):
                    manifest.write_text("\n".join(rows))
                    with self.assertRaises(ValueError):
                        start_client.prepare(game)
                tls.assert_not_called()
                manifest.write_text("\n".join(hashes))
                tls.side_effect = FileNotFoundError
                with self.assertRaises(FileNotFoundError):
                    start_client.prepare(game)
                tls.assert_called_once_with(cafile=str(game / "SPT_Runtime/user/certs/server.crt"))

    def test_no_launch_when_desktop_changes(self):
        with patch.object(start_client, "desktop_ready", return_value=False), patch("subprocess.Popen") as popen:
            with self.assertRaises(ValueError):
                start_client.start(Path.cwd(), "1" * 24, True)
            popen.assert_not_called()

    def test_replaced_second_desktop_stops_background_launch(self):
        primary = bytes(range(16))
        display = "True 18953e11-9061-48fe-9d55-0ec7009c80d9 --background-warp"
        with patch("winreg.OpenKey"), patch("winreg.QueryValueEx") as query, patch("subprocess.Popen") as popen:
            query.side_effect = [(primary + bytes(range(16, 32)), 3), (primary, 3)]
            with self.assertRaises(ValueError):
                start_client.start(Path.cwd(), "1" * 24, True, True, display=display)
            popen.assert_not_called()

    def test_software_rendering_is_isolated_to_the_selected_launch(self):
        with patch.object(start_client, "desktop_ready", return_value=True), patch("subprocess.Popen") as popen:
            for warp in (True, False):
                start_client.start(Path.cwd(), "1" * 24, True, warp)
                args = popen.call_args.args[0]
                self.assertEqual("-force-driver-type-warp" in args, warp)
                self.assertEqual("-force-gfx-jobs" in args, not warp)
                self.assertEqual("-force-gfx-direct" in args, warp)


if __name__ == "__main__":
    unittest.main()

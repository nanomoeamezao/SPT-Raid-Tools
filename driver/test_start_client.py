import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import start_client


class DirectLaunchTests(unittest.TestCase):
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

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_verify import capture


def comparison_capture():
    events = capture()
    events[0]["data"] = dict(timingVersion=2, deathHook=True)
    for event in events:
        world = event["world"]
        if event["kind"] == "menu":
            event["data"] = dict(privateMiB=1000 + world * 40)
        if event["kind"] == "ticks":
            values = [16] * 60 if event["frame"] in (420, 960) else []
            event["data"].update(privateMiB=1100, frameMs=values)
    for world, frame in ((1, 420), (2, 960)):
        tick = next(e for e in events if e["frame"] == frame)
        left = next(e for e in events if e["world"] == world and e["kind"] == "left")
        left["frame"] = frame + 10
        index = events.index(left)
        frames = [16] * 60
        frames[0:8] = [30, 30, 30, 80, 30, 30, 30, 30]
        events.insert(index, dict(frame=frame + 3, world=world, kind="bot_death", data=dict(id=1)))
        events.insert(index + 2, dict(frame=frame + 60, world=world, kind="ticks",
                                     data=dict(tick["data"], active=0, frameMs=frames)))
    return events


class PerformanceTests(unittest.TestCase):
    def run_comparison(self, events):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture.jsonl"
            path.write_text("\n".join(map(json.dumps, events)), encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", str(Path(__file__).with_name("performance.py")), "--comparison", str(path)],
                capture_output=True, text=True, check=False,
            )

    def test_includes_final_bot_death_window_and_measures_private_memory_on_each_menu_return(self):
        result = self.run_comparison(comparison_capture())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("capture 1 60 16 16 16 1 1 8 30 80 80 1000 1040 40", result.stdout)
        self.assertIn("capture 2 60 16 16 16 1 1 8 30 80 80 1040 1080 40", result.stdout)

    def test_roster_removal_cannot_establish_a_death(self):
        events = [event for event in comparison_capture() if event["kind"] != "bot_death"]
        result = self.run_comparison(events)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("no confirmed bot deaths", result.stderr)

    def test_death_window_requires_every_timed_frame(self):
        events = comparison_capture()
        death = next(e for e in events if e["kind"] == "bot_death")
        death["frame"] = 479
        events.remove(death)
        after = next(i for i, e in enumerate(events) if e["world"] == 1 and e["kind"] == "left")
        events[after]["frame"] = 480
        events.insert(after, death)
        result = self.run_comparison(events)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("1 of 1 confirmed bot death windows incomplete", result.stderr)

    def test_stale_death_id_is_rejected(self):
        events = comparison_capture()
        death = next(e for e in events if e["kind"] == "bot_death")
        death["data"]["id"] = 2
        result = self.run_comparison(events)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("untracked active bot death", result.stderr)

    def test_menu_memory_is_required_for_comparison(self):
        events = comparison_capture()
        events[-1]["data"] = None
        result = self.run_comparison(events)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("missing or invalid menu private memory", result.stderr)


if __name__ == "__main__":
    unittest.main()

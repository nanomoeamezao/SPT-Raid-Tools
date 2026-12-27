import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from verify_combat import check


def movement():
    events = []

    def step(frame, kind, x, **other):
        active = kind == "steer"
        row = dict(world=1, id=1, frame=frame, tick=frame / 60, kind=kind, registered=True,
                   layer="SAIN : Combat Layer" if active else "Patrol", active=active,
                   excluded=False, ran=True, commands=1, before=[x, 0, 0], after=[x, 0, 0],
                   destination=[6, 0, 0], path=1, moving=True, corner=0, turn=0)
        events.append(row | other)

    step(1, "move", 0)
    step(2, "move", 0.3)
    step(4, "steer", 1, turn=60)
    step(5, "steer", 1.3, corner=1)
    step(6, "link", 1.4, layer="SAIN : Combat Layer", active=True, commands=0, ran=False)
    step(10, "move", 2)
    step(12, "move", 2.4)
    for frame in (13, 14):
        step(frame, "move", frame, id=2, registered=False, excluded=True)
    return events


def result(events):
    return list(check(map(json.dumps, events)))[0]


class CombatTests(unittest.TestCase):
    def test_confirmed_concurrent_commands_survive_incomplete_staged_encounter(self):
        from test_verify import capture

        log = capture(mixed=True)
        rows = []
        for end in (r for r in log if r["kind"] == "world_end"):
            events = movement()
            events.insert(3, events[2] | dict(kind="move"))
            rows.extend(e | dict(world=end["world"], frame=end["frame"] - 20 + e["frame"]) for e in events)
            rows.append(dict(world=end["world"], frame=end["frame"], kind="end", valid=True))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "raid.jsonl"
            path.write_text("\n".join(map(json.dumps, log)))
            path.with_suffix(".combat").write_text("\n".join(map(json.dumps, rows)))
            path.with_suffix(".driver").write_text("t 2 Done complete")
            run = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("verify_combat.py")), str(path)],
                                 capture_output=True, text=True)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("concurrent", run.stderr)

    def test_controlled_pair_cannot_borrow_ambient_bends_or_handoffs(self):
        from verify_combat import trial_windows

        trace = """t 1 Raid fixture index=2
t 1 Raid combat pair first=-10 second=-20 frame=0
t 1 Raid combat end frame=16"""
        windows = trial_windows(trace, [1])
        rows = [r | dict(unit=-10 * r["id"]) for r in movement()]

        def summarize(events):
            return list(check(map(json.dumps, events), windows))[0]

        report = summarize(rows)
        self.assertEqual((report["fixture"], report["bends"], report["resumed"], report["excludedMoving"]), (2, 1, 1, 1))
        ambient = [r | dict(unit=-30, id=3) if r["kind"] == "steer" else r for r in rows]
        self.assertEqual(summarize(ambient)["bends"], 0)
        self.assertEqual(summarize(ambient)["resumed"], 0)
        windows = trial_windows(trace.replace("frame=0", "frame=3"), [1])
        self.assertEqual(summarize(rows)["resumed"], 0)
        with self.assertRaises(ValueError):
            trial_windows(trace.replace("-20", "-10"), [1])

    def test_steering_round_a_corner_then_return_to_patrol(self):
        report = result(movement())
        self.assertEqual((report["bends"], report["resumed"], report["excludedMoving"]), (1, 1, 1))
        self.assertEqual((report["dual"], report["corrections"]), (0, 0))

    def test_executed_calls_alone_do_not_prove_an_extra_command(self):
        trace = movement()
        for ran, commands, expected in ((False, 0, 0), (True, 0, 0), (True, 1, 1)):
            extra = trace[2] | dict(kind="move", ran=ran, commands=commands)
            self.assertEqual(result(trace[:3] + [extra] + trace[3:])["dual"], expected)

    def test_handoff_correction_and_skipped_link_are_not_combat_corrections(self):
        trace = movement()
        trace[4]["after"] = [-1, 0, 0]
        self.assertEqual(result(trace)["corrections"], 0)
        trace[4].update(ran=True, active=False)
        self.assertEqual(result(trace)["corrections"], 0)
        trace[4].update(active=True)
        self.assertEqual(result(trace)["corrections"], 1)
        trace[4].update(path=None)
        self.assertEqual(result(trace)["corrections"], 0)
        self.assertEqual(result(trace)["pathlessCorrections"], 1)
        trace[4].update(ran=False)
        self.assertEqual(result(trace)["outsideSkips"], 1)

    def test_handoff_requires_observed_movement_by_the_same_actor(self):
        trace = movement()
        self.assertEqual(result(trace[:5] + trace[7:])["resumed"], 0)
        trace[5]["after"] = trace[6]["after"]
        self.assertEqual(result(trace)["resumed"], 0)

    def test_navmesh_guard_requires_executed_excluded_and_handoff_controls(self):
        events = movement()
        for override in (dict(layer="Patrol"), dict(registered=False, excluded=True), dict(active=False)):
            trace = events[:4] + [events[4] | override] + events[5:]
            self.assertEqual(result(trace)["outsideSkips"], 1)
            trace[4]["ran"] = True
            self.assertEqual(result(trace)["outsideSkips"], 0)
        self.assertEqual(result(events)["outsideSkips"], 0)

    def test_move_player_skip_during_patrol_is_reported_separately_from_orbit(self):
        events = movement()
        events[5].update(ran=False, commands=0)
        self.assertEqual(result(events)["outsideMoveSkips"], 1)
        events[5].update(layer="OrbitBrainLayer")
        self.assertEqual(result(events)["outsideMoveSkips"], 0)
        self.assertEqual(result(events)["moveSkipped"], 1)

    def test_slow_steps_count_and_placement_cannot_supply_patrol_distance(self):
        trace = movement()
        trace[6].update(after=[2.03, 0, 0])
        extra = trace[6] | dict(frame=11, after=[2.02, 0, 0])
        trace.insert(6, extra)
        self.assertEqual(result(trace)["resumed"], 0)
        trace[7].update(after=[2.06, 0, 0])
        self.assertEqual(result(trace)["resumed"], 1)
        trace.insert(7, extra | dict(kind="teleport", commands=0, ran=False))
        self.assertEqual(result(trace)["resumed"], 1)
        trace[7]["ran"] = True
        self.assertEqual(result(trace)["resumed"], 0)

    def test_later_placement_does_not_hide_a_concurrent_command(self):
        trace = movement()
        trace.insert(3, trace[2] | dict(kind="move"))
        trace.insert(4, trace[2] | dict(kind="teleport", commands=0))
        self.assertEqual(result(trace)["dual"], 1)

    def test_stale_path_changed_layer_and_unidentified_owner(self):
        trace = movement()
        trace[3]["path"] = 2
        trace[7]["excluded"] = False
        self.assertEqual(result(trace)["bends"], 0)
        self.assertEqual(result(trace)["excludedMoving"], 0)
        trace[2]["layer"] = "Patrol"
        self.assertEqual(result(trace)["steering"], 1)

    def test_missing_data_and_impossible_commands_are_invalid(self):
        for delta in (dict(id=0), dict(frame=-1), dict(after=[0, float("nan"), 0]),
                      dict(ran=False, commands=1), dict(active=1), dict(tick=-1)):
            with self.assertRaises(ValueError):
                result([movement()[0] | delta])
        with self.assertRaises(ValueError):
            result([])
        with self.assertRaises(ValueError):
            result(movement()[::-1])

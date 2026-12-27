import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_verify import capture
from verify_traversal import check, traversal_window


EAST = (9.03, -2.65, 19.97)
PASSAGES = {
    1: (EAST, (11.32, -2.67, 19.86), (14.90, -2.65, 19.80), (14.78, -2.65, 20.56),
        (13.50, -1.92, 20.90), (12.50, -1.03, 21.05), (11.0, 0.03, 21.1), (13.69, 0.227, 24.124)),
    2: ((-19.91, -3.89, -7.77), (-20.47, -2.28, -11.79), (-20.76, -1.10, -14.64),
        (-21.2, 0.085, -17.3), (-21.8, 0.074, -18.2)),
}


def movement(world, start, points):
    positions = [list(points[0])]
    for left, right in zip(points, points[1:]):
        steps = math.ceil(math.dist(left, right) / 0.18)
        positions.extend([a + (b - a) * index / steps for a, b in zip(left, right)] for index in range(1, steps + 1))
    for frame, position in enumerate(positions, start + 1):
        support = dict(grounded=True, state="Run", floor=position[1], collider="Factory floor")
        for kind in ("link", "steer"):
            yield dict(world=world, frame=frame, id=1, unit=-100 * world, kind=kind, registered=True,
                       active=True, excluded=False, moving=True, path=1, layer="SAIN : Factory traversal",
                       before=position, after=position, beforeSupport=support.copy(), afterSupport=support.copy(),
                       ran=kind == "steer", commands=int(kind == "steer"))


def result(events):
    end = events[-1]["frame"] + 1
    rows = [*events, dict(world=1, frame=end + 10, kind="end", valid=True)]
    return check(map(json.dumps, rows), {1: (-100, 0, end, "arrived")}, {1: end + 10})[0]


class TraversalTests(unittest.TestCase):
    def test_paired_cli_checks_lifecycle_and_retains_reports_for_incomplete_combat(self):
        events = capture(mixed=True)
        combat = []
        driver = []
        encounter = (
            "spawn-request slot=1 role=pmcBEAR", "spawn-verified slot=1 role=pmcBEAR side=Bear",
            "spawn-request slot=2 role=pmcUSEC", "spawn-verified slot=2 role=pmcUSEC side=Usec",
            "placement-verified slot1=(0,0,0) slot2=(8,0,0)", "acquired slot=1",
            "observed pass paired-acquisition-and-bullet-hit acquisition=True paired-hit=True",
            "cleanup-verified slot=2", "cleanup-verified slot=1", "outcome pass paired-acquisition-and-bullet-hit",
        )
        for world in (1, 2):
            start = next(r["frame"] for r in events if r["world"] == world and r["kind"] == "world") + 120
            end = next(r["frame"] for r in events if r["world"] == world and r["kind"] == "world_end")
            rows = list(movement(world, start, PASSAGES[world]))
            traversal_end = rows[-1]["frame"] + 1
            combat.extend([*rows, dict(world=world, frame=end, kind="end", valid=True)])
            for action in (f"traversal start unit={-100 * world} frame={start}",
                           f"traversal end unit={-100 * world} frame={traversal_end} result=arrived",
                           "fixture index=0",
                           f"combat pair first={-100 * world} second=-400 frame={traversal_end + 1}",
                           f"combat end frame={end - 1}", *(f"encounter {action}" for action in encounter)):
                driver.append(f"2000-01-01T00:00:00Z {world} Raid {action}")
        driver.append("2000-01-01T00:00:00Z 2 Done complete")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "raid.jsonl"
            path.write_text("\n".join(map(json.dumps, events)))
            path.with_suffix(".combat").write_text("\n".join(map(json.dumps, combat)))

            def verify(trace):
                path.with_suffix(".driver").write_text(trace)
                return subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("verify_traversal.py")), str(path)],
                                      capture_output=True, text=True)

            trace = "\n".join(driver)
            run = verify(trace)
            self.assertEqual(run.returncode, 0, run.stderr)
            first, second = map(json.loads, run.stdout.splitlines()[:2])
            self.assertEqual((len(first["checkpoints"]), len(second["checkpoints"])), (7, 5))
            missed_hit = trace.replace("outcome pass paired-acquisition-and-bullet-hit", "outcome inconclusive incomplete-paired-combat")
            run = verify(missed_hit)
            self.assertEqual(run.returncode, 0, run.stderr)
            for broken in (trace.replace("first=-100", "first=-101"), trace.replace("cleanup-verified slot=2", "cleanup-timeout"),
                           trace.replace("traversal start unit=-100", "traversal marker unit=-100")):
                run = verify(broken)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn('"world": 2', run.stdout)
            combat[12].update(kind="teleport", ran=True)
            path.with_suffix(".combat").write_text("\n".join(map(json.dumps, combat)))
            run = verify(trace.replace("outcome pass", "outcome inconclusive"))
            self.assertEqual(run.returncode, 1, run.stderr)
            self.assertIn("teleport during traversal", run.stdout)
            combat[-1]["frame"] -= 1
            path.with_suffix(".combat").write_text("\n".join(map(json.dumps, combat)))
            run = verify(trace)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("mismatched worlds", run.stderr)

    def test_wrong_floor_and_bypassed_turn_do_not_count(self):
        for points, floor_offset in ((PASSAGES[1], -0.5), (PASSAGES[1][:2] + PASSAGES[1][4:], 0)):
            rows = list(movement(1, 0, points))
            for row in rows:
                row["beforeSupport"]["floor"] += floor_offset
                row["afterSupport"]["floor"] += floor_offset
            report = result(rows)
            self.assertEqual(report["failures"], {})
            self.assertTrue(any("ordered supported checkpoints" in reason for reason in report["missing"]))

    def test_alias_mixing_and_ambient_steering_cannot_supply_control_evidence(self):
        rows = list(movement(1, 0, PASSAGES[1]))
        for row in rows:
            if row["kind"] == "steer":
                row.update(unit=-777, id=9)
        report = result(rows)
        self.assertTrue(all(c["linkSkipped"] and not c["steering"] for c in report["controls"].values()))
        rows[1]["id"] = 1
        self.assertIn("mixed observer identities", result(rows)["missing"])

    def test_unobserved_gap_is_incomplete_and_bad_displacement_fails(self):
        rows = list(movement(1, 0, PASSAGES[1]))
        report = result(rows[:20] + rows[40:])
        self.assertEqual(report["failures"], {})
        self.assertIn("movement frame gap", report["missing"])
        rows[26]["after"] = [12.5, -4.4, 20]
        rows[27].update(kind="teleport", commands=0)
        report = result(rows)
        for failure in ("position discontinuity", "teleport during traversal", "below traversal floor"):
            self.assertIn(failure, report["failures"])

    def test_airborne_stair_step_can_recover_but_sustained_loss_fails(self):
        rows = list(movement(1, 0, PASSAGES[1]))
        for row in rows[22:26]:
            row["beforeSupport"]["grounded"] = row["afterSupport"]["grounded"] = False
        report = result(rows)
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["failures"], {})
        for row in rows[26:52]:
            row["beforeSupport"]["grounded"] = row["afterSupport"]["grounded"] = False
        self.assertIn("sustained loss of ground", result(rows)["failures"])

    def test_terminal_marker_must_have_a_matching_start_for_an_arrival(self):
        trace = "t 1 Raid traversal end unit=-100 frame=14 result=no-placement"
        self.assertEqual(traversal_window(trace, 1, 0, 20), (-100, 14, 14, "no-placement"))
        with self.assertRaises(ValueError):
            traversal_window(trace.replace("no-placement", "arrived"), 1, 0, 20)
        with self.assertRaises(ValueError):
            traversal_window("t 1 Raid traversal start unit=-101 frame=12\n" + trace, 1, 0, 20)


if __name__ == "__main__":
    unittest.main()

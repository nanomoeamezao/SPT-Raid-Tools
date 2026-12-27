import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ShotVerificationTests(unittest.TestCase):
    def setUp(self):
        from verify_shots import verify

        self.verify = verify

    def aim(self):
        def firing(shot, shooter, path, scale, owner):
            combat = owner == "registered"
            end, real, offset = [scale if combat else 0, 0, 10], [0, 0, 10], [1, 0, 0]
            identity = dict(shooter=shooter, target=2, recalc=shot)
            return [
                dict(kind="recalc", path=path, original=True, delegated=0, legacy=0, end=end, real=real,
                     offset=offset, scale=scale, beforeScale=scale, **identity),
                *([dict(kind="steer", steer=shot, write=0, point=end, end=end, real=real, **identity)] if combat else []),
                dict(kind="fire", shot=shot, owner=owner, combat=combat, aiming=True, direction=[0, 0, 1],
                     steer=shot if combat else 0, write=0, end=end, real=real, scale=scale * 0.5, **identity),
            ]

        return [
            *firing(1, 1, "RecalcTarget", 1, "registered"),
            {"kind": "aim_state", "shooter": 1, "target": 2, "aiming": False},
            {"kind": "aim_state", "shooter": 1, "target": 2, "aiming": True},
            *firing(2, 1, "CheckDistAndRecalc", 0.5, "registered"),
            *firing(3, 3, "RecalcTarget", 0.5, "excluded"),
        ]

    def impact(self, shot, shooter, owner, part, allowed, hp):
        return [
            {"kind": "fire", "shot": shot, "shooter": shooter, "owner": owner},
            {"kind": "decision", "shot": shot, "impact": shot, "shooter": shooter, "owner": owner,
             "target": 9, "part": part, "allowed": allowed, "original": True,
             "damage": 50, "controller": "miss"},
            {"kind": "impact", "shot": shot, "impact": shot, "shooter": shooter, "owner": owner,
             "target": 9, "part": part, "before": 100, "after": hp, "damageable": True, "local": True},
        ]

    def damage(self):
        return [
            *self.impact(1, 1, "registered", "Head", True, 50),
            *self.impact(2, 1, "registered", "Chest", True, 50),
            *self.impact(3, 2, "excluded", "Head", False, 100),
            *self.impact(4, 2, "excluded", "Chest", True, 50),
        ]

    def trace(self, events, mode=None):
        frame = 0
        rows = []
        for event in events:
            if event["kind"] not in {"impact", "recalc", "steer", "aim_write"}:
                frame += 1
            rows.append({"world": 1, "frame": frame, **event})
        ready = {"kind": "ready", "schema": 1, "world": 0, "frame": 0}
        if mode:
            ready.update(schema=2, aim=mode)
        return [
            ready,
            *rows,
            {"kind": "end", "world": 1, "frame": frame + 1},
        ]

    def test_both_firing_paths_and_same_target_reacquisition_pass(self):
        self.assertEqual(self.verify(self.trace(self.aim(), "recalc"), "aim")[0], "pass")

    def test_double_offset_passed_to_steering_and_firing_fails(self):
        events = self.aim()
        for event in events[:3]:
            event["end"] = [2, 0, 10]
        events[1]["point"] = [2, 0, 10]
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "fail")

    def test_excluded_shooter_cannot_reuse_a_superseded_recalculation(self):
        events = self.aim()
        events.insert(-1, events[-2] | dict(recalc=4, original=False))
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")
        events[-1]["recalc"] = 4
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "fail")

    def test_unrelated_reacquisition_is_inconclusive(self):
        events = self.aim()
        events[4]["target"] = 4
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_recalculation_with_unrelated_steering_is_inconclusive(self):
        events = self.aim()
        events[1]["point"] = [3, 0, 10]
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_stale_recalculation_is_inconclusive(self):
        events = self.aim()
        events[1:1] = [{"kind": "other"}] * 2
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_firing_after_an_unobserved_endpoint_change_is_inconclusive(self):
        events = self.aim()
        events[2]["end"] = [4, 0, 10]
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_final_steering_uses_raw_inputs_even_if_eft_added_first_shot_error(self):
        events = self.aim()
        events[0]["end"] = [2, 0, 11]
        events[1]["offset"] = [1, 0, 0]
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "pass")
        events[1]["offset"] = [4, 0, 0]
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_reacquisition_cannot_reuse_pre_loss_recalculation(self):
        events = self.aim()
        events.insert(3, events.pop(5))
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_old_firing_inputs_cannot_establish_aim_outcome(self):
        self.assertEqual(self.verify(self.trace(self.aim()), "aim")[0], "inconclusive")

    def test_managed_prepared_opening_uses_its_own_offset(self):
        events = self.aim()
        for start in (5, 0):
            route, steer, fire = events[start:start + 3]
            end = [route["scale"] * 0.1, 0, 10]
            steer.update(point=end, end=end, write=route["recalc"])
            fire.update(end=end, write=route["recalc"])
            events.insert(start + 1, route | dict(kind="aim_write", source="SetEndPoint", end=end,
                                                  owner="registered", combat=True, prepared=True, write=route["recalc"]))
        self.assertEqual(self.verify(self.trace(events, "SetEndPoint"), "aim")[0], "pass")
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_nested_recalculation_records_both_paths(self):
        events = self.aim()
        events.insert(6, events[5] | dict(recalc=4, path="RecalcTarget"))
        events[5], events[6] = events[6], events[5]
        events[6]["delegated"] = 4
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "pass")
        events[5]["target"] = 8
        self.assertEqual(self.verify(self.trace(events, "recalc"), "aim")[0], "inconclusive")

    def test_allowed_and_denied_hits_with_matched_health_evidence_pass(self):
        self.assertEqual(self.verify(self.trace(self.damage()), "damage")[0], "pass")

    def test_damage_refusal_for_registered_owner_fails(self):
        events = self.damage()
        events[1]["allowed"] = False
        events[2]["after"] = 100
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "fail")

    def test_decision_for_wrong_impact_is_inconclusive(self):
        events = self.damage()
        events[1]["impact"] = 8
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "inconclusive")

    def test_targets_without_health_enabled_are_inconclusive(self):
        events = self.damage()
        events[2]["damageable"] = False
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "inconclusive")

    def test_only_the_controlled_scav_after_placement_supplies_damage_evidence(self):
        from verify_shots import damage_window

        trace = """t 1 Raid test-pmc damageable
t 1 Raid damage coefficient=0.1
t 1 Raid encounter spawn-verified slot=1 role=assault side=Savage
t 1 Raid damage ready full-health
t 1 Raid damage start shooter=-23 frame=50
t 1 Raid damage end frame=70
t 1 Raid encounter cleanup-verified slot=1
t 2 Done complete"""
        actor = dict(kind="fire", world=1, unit=-23, role="assault", frame=60)
        shots = [actor, actor | dict(unit=42), actor | dict(frame=40), actor | dict(frame=80)]
        self.assertEqual(damage_window(shots, trace, [1]), [actor])
        with self.assertRaises(ValueError):
            damage_window(shots, trace.replace("cleanup-verified", "cleanup-timeout"), [1])
        for invalid in (trace.replace("coefficient=0.1", "coefficient=0"), trace.replace("full-health", "wounded")):
            with self.assertRaises(ValueError):
                damage_window(shots, invalid, [1])
        lethal = trace.replace("encounter cleanup-verified slot=1",
                               "damage player-killed\nt 1 Results disposed\nt 1 Results damage verified-killed\nt 1 Results results-main-menu")
        self.assertEqual(damage_window(shots, lethal, [1]), [actor])
        self.assertEqual(damage_window(shots, lethal.replace("results-main-menu", "results-exit-next"), [1]), [actor])
        for invalid in (lethal.replace("disposed", "timeout"), lethal.replace("verified-killed", "unknown"),
                        lethal.replace("results-main-menu", "unexpected-exit")):
            with self.assertRaises(ValueError):
                damage_window(shots, invalid, [1])

    def test_decision_time_registration_controls_damage(self):
        events = self.damage()
        events[0]["owner"] = "unknown"
        events[2]["owner"] = "excluded"
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "pass")

    def test_stale_registration_does_not_authorize_an_override(self):
        events = self.damage()
        events[1]["owner"] = "unknown"
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "inconclusive")
        events[1]["original"] = False
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "fail")

    def test_bot_health_does_not_establish_player_damage(self):
        events = self.damage()
        events[2]["local"] = False
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "inconclusive")

    def test_excluded_shooter_skipping_original_controller_fails(self):
        events = self.damage()
        events[7]["original"] = False
        self.assertEqual(self.verify(self.trace(events), "damage")[0], "fail")

    def test_truncated_capture_is_inconclusive(self):
        self.assertEqual(self.verify(self.trace(self.damage())[:-1], "damage")[0], "inconclusive")


class ControlledVerificationTests(unittest.TestCase):
    def capture(self, ranges=(5, 10, 25, 50), repeats=2, stamp="trial"):
        records = [{"kind": "ready", "schema": 2, "world": 0, "frame": 0}]
        trace = []
        for world, owner in enumerate(("registered", "excluded"), 1):
            unit = -world
            start = world * 200
            end = start + 100
            trace.extend(f"{stamp} {world} Raid {event}" for event in (
                "test-pmc damageable",
                "damage coefficient=0.1",
                "encounter spawn-verified slot=1 role=assault side=Savage",
                "damage ready full-health",
                f"damage start shooter={unit} frame={start}",
                f"damage end frame={end}",
                "encounter cleanup-verified slot=1",
            ))
            cases = [(distance, part) for distance in ranges for part in ("Head", "Chest") for _ in range(repeats)]
            for attempt, (distance, part) in enumerate(cases, 1):
                frame = start + attempt * 5
                actor = dict(shooter=world, target=3, owner=owner, unit=unit, role="assault")
                impact = dict(shot=attempt, impact=attempt, shooter=world, target=3, part=part)
                allowed = owner == "registered" or part == "Chest"
                records.extend(dict(world=world, **row) for row in (
                    dict(kind="command", command=attempt, frame=frame, range=distance, part=part,
                         distance=distance, full=True, clear=True, hostile=True, acquired=True, ready=True, **actor),
                    dict(kind="fire", command=attempt, shot=attempt, fireIndex=attempt - 1, frame=frame + 1,
                         distance=distance + 0.1, **actor),
                    dict(kind="release", command=attempt, frame=frame + 1, accepted=True, stable=True, count=1),
                    dict(kind="decision", frame=frame + 2, controller="miss", owner=owner, combat=False,
                         allowed=allowed, original=True, initial=allowed, armor=False, damage=60,
                         type="Bullet", fireIndex=attempt - 1, **impact),
                    dict(kind="impact", frame=frame + 2, local=True, damageable=True, coefficient=0.1,
                         before=100, after=95 if allowed else 100, armor=False, **impact),
                ))
            records.append(dict(kind="end", world=world, frame=end + 1))
        trace.append(f"{stamp} 2 Done complete")
        return records, "\n".join(trace)

    def verify(self, *captures):
        from verify_shots import verify_controlled

        status, details = verify_controlled(captures)
        return status, "\n".join(details)

    def test_controlled_cli_requires_clean_paired_sain_lifecycle(self):
        from test_verify import mixed_capture

        log, sain = mixed_capture()
        records, trace = self.capture()
        lifecycle = list(map(json.loads, log))
        ends = {row["world"]: row["frame"] for row in records if row["kind"] == "end"}
        for frame, row in enumerate(lifecycle):
            world, kind = row["world"], row["kind"]
            row["frame"] = 200 * world + frame
            if world and kind in ("world_end", "menu"):
                row["frame"] = ends[world] + (kind == "menu")
        for row in sain:
            row["frame"] = ends[row["world"]]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "raid.jsonl"
            path.write_text("\n".join(map(json.dumps, lifecycle)))
            path.with_suffix(".shots").write_text("\n".join(map(json.dumps, records)))
            path.with_suffix(".driver").write_text(trace)
            probe = path.with_suffix(".sain")
            probe.write_text("\n".join(map(json.dumps, sain)))
            command = [sys.executable, "-B", str(Path(__file__).with_name("verify_shots.py")), "--controlled", str(path)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            sain[1]["activeSet"] = 1
            probe.write_text("\n".join(map(json.dumps, sain)))
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("teardown incomplete", result.stdout)

    def test_complete_repeated_matrix_passes(self):
        status, details = self.verify(self.capture())
        self.assertEqual(status, "pass")
        self.assertIn("registered 50 m Chest: commands=2, actual projectiles=2, measured range=50.10-50.10 m", details)
        self.assertIn("miss: allowed=0, denied=2, original skipped=0, confirmed refusals=0", details)
        self.assertIn("legacy: allowed=0, denied=0", details)

    def test_commanded_shots_cannot_supply_natural_aim_or_damage_trials(self):
        from verify_shots import verify

        records, trace = self.capture()
        for mode in ("aim", "damage"):
            self.assertEqual(verify(records, mode, trace)[0], "inconclusive")

    def test_distinct_captures_pool_but_repeated_capture_cannot_fill_matrix(self):
        first = self.capture(repeats=1)
        second = self.capture(repeats=1, stamp="other trial")
        self.assertEqual(self.verify(first, second)[0], "pass")
        status, details = self.verify(first, first)
        self.assertEqual(status, "inconclusive")
        self.assertIn("duplicate controlled capture", details)
        self.assertIn("valid hits=1/2", details)

    def test_registered_refusal_requires_matched_unarmored_unchanged_health(self):
        records, trace = self.capture()
        decision, impact = records[4:6]
        decision.update(allowed=False, initial=False)
        status, details = self.verify((records, trace))
        self.assertEqual(status, "inconclusive")
        self.assertIn("health changed despite a denial", details)
        impact.update(after=100, armor=True)
        status, details = self.verify((records, trace))
        self.assertEqual(status, "inconclusive")
        self.assertIn("armor evidence", details)
        impact.update(armor=False)
        status, details = self.verify((records, trace))
        self.assertEqual(status, "fail")
        self.assertIn("miss refused damage for the registered shooter with unchanged health", details)

    def test_legacy_and_miss_are_reported_separately(self):
        records, trace = self.capture()
        records.insert(5, records[4] | dict(controller="legacy", allowed=False))
        records[6]["after"] = 100
        status, details = self.verify((records, trace))
        self.assertEqual(status, "fail")
        self.assertIn("legacy refused damage for the registered shooter", details)
        self.assertIn("legacy: allowed=0, denied=1, original skipped=0, confirmed refusals=1", details)
        self.assertIn("miss: allowed=2, denied=0, original skipped=0, confirmed refusals=0", details)

    def test_decision_must_run_original(self):
        for owner in ("registered", "excluded", "unknown"):
            with self.subTest(owner=owner):
                records, trace = self.capture()
                decision = next(row for row in records if row["world"] == (1 if owner == "registered" else 2)
                                and row["kind"] == "decision")
                decision.update(owner=owner, original=False)
                status, details = self.verify((records, trace))
                self.assertEqual(status, "fail")
                self.assertIn(f"miss skipped the original decision for {owner}", details)

    def test_missing_original_result_or_mismatched_bullet_cannot_supply_a_hit(self):
        for field in ("initial", "fireIndex", "type"):
            records, trace = self.capture()
            del records[4][field]
            self.assertEqual(self.verify((records, trace))[0], "inconclusive")
        for change in (dict(fireIndex=1), dict(type="Melee")):
            records, trace = self.capture()
            records[4].update(change)
            self.assertEqual(self.verify((records, trace))[0], "inconclusive")

    def test_only_registered_head_hit_can_change_from_denied_to_allowed(self):
        records, trace = self.capture()
        records[4].update(initial=False)
        self.assertEqual(self.verify((records, trace))[0], "pass")
        for owner, part in (("excluded", "Head"), ("registered", "Chest"), ("unknown", "Head")):
            records, trace = self.capture()
            row = next(r for r in records if r["kind"] == "decision" and r["part"] == part
                       and r["owner"] == ("registered" if owner == "unknown" else owner))
            row.update(initial=False, allowed=True, owner=owner)
            self.assertEqual(self.verify((records, trace))[0], "fail")

    def test_missing_impact_is_a_miss_and_cannot_supply_a_hit(self):
        records, trace = self.capture()
        del records[4:6]
        status, details = self.verify((records, trace))
        self.assertEqual(status, "inconclusive")
        self.assertIn("misses=1, valid hits=1/2", details)

    def test_decision_without_an_impact_is_neither_a_miss_nor_a_refusal(self):
        records, trace = self.capture()
        records[4].update(allowed=False, initial=False, impact=0, shot=0)
        del records[5]
        status, details = self.verify((records, trace))
        self.assertEqual(status, "inconclusive")
        self.assertIn("misses=0, valid hits=1/2", details)
        self.assertIn("decision without a matched impact", details)

    def test_cleared_goal_needs_same_frame_exact_aim_and_confirmed_impact(self):
        records, trace = self.capture()
        command, fire = records[1:3]
        command["point"] = [5.0, 1.5, 0.1]
        fire.update(frame=command["frame"], target=0, end=command["point"])
        self.assertEqual(self.verify((records, trace))[0], "pass")
        for change in (dict(frame=command["frame"] + 1), dict(target=6), dict(end=[5.0, 1.3, 0.1])):
            records[2] = fire | change
            self.assertEqual(self.verify((records, trace))[0], "inconclusive")
        records[2] = fire
        records[5]["target"] = 6
        self.assertEqual(self.verify((records, trace))[0], "inconclusive")

    def test_out_of_range_wrong_part_and_ambient_impact_are_incomplete(self):
        for reason in ("projectile does not match command", "wrong body part", "other projectile hit the local PMC"):
            with self.subTest(reason=reason):
                records, trace = self.capture()
                if reason.startswith("projectile"):
                    records[2]["distance"] = 4.5
                elif reason.startswith("wrong"):
                    records[4]["part"] = records[5]["part"] = "Stomach"
                else:
                    records.insert(6, records[5] | dict(impact=99, shot=99, shooter=99))
                status, details = self.verify((records, trace))
                self.assertEqual(status, "inconclusive")
                self.assertIn(reason, details)

    def test_wrong_fire_order_duplicate_decisions_and_expired_window_are_incomplete(self):
        for reason in ("projectile does not match command", "ambiguous controller decision", "no local impact"):
            with self.subTest(reason=reason):
                records, trace = self.capture()
                if reason.startswith("projectile"):
                    records[2], records[3] = records[3], records[2]
                elif reason.startswith("ambiguous"):
                    records.insert(5, records[4].copy())
                else:
                    trace = trace.replace("damage end frame=300", "damage end frame=206")
                status, details = self.verify((records, trace))
                self.assertEqual(status, "inconclusive")
                self.assertIn(reason, details)

    def test_same_projectile_can_penetrate_without_adding_a_second_trial_hit(self):
        records, trace = self.capture()
        records.insert(6, records[5] | dict(impact=99, part="LeftArm"))
        records.insert(7, records[5] | dict(impact=100, local=False, target=99))
        status, details = self.verify((records, trace))
        self.assertEqual(status, "pass")
        self.assertIn("Local impacts: Head=2, LeftArm=1", details)

    def test_unlinked_decision_makes_the_intended_hit_inconclusive(self):
        records, trace = self.capture()
        records.insert(5, records[4] | dict(impact=0, shot=0))
        status, details = self.verify((records, trace))
        self.assertEqual(status, "inconclusive")
        self.assertIn("unlinked controller decision", details)

    def test_only_same_shot_zero_damage_followups_after_impact_are_separate(self):
        records, trace = self.capture()
        records[2]["fireIndex"] = records[4]["fireIndex"] = 7
        extra = records[4] | dict(impact=0, shot=0, damage=0, fireIndex=7, type="Bullet")
        records.insert(6, extra)
        self.assertEqual(self.verify((records, trace))[0], "pass")
        for change in (dict(fireIndex=8), dict(damage=10), dict(owner="unknown"), dict(original=False)):
            records[6] = extra | change
            self.assertEqual(self.verify((records, trace))[0], "inconclusive")

    def test_verified_lethal_exit_cannot_establish_refusal(self):
        records, trace = self.capture()
        records[4].update(allowed=False, initial=False)
        records[5].update(after=100)
        trace = trace.replace("trial 1 Raid encounter cleanup-verified slot=1",
                              "trial 1 Raid damage player-killed\ntrial 1 Results disposed\n"
                              "trial 1 Results damage verified-killed\ntrial 1 Results results-main-menu")
        status, details = self.verify((records, trace))
        self.assertEqual(status, "inconclusive")
        self.assertIn("lethal raid cannot establish refusal", details)

    def test_missing_cleanup_discards_capture(self):
        records, trace = self.capture()
        records[4].update(allowed=False, initial=False)
        records[5].update(after=100)
        status, details = self.verify((records, trace.replace("cleanup-verified", "cleanup-timeout")))
        self.assertEqual(status, "inconclusive")
        self.assertIn("missing controlled damage trial or cleanup", details)


if __name__ == "__main__":
    unittest.main()

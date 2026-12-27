import unittest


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


if __name__ == "__main__":
    unittest.main()

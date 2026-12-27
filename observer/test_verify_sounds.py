import unittest

from verify_sounds import analyze


def cues():
    rows = []
    for frame, cue in ((20, "GearSound"), (40, "FootStep"), (60, "Door")):
        data = dict(cue=cue, range=30, position=[1, 2, 3], volume=1)
        rows.extend([
            dict(frame=frame, time=frame / 10, data=dict(data, kind="played")),
            dict(frame=frame, time=frame / 10, data=dict(data, kind="sent")),
            dict(frame=frame + 2, time=frame / 10 + 0.2,
                 data=dict(data, kind="heard", listener=2, created=frame / 10)),
        ])
    return rows


class SoundTests(unittest.TestCase):
    def analyze(self, rows):
        marks = dict(silence=10, aim=20, lower=30, walk=40, settle=50, place=55, breach=60, end=80)
        return analyze(rows, marks)

    def test_isolated_cues(self):
        self.assertEqual(self.analyze(cues()), ([], []))

    def test_unavailable_breach_preserves_independent_cues(self):
        marks = dict(silence=10, aim=20, lower=30, walk=40, settle=50)
        rows = cues()[:6]
        self.assertEqual(analyze(rows, dict(marks, unavailable=55)), ([], ["Breach unavailable"]))
        rows[1]["data"]["range"] = 0
        failures, missing = analyze(rows, dict(marks, place=54, unavailable=55))
        self.assertIn("GearSound wrong position, range or volume at frame 20", failures)
        self.assertEqual(missing, ["GearSound listener reaction at frame 20", "Breach unavailable"])
        with self.assertRaises(ValueError):
            analyze(rows, marks)

    def test_no_playback_or_response_is_inconclusive(self):
        for index in (0, 2):
            rows = cues()
            del rows[index]
            failure, missing = self.analyze(rows)
            self.assertFalse(failure)
            self.assertTrue(missing)

    def test_delivery_control_is_outside_the_measured_windows(self):
        rows = [r for r in cues() if r["data"]["kind"] != "sent"]
        self.assertFalse(self.analyze(rows)[0])
        control = dict(frame=6, time=0.6, data=dict(kind="sent", cue="GearSound", range=1.125))
        failures, missing = self.analyze([control] + rows)
        self.assertEqual(len(failures), 3)
        self.assertFalse(missing)
        control["frame"] = 81
        self.assertFalse(self.analyze([control] + rows)[0])

    def test_repeated_delivery_wrong_range_or_silent_control(self):
        for change in (dict(range=10), dict(position=[1, 0, 0]), dict(volume=2)):
            rows = cues()
            rows[1]["data"].update(change)
            self.assertTrue(self.analyze(rows)[0])
        rows = cues()
        self.assertTrue(self.analyze(rows[:2] + rows[1:])[0])
        self.assertTrue(self.analyze([rows[1] | dict(frame=11)] + rows)[0])

    def test_delayed_response_belongs_to_the_original_cue(self):
        rows = cues()
        rows[5].update(frame=52, time=5.2)
        self.assertEqual(self.analyze(rows), ([], []))
        rows[5].update(frame=39, time=3.9)
        self.assertTrue(self.analyze(rows)[1])
        rows = cues()
        rows[2]["data"]["created"] = 0.25
        self.assertTrue(self.analyze(rows)[1])

    def test_each_step_requires_a_listener_and_actual_cache_entry(self):
        rows = cues()
        second = [r | dict(frame=r["frame"] + 4, time=r["time"] + 0.4) for r in rows[3:5]]
        self.assertTrue(self.analyze(rows[:6] + second + rows[6:])[1])
        rows[4]["data"]["kind"] = "dropped"
        self.assertTrue(self.analyze(rows)[1])

    def test_grenade_timer_needs_a_release_and_a_live_notification(self):
        from verify_sounds import grenades

        trial = [
            dict(frame=1, time=1, data=dict(kind="throw", id=2, enabled=True, accepted=True, ran=True)),
            dict(frame=2, time=2, data=dict(kind="release", id=2, enabled=True, grenade=3)),
            dict(frame=3, time=3, data=dict(kind="collision", grenade=3, range=35)),
            dict(frame=3, time=3, data=dict(kind="bounce", grenade=3, until=3.35)),
        ]
        denied = dict(frame=4, time=4, data=dict(kind="throw", id=2, enabled=False, accepted=False, ran=False))
        self.assertEqual(grenades(trial + [denied]), ([], []))
        self.assertTrue(grenades(trial)[1])
        self.assertTrue(grenades(trial + [denied, trial[0]])[1])
        self.assertTrue(grenades(trial + [denied, trial[1]])[1])
        self.assertTrue(grenades(trial[:2] + trial[3:])[1])
        self.assertTrue(grenades(trial[:1] + trial[2:])[1])
        self.assertTrue(grenades(trial[:2] + trial[2:3] + trial[2:])[0])
        trial[-1]["data"]["until"] = 3.5
        self.assertTrue(grenades(trial)[0])

    def test_disabled_throw_cannot_produce_a_release(self):
        from verify_sounds import grenades

        trial = [dict(frame=1, time=1, data=dict(kind="throw", id=2, enabled=False, accepted=False, ran=False))]
        self.assertTrue(grenades(trial)[1])
        trial.append(dict(frame=2, time=2, data=dict(kind="release", id=2, enabled=False, grenade=3)))
        self.assertTrue(grenades(trial)[0])

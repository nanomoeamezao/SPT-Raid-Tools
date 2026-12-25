import json
import unittest

from test_verify import mixed_capture
from verify_vision import check


def observations(bot):
    vanilla = bot["Excluded"]
    one = dict(Min=1, Max=1, One=3, Zero=0, Invalid=0)
    return dict(RegistrationSamples=bot["Samples"], Registered=bot["Samples"] if vanilla else 0,
                VanillaLooks=5 if vanilla else 0, WeatherCalls=3, OriginalWeather=3 if vanilla else 0,
                Weather=one.copy(), Rain=one.copy(), Fog=one.copy(),
                Lines=7, SkippedLines=0 if vanilla else 3, ClearLines=2, SkippedClear=0,
                SpeedChanges=1, SkippedChanges=0, InvalidSpeeds=0, SightGains=1, SightLosses=0,
                GoalSamples=2, VisibleGoalSamples=1, GoalStarts=1)


class VisionTests(unittest.TestCase):
    def setUp(self):
        self.capture, self.probe = mixed_capture()
        for result in self.probe:
            for bot in result["bots"]:
                bot["Vision"] = observations(bot)
        self.pmcs = [b["Vision"] for b in self.probe[1]["bots"] if b["Role"].startswith("pmc")]

    def reports(self):
        return check(self.capture, map(json.dumps, self.probe))

    def test_mixed_reports_require_neutral_sain_weather_outputs(self):
        reports = self.reports()
        self.assertEqual(len(reports), 4)
        self.assertIn("Rain=1..1", reports[0])
        self.assertIn("Rain=1..1", reports[-1])
        self.assertIn("visible goal samples=", reports[-1])
        for key in ("Rain", "Fog"):
            before = self.pmcs[0][key]
            self.pmcs[0][key] = dict(Min=0, Max=0, One=0, Zero=3, Invalid=0)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "neutral"):
                self.reports()
            self.pmcs[0][key] = before

    def test_missing_skipped_branch_is_incomplete(self):
        for v in self.pmcs:
            v["SkippedLines"] = 0
        with self.assertRaisesRegex(ValueError, "No coverage of SkippedLines"):
            self.reports()

    def test_idle_bots_can_lack_weather_but_a_whole_group_cannot(self):
        for index, v in enumerate(self.pmcs):
            v["WeatherCalls"] = 0
            for key in ("Weather", "Fog", "Rain"):
                v[key] = dict(Min=None, Max=None, Zero=0, One=0, Invalid=0)
            if not index:
                self.assertEqual(len(self.reports()), 4)
        with self.assertRaisesRegex(ValueError, "No coverage of WeatherCalls"):
            self.reports()

    def test_unmeasured_capture_is_incomplete(self):
        del self.probe[0]["bots"][0]["Vision"]
        with self.assertRaisesRegex(ValueError, "lacks vision measurements"):
            self.reports()

    def test_one_missing_bot_measurement_does_not_pass_on_group_totals(self):
        for key in ("Registered", "VanillaLooks", "OriginalWeather", "SkippedClear", "InvalidSpeeds",
                    "VisibleGoalSamples", "RegistrationSamples"):
            before = self.pmcs[0][key]
            self.pmcs[0][key] = 3 if key == "VisibleGoalSamples" else 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.reports()
            self.pmcs[0][key] = before

    def test_nonfinite_or_inconsistent_coefficients_fail(self):
        for key, value in (("Invalid", 1), ("Min", float("nan")), ("Max", None), ("One", 0), ("Zero", -1)):
            before = self.pmcs[0]["Rain"][key]
            self.pmcs[0]["Rain"][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "invalid Rain"):
                self.reports()
            self.pmcs[0]["Rain"][key] = before

    def test_wrong_raid_rejected(self):
        self.probe[1]["frame"] += 1
        with self.assertRaisesRegex(ValueError, "roster"):
            self.reports()


if __name__ == "__main__":
    unittest.main()

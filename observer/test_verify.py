import json
import unittest

from verify import verify
from performance import report
from verify_encounters import verify_encounters
from verify_sain import check, check_hearing, check_magazine


def capture(mixed=False):
    events = []

    def emit(world, kind, **data):
        events.append(dict(frame=len(events) * 60, world=world, kind=kind, data=data or None))

    emit(0, "loaded")
    emit(0, "menu")
    for world in (1, 2):
        emit(world, "world", instance=-100 * world)
        emit(world, "map", map="factory4_day")
        emit(world, "bot", id=1, role="assault", state="PreActive")
        emit(world, "bot", id=1, role="assault", state="Active")
        if mixed:
            emit(world, "bot", id=2, role="pmcUSEC", state="Active")
            emit(world, "bot", id=3, role="pmcBEAR", state="Active")
        for _ in range(2):
            emit(world, "ticks", active=3 if mixed else 1, updates=60, worldTicks=60, hookTicks=60,
                 controllerTicks=30, player=True, status="Started")
        emit(world, "left", id=1)
        emit(world, "world_end", disposed=True, tracked=2 if mixed else 0)
        emit(world, "menu")
    return events


def mixed_capture():
    def bot(alias, role):
        vanilla = role == "assault"
        enabled = int(not vanilla)
        return dict(Id=alias, Role=role, Excluded=vanilla, Samples=4, Mismatches=0,
                    Adds=enabled, Disposals=enabled, Updates=10 * enabled, SoundCallbacks=2,
                    VanillaSounds=2 * int(vanilla), BeforeActivation=0, AfterRemoval=0, SainSounds=enabled,
                    LiveMuzzles=2 * enabled, ManagedFirearms=3, NativeFirearms=3, RootFallbacks=0,
                    TransformMuzzles=10 * enabled, TransformFallbacks=0, UtilityErrors=[],
                    Weak=dict(Received=1, Vanilla=int(vanilla), Heard=0, Sain=0),
                    Loud=dict(Received=1, Vanilla=int(vanilla), Heard=int(vanilla), Sain=enabled))

    events = capture(mixed=True)
    probe = [dict(world=e["world"], frame=e["frame"], defaults=6, preset="Default", socket=True,
                  worldReleased=True, dictionary=0, activeSet=0, groups=0, vanillaScavs=True,
                  unassignedErrors=0, bots=[bot(1, "assault"), bot(2, "pmcUSEC"), bot(3, "pmcBEAR")])
             for e in events if e["kind"] == "world_end"]
    return list(map(json.dumps, events)), probe


class RaidTests(unittest.TestCase):
    def test_isolated_scan_requires_correct_map_no_bots_and_world_progress(self):
        events = [e for e in capture() if e["world"] <= 1 and e["kind"] not in ("bot", "left")]
        for event in events:
            if event["kind"] == "map":
                event["data"]["map"] = "Woods"
            if event["kind"] == "ticks":
                event["data"].update(active=0, controllerTicks=0)
        options = dict(raids=1, map_id="woods", empty=True)
        self.assertEqual(len(verify(map(json.dumps, events), **options)), 1)
        for changes in (dict(raids=2), dict(map_id="Shoreline"), dict(empty=False)):
            with self.assertRaises(ValueError):
                verify(map(json.dumps, events), **(options | changes))
        with self.assertRaises(ValueError):
            verify(map(json.dumps, events[:-1]), **options)
        with self.assertRaisesRegex(ValueError, "unexpected bot"):
            verify(map(json.dumps, capture()), raids=2, empty=True)
        tick = next(e for e in events if e["kind"] == "ticks")
        for invalid in (False, 0.0, -1, 1):
            tick["data"]["active"] = invalid
            with self.assertRaises(ValueError):
                verify(map(json.dumps, events), **options)
        tick["data"]["active"] = 0
        tick["data"]["worldTicks"] = 0
        with self.assertRaises(ValueError):
            verify(map(json.dumps, events), **options)

    def test_personality_check_requires_stable_bots_and_current_settings(self):
        events, records = mixed_capture()
        check(events, map(json.dumps, records))
        with self.assertRaisesRegex(ValueError, "personality"):
            check(events, map(json.dumps, records), personalities=True)
        for record in records:
            for bot in record["bots"]:
                bot.update(Personality=None if bot["Excluded"] else "Rat",
                           PersonalitySamples=0 if bot["Excluded"] else 4,
                           PersonalityChanges=0, PersonalityMismatches=0)
        check(events, map(json.dumps, records), personalities=True)
        with self.assertRaisesRegex(ValueError, "ORBIT"):
            check(events, map(json.dumps, records), orbit=True)
        for record in records:
            for bot in record["bots"]:
                if bot["Role"] in ("pmcUSEC", "pmcBEAR"):
                    bot["OrbitChoices"] = ["Rat"]
        check(events, map(json.dumps, records), orbit=True)
        pmc = next(b for b in records[1]["bots"] if b.get("OrbitChoices"))
        for choices in ([], ["Chad"], ["Rat", "Chad"]):
            pmc["OrbitChoices"] = choices
            reason = "ORBIT mismatch" if choices else "ORBIT coverage"
            with self.assertRaisesRegex(ValueError, reason):
                check(events, map(json.dumps, records), orbit=True)
        single = [line for line in events if json.loads(line)["world"] <= 1]
        check(single, [json.dumps(records[0])], personalities=True, raids=1, map_id="factory4_day")
        for options in ({}, {"raids": 1, "map_id": "Woods"}):
            with self.assertRaises(ValueError):
                check(single, [json.dumps(records[0])], personalities=True, **options)
        with self.assertRaises(ValueError):
            check(single, map(json.dumps, records), personalities=True, raids=1)
        for index, key, value in ((1, "Personality", None), (1, "PersonalitySamples", 3),
                                  (1, "PersonalityChanges", 1), (2, "PersonalityMismatches", 1),
                                  (0, "Personality", "Chad"), (0, "PersonalitySamples", 1)):
            bot = records[1]["bots"][index]
            old = bot[key]
            bot[key] = value
            with self.subTest(field=key), self.assertRaisesRegex(ValueError, "personality"):
                check(events, map(json.dumps, records), personalities=True)
            bot[key] = old

    def test_removed_bot_callbacks_still_fail_isolation(self):
        lines, probe = mixed_capture()
        bot = probe[0]["bots"][1]
        bot.update(VanillaSounds=5, AfterRemoval=5)
        with self.assertRaisesRegex(ValueError, "0 during, 5 after removal"):
            check(lines, map(json.dumps, probe))
        bot["AfterRemoval"] += 1
        with self.assertRaisesRegex(ValueError, "impossible hearing"):
            check(lines, map(json.dumps, probe))

    def test_combat_requires_both_cleanups_and_an_attributed_hit_each_raid(self):
        steps = ["spawn-request slot=1 role=pmcBEAR", "spawn-verified slot=1 role=pmcBEAR side=Bear",
                 "spawn-request slot=2 role=pmcUSEC", "spawn-verified slot=2 role=pmcUSEC side=Usec",
                 "placement-verified slot1=(0,0,0) slot2=(8,0,0)", "acquired slot=1",
                 "observed pass paired-acquisition-and-bullet-hit acquisition=True paired-hit=True",
                 "cleanup-verified slot=2", "cleanup-verified slot=1", "outcome pass paired-acquisition-and-bullet-hit"]
        log = "".join(f"2000-01-01T00:00:{i:02}Z {raid} Raid encounter {step}\n"
                      for raid in (1, 2) for i, step in enumerate(steps))
        log += "2000-01-01T00:00:11Z 2 Done complete"
        self.assertEqual(len(list(verify_encounters(log))), 2)
        raid_one, raid_two = log.split("2000-01-01T00:00:00Z 2 ", 1)
        for field in ("paired-hit=True", "cleanup-verified slot=2", "acquired slot=1", "spawn-verified slot=1", "side=Usec"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                list(verify_encounters(raid_one + "2000-01-01T00:00:00Z 2 " + raid_two.replace(field, "missing")))

    def test_only_complete_active_frame_intervals_count(self):
        events = capture()
        ticks = [e["data"] for e in events if e["kind"] == "ticks"]
        for i, data in enumerate(ticks):
            data.update(privateMiB=100 + i, frameMs=list(range(60, 0, -1)) if i % 2 else [])
        self.assertEqual(list(report(list(map(json.dumps, events)))), [
            (1, 1, 1, 60, 30, 57, 60, 100, 101, 101), (2, 1, 1, 60, 30, 57, 60, 102, 103, 103)])
        ticks[-1]["frameMs"].pop()
        with self.assertRaisesRegex(ValueError, "timing data"):
            list(report(list(map(json.dumps, events))))

    def test_gifter_magazine_check_requires_an_eft_event(self):
        gifter = dict(Role="gifter", Excluded=False, UtilityErrors=["CheckMagazine"], MagazineEvents=[])
        first = dict(world=1, frame=500, unassignedErrors=0, bots=[gifter])
        with self.assertRaisesRegex(ValueError, "utility error"):
            check_magazine(first)
        gifter["UtilityErrors"].clear()
        with self.assertRaisesRegex(ValueError, "needs a SAIN gifter"):
            check_magazine(dict(first, bots=[]))
        gifter["MagazineEvents"] = ["99 sain", "100 controller", "125 event"]
        check_magazine(first)
        for events in ([], ["100 controller", "345 sain"], ["100 event", "123 controller"],
                       ["100 controller", "99 event"], ["100 controller", "123 event", "123 event"]):
            gifter["MagazineEvents"] = events
            with self.subTest(events=events), self.assertRaisesRegex(ValueError, "magazine sequence"):
                check_magazine(first)

    def test_probe_startup_failure_invalidates_the_batch(self):
        events = capture()
        events.insert(1, dict(frame=0, world=0, kind="hook_error", data={"target": "SAIN"}))
        with self.assertRaisesRegex(ValueError, "unexpected hook_error"):
            verify(map(json.dumps, events))

    def test_weapon_tracking_and_utility_errors_are_reported_separately(self):
        lines, probe = mixed_capture()
        probe[0]["bots"][1]["UtilityErrors"].append("CheckMagazine")
        reports = check(lines, map(json.dumps, probe))
        self.assertIn("World 1: muzzle samples=4, utility errors=1", reports)
        self.assertIn("World 2: muzzle samples=4, utility errors=0", reports)
        for field in ("ManagedFirearms", "NativeFirearms", "RootFallbacks", "TransformFallbacks"):
            lines, probe = mixed_capture()
            probe[1]["bots"][1][field] = 1 if field.endswith("Fallbacks") else 0
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "firearm tracking"):
                check(lines, map(json.dumps, probe))

    def test_mixed_hearing_pair(self):
        lines, probe = mixed_capture()
        reports = check(lines, map(json.dumps, probe), hearing=True)
        for world in (1, 2):
            self.assertIn(f"World {world}: 1 vanilla Scav and 2 SAIN PMC reactions to the loud cue", reports)

    def test_matched_cues_require_both_brains_and_a_quiet_control(self):
        _, probe = mixed_capture()
        trial = probe[0]
        trial["bots"].pop()
        self.assertIn("1 vanilla Scav", check_hearing(trial))
        for bot, cue, field, value in (
            (0, "Loud", "Heard", 0), (1, "Loud", "Sain", 0),
            (0, "Weak", "Heard", 1), (1, "Weak", "Sain", 1),
            (0, "Loud", "Sain", 1), (1, "Loud", "Vanilla", 1),
            (1, "Weak", "Received", 0), (0, "Loud", "Received", 2),
        ):
            broken = json.loads(json.dumps(trial))
            broken["bots"][bot][cue][field] = value
            with self.subTest(bot=bot, cue=cue, field=field), self.assertRaises(ValueError):
                check_hearing(broken)

    def test_hearing_isolation(self):
        for field in ("VanillaSounds", "SoundCallbacks"):
            lines, probe = mixed_capture()
            for bot in probe[1]["bots"]:
                bot[field] = 1 if field == "VanillaSounds" else 0
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "hearing isolation failed"):
                check(lines, map(json.dumps, probe))

    def test_detached_sensor_requires_observed_sain_inputs_and_no_vanilla_processing(self):
        events, records = mixed_capture()
        for record in records:
            record["directHearing"] = True
            for bot in record["bots"]:
                bot["SainInputs"] = 0 if bot["Excluded"] else 2
                if not bot["Excluded"]:
                    bot["SoundCallbacks"] = 0
        check(events, map(json.dumps, records), hearing=True)
        records[1]["bots"][1]["VanillaSounds"] = 1
        with self.assertRaisesRegex(ValueError, "hearing isolation"):
            check(events, map(json.dumps, records), hearing=True)
        records[1]["bots"][1]["VanillaSounds"] = 0
        for bot in records[1]["bots"]:
            bot["SainInputs"] = 0
        with self.assertRaisesRegex(ValueError, "hearing isolation"):
            check(events, map(json.dumps, records), hearing=True)

    def test_lifecycle_and_teardown(self):
        for field, value in (("Adds", 0), ("Updates", 0), ("Disposals", 0), ("Disposals", 2),
                             ("Samples", 1), ("Mismatches", 1)):
            lines, probe = mixed_capture()
            probe[1]["bots"][1][field] = value
            with self.subTest(field=field, value=value), self.assertRaisesRegex(ValueError, "bot lifecycle failed"):
                check(lines, map(json.dumps, probe))
        for field in ("dictionary", "activeSet", "groups", "worldReleased"):
            lines, probe = mixed_capture()
            probe[1][field] = False if field == "worldReleased" else 1
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "teardown incomplete"):
                check(lines, map(json.dumps, probe))

    def test_disposal_requires_a_positive_signal_for_each_world(self):
        for event, hook in ((True, True), (True, False), (False, True), (False, False)):
            events = capture()
            events[-2]["data"].update(disposeEvent=event, disposeHook=hook)
            with self.subTest(event=event, hook=hook):
                if event or hook:
                    self.assertEqual(len(verify(map(json.dumps, events))), 2)
                else:
                    with self.assertRaisesRegex(ValueError, "world 2 disappeared"):
                        verify(map(json.dumps, events))

    def test_interchange_pair(self):
        events = capture()
        for event in events:
            if event["kind"] == "map":
                event["data"]["map"] = "Interchange" if event["world"] == 1 else "interchange"
        self.assertEqual(len(verify(map(json.dumps, events))), 2)

    def test_two_raids_with_reused_local_alias(self):
        self.assertEqual(len(verify(map(json.dumps, capture()))), 2)

    def test_bot_already_active_at_first_sample(self):
        events = [e for e in capture() if e["kind"] != "bot" or e["data"]["state"] == "Active"]
        self.assertEqual(len(verify(map(json.dumps, events))), 2)

    def test_incomplete_capture(self):
        events = capture()
        for length in range(len(events)):
            with self.subTest(length=length), self.assertRaises(ValueError):
                verify(map(json.dumps, events[:length]))

    def test_inconsistent_second_raid(self):
        for kind, field, value in [
            ("world", "instance", -100), ("map", "map", "woods"), ("map", "map", "Interchange"),
            ("bot", "state", "ActiveFail"),
            ("ticks", "updates", 0), ("ticks", "worldTicks", 0), ("ticks", "hookTicks", 0),
            ("ticks", "controllerTicks", 0), ("ticks", "player", False), ("ticks", "status", "Starting"),
            ("world_end", "disposed", False), ("world_end", "tracked", 1), ("left", "id", 42),
        ]:
            events = capture()
            last = next(e for e in reversed(events) if e["kind"] == kind)
            last["data"][field] = value
            with self.subTest(kind=kind, field=field), self.assertRaises(ValueError):
                verify(map(json.dumps, events))

    def test_missing_or_stale_events(self):
        events = capture()
        for kind in ("menu", "bot", "ticks", "world_end"):
            index = max(i for i, e in enumerate(events) if e["kind"] == kind and e["world"] == 1)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                verify(map(json.dumps, events[:index] + events[index + 1:]))
        events[-2]["world"] = 1
        with self.assertRaises(ValueError):
            verify(map(json.dumps, events))

    def test_duplicate_and_invalid_data(self):
        events = capture()
        for extra in (json.dumps(events[6]), "{", "null", json.dumps(dict(events[6], kind="hook_error"))):
            lines = list(map(json.dumps, events))
            lines.insert(7, extra)
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                verify(lines)


if __name__ == "__main__":
    unittest.main()

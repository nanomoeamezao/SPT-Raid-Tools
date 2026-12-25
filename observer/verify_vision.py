import argparse
import json
import math
import sys
from pathlib import Path

from verify_sain import check as check_sain


counters = ("RegistrationSamples", "Registered", "VanillaLooks", "WeatherCalls", "OriginalWeather",
            "Lines", "SkippedLines", "ClearLines", "SkippedClear", "SpeedChanges", "SkippedChanges",
            "InvalidSpeeds", "SightGains", "SightLosses", "GoalSamples", "VisibleGoalSamples", "GoalStarts")
coefficients = ("Weather", "Rain", "Fog")


def valid_coefficient(c, calls):
    if any(type(c[k]) is not int or c[k] < 0 for k in ("Zero", "One", "Invalid")):
        return False
    if c["Invalid"] or c["Zero"] + c["One"] > calls:
        return False
    lo, hi = c["Min"], c["Max"]
    if not calls:
        return lo is None and hi is None
    if not all(type(n) in (float, int) and math.isfinite(n) for n in (lo, hi)) or lo > hi:
        return False
    if calls == 1 and lo != hi:
        return False
    for key, value in (("Zero", 0), ("One", 1)):
        if (c[key] == calls) != (lo == hi == value):
            return False
        if (c[key] and not lo <= value <= hi) or (not c[key] and value in (lo, hi)):
            return False
    return True


def check_bot(world, bot):
    label = f"world {world} bot {bot['Id']}"
    if "Vision" not in bot:
        raise ValueError(f"{label} lacks vision measurements")
    v = bot["Vision"]
    if type(bot["Excluded"]) is not bool or any(type(v[k]) is not int or v[k] < 0 for k in counters):
        raise ValueError(f"{label} invalid vision counters")
    if not (0 < v["RegistrationSamples"] == bot["Samples"] and
            v["Registered"] == (bot["Samples"] if bot["Excluded"] else 0)):
        raise ValueError(f"{label} look task registration {v['Registered']}/{v['RegistrationSamples']}, "
                         f"excluded={bot['Excluded']}, samples={bot['Samples']}")
    if not bot["Excluded"] and v["VanillaLooks"]:
        raise ValueError(f"{label} ran vanilla look updates while SAIN was active")
    if not (v["VisibleGoalSamples"] <= v["GoalSamples"] <= bot["Samples"] and
            v["GoalStarts"] <= v["GoalSamples"] and bool(v["GoalStarts"]) == bool(v["GoalSamples"])):
        raise ValueError(f"{label} inconsistent goal samples")
    skipped = v["SkippedLines"]
    if (v["InvalidSpeeds"] or v["SkippedClear"] or skipped + v["ClearLines"] > v["Lines"] or
            v["SkippedChanges"] > min(skipped, v["SpeedChanges"]) or
            v["SpeedChanges"] - v["SkippedChanges"] > v["Lines"] - skipped or
            (bot["Excluded"] and skipped)):
        raise ValueError(f"{label} inconsistent line of sight or nonfinite speed")
    calls = v["WeatherCalls"]
    if v["OriginalWeather"] != (calls if bot["Excluded"] else 0):
        raise ValueError(f"{label} unexpected weather original calls {v['OriginalWeather']}/{calls}")
    for key in coefficients:
        c = v[key]
        if not valid_coefficient(c, calls):
            raise ValueError(f"{label} invalid {key} summary {c}")
        if not bot["Excluded"] and c["One"] != calls:
            raise ValueError(f"{label} SAIN {key} output is not neutral")


def summarize(world, label, bots):
    rows = [b["Vision"] for b in bots]
    totals = {k: sum(v[k] for v in rows) for k in counters}
    ranges = []
    for key in coefficients:
        values = [v[key] for v in rows if v["WeatherCalls"]]
        if values:
            ranges.append(f"{key}={min(c['Min'] for c in values):g}..{max(c['Max'] for c in values):g}"
                          f" (zeros={sum(c['Zero'] for c in values)}, ones={sum(c['One'] for c in values)})")
    return (f"World {world} {label}, {len(rows)} bots, "
            f"registered={totals['Registered']}/{totals['RegistrationSamples']}, EFT looks={totals['VanillaLooks']}, "
            f"original weather={totals['OriginalWeather']}/{totals['WeatherCalls']}, {', '.join(ranges)}, "
            f"lines={totals['Lines']}, clear={totals['ClearLines']}, skipped={totals['SkippedLines']}, "
            f"speed changes={totals['SpeedChanges']} ({totals['SkippedChanges']} on skips), "
            f"sight gains/losses={totals['SightGains']}/{totals['SightLosses']}, "
            f"goal starts={totals['GoalStarts']}, visible goal samples={totals['VisibleGoalSamples']}/{totals['GoalSamples']}")


def check(capture, probe):
    capture, probe = list(capture), list(probe)
    check_sain(capture, probe)
    reports = []
    for result in map(json.loads, probe):
        world, bots = result["world"], result["bots"]
        for bot in bots:
            check_bot(world, bot)
        scavs = [b for b in bots if b["Excluded"] and b["Role"] == "assault"]
        pmcs = [b for b in bots if b["Role"] in ("pmcBEAR", "pmcUSEC")]
        if result.get("vanillaScavs") is not True or not scavs or not pmcs or any(b["Excluded"] for b in pmcs):
            raise ValueError(f"world {world} needs vanilla Scavs and SAIN PMCs")
        for label, group, branch in (("vanilla Scavs", scavs, "VanillaLooks"), ("SAIN PMCs", pmcs, "SkippedLines")):
            summary = summarize(world, label, group)
            required = ("WeatherCalls", "Lines", branch)
            missing = [k for k in required if not any(bot["Vision"][k] for bot in group)]
            if missing:
                raise ValueError(f"{summary}. No coverage of {', '.join(missing)}")
            reports.append(summary)
    return reports


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check vision measurements from two mixed SAIN raids.")
    parser.add_argument("capture", type=Path)
    path = parser.parse_args().capture
    try:
        print(*check(path.read_bytes().splitlines(), path.with_suffix(".sain").read_bytes().splitlines()), sep="\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"INCOMPLETE - {error}")

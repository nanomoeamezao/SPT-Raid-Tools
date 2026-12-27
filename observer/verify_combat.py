import argparse
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from verify import verify
from verify_encounters import verify_encounters


def vector(value):
    return isinstance(value, list) and len(value) == 3 and all(
        type(n) in (float, int) and math.isfinite(n) for n in value)


def trial_windows(trace, worlds):
    trials = {}
    for world in worlds:
        prefix = f" {world} Raid "
        events = [line.split(prefix, 1)[1] for line in trace.splitlines() if prefix in line]
        marks = [line for line in events if line.startswith(("fixture index=", "combat pair ", "combat end "))]
        match = re.fullmatch(r"fixture index=(\d+)\ncombat pair first=(-?\d+) second=(-?\d+) frame=(\d+)\n"
                             r"combat end frame=(\d+)", "\n".join(marks))
        if not match:
            raise ValueError(f"Raid {world} missing controlled combat markers")
        fixture, first, second, start, end = map(int, match.groups())
        if not first or not second or first == second or start >= end:
            raise ValueError(f"Raid {world} invalid controlled combat markers")
        trials[world] = fixture, first, second, start, end
    return trials


def check(lines, trials=None):
    worlds = defaultdict(lambda: defaultdict(list))
    previous = (0, 0)
    durations = defaultdict(list)
    ended = set()
    for line in lines:
        row = json.loads(line)
        world, frame, kind = row["world"], row["frame"], row["kind"]
        if (type(world) is not int or world < 1 or type(frame) is not int or frame < 0
                or (world, frame) < previous or world in ended):
            raise ValueError("Invalid combat event order")
        previous = world, frame
        if kind == "end":
            if row["valid"] is not True:
                raise ValueError("Combat probe reported an error")
            ended.add(world)
            continue
        actor = row["id"]
        if type(actor) is not int or actor <= 0:
            raise ValueError("Missing bot identity")
        if kind == "route":
            ms = row["elapsed"]
            if type(ms) not in (int, float) or not math.isfinite(ms) or ms < 0 or not vector(row["destination"]):
                raise ValueError("Invalid route timing")
            if trials is None or trials[world][3] < frame < trials[world][4]:
                durations[world].append((actor, ms))
            continue
        if (kind not in {"move", "steer", "fixed", "sample", "link", "teleport"}
                or any(type(row[k]) is not bool for k in ("registered", "active", "excluded", "ran"))
                or any(not vector(row[k]) for k in ("before", "after", "destination"))
                or type(row["commands"]) is not int or row["commands"] < 0
                or (row["commands"] and not row["ran"])
                or type(row["tick"]) not in (int, float) or not math.isfinite(row["tick"]) or row["tick"] < 0
                or not isinstance(row["layer"], str) or type(row["corner"]) is not int
                or type(row["turn"]) not in (int, float) or not 0 <= row["turn"] <= 180):
            raise ValueError("Invalid movement evidence")
        if trials is not None:
            _, first, second, start, end = trials[world]
            if not start < frame < end or row["unit"] not in (first, second):
                continue
        worlds[world][actor].append(row)
    if not worlds:
        raise ValueError("Missing movement evidence")
    for world, bots in worlds.items():
        counts = Counter()
        if trials is not None:
            _, first, second, _, _ = trials[world]
            if len(bots) != 2 or {row["unit"] for rows in bots.values() for row in rows} != {first, second}:
                raise ValueError(f"Raid {world} missing controlled actors")
        for rows in bots.values():
            if trials is not None and any(r["unit"] != rows[0]["unit"] for r in rows):
                raise ValueError(f"Raid {world} controlled actor changed identity")
            previous_move = previous_corner = None
            patrol = combat = False
            moved = set()
            inputs = set()
            instant = None
            for row in rows:
                kind = row["kind"]
                layer = row["layer"]
                active = row["active"] and row["registered"] and not row["excluded"] and layer.startswith("SAIN : ")
                owns_path = active and row["path"] is not None and row["moving"]
                if kind in ("move", "fixed", "link"):
                    counts[kind + ("Ran" if row["ran"] else "Skipped")] += 1
                if kind == "link" and active and row["ran"] and math.dist(row["before"], row["after"]) > 0.05:
                    counts["corrections" if owns_path else "pathlessCorrections"] += 1
                if kind == "link" and not row["ran"] and not owns_path:
                    counts["outsideSkips"] += 1
                if kind == "move" and not row["ran"] and not owns_path and layer != "OrbitBrainLayer":
                    counts["outsideMoveSkips"] += 1
                if kind == "teleport":
                    if not row["ran"]:
                        continue
                    previous_move = previous_corner = None
                    patrol = combat = False
                    inputs.clear()
                    continue
                if active and kind in ("steer", "move") and row["commands"]:
                    if instant != (row["frame"], row["tick"]):
                        instant = row["frame"], row["tick"]
                        inputs.clear()
                    if kind not in inputs and inputs:
                        counts["dual"] += 1
                    inputs.add(kind)
                    if kind == "steer":
                        counts["steering"] += 1
                        combat |= patrol
                        if (previous_corner and row["path"] is not None and row["path"] == previous_corner["path"]
                                and row["corner"] == previous_corner["corner"] + 1 and previous_corner["turn"] >= 20
                                and math.dist(row["after"], previous_corner["before"]) > 0.05):
                            counts["bends"] += 1
                        previous_corner = row
                        previous_move = None
                if active or row["active"] or not layer or layer.startswith("SAIN : "):
                    previous_move = None
                    continue
                orbit = layer == "OrbitBrainLayer"
                if not (kind == "move" and row["commands"] or orbit and kind == "sample"):
                    continue
                owner = "orbit" if orbit else "eft"
                if previous_move and all(row[k] == previous_move[k] for k in ("layer", "registered", "excluded")):
                    distance = math.dist(row["after"], previous_move["after"])
                    if distance <= 0.05:
                        continue
                    if distance < 10:
                        if row["excluded"] and not row["registered"]:
                            moved.add("excludedMoving")
                        if row["registered"] and not row["excluded"]:
                            patrol = True
                            if combat:
                                moved.add("resumed")
                                moved.add(owner + "Resumed")
                previous_move = row
            counts.update(moved)
        times = sorted(ms for actor, ms in durations[world] if actor in bots)
        yield dict(world=world, bots=len(bots), fixture=trials[world][0] if trials is not None else None, routes=len(times),
                   routeP95ms=times[math.ceil(0.95 * len(times)) - 1] if times else None,
                   **{key: counts[key] for key in ("steering", "dual", "corrections", "pathlessCorrections", "bends", "resumed",
                      "excludedMoving", "eftResumed", "orbitResumed", "moveRan", "moveSkipped", "linkRan",
                      "linkSkipped", "outsideSkips", "outsideMoveSkips", "fixedRan", "fixedSkipped")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Summarize observed movement. Review the paired trace for each correction.")
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        log = args.capture.read_bytes().splitlines()
        verify(log, map_id="factory4_day")
        ends = [(r["world"], r["frame"]) for r in map(json.loads, log) if r["kind"] == "world_end"]
        data = args.capture.with_suffix(".combat").read_bytes().splitlines()
        if [(r["world"], r["frame"]) for r in map(json.loads, data) if r["kind"] == "end"] != ends:
            raise ValueError("Combat trace missing or mismatched worlds")
        reports = list(check(data))
        for report in reports:
            print(json.dumps(report))
        if any(r["dual"] or r["corrections"] or r["outsideSkips"] or r["outsideMoveSkips"] for r in reports):
            parser.exit(1, "Review concurrent commands, position corrections or skipped calls outside the expected layers.\n")
        trace = args.capture.with_suffix(".driver").read_text()
        list(verify_encounters(trace))
        paired = list(check(data, trial_windows(trace, [1, 2])))
        for report in paired:
            print(json.dumps(report))
        if (len(paired) != 2 or not all(r["steering"] for r in paired)
                or not all(any(r[k] for r in paired) for k in ("bends", "resumed", "excludedMoving"))):
            raise ValueError("Insufficient controlled movement, corner, handoff or excluded control evidence")
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"INCOMPLETE - {error}\n")

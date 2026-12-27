import argparse
import json
import math
import re
from collections import Counter
from itertools import product
from pathlib import Path

from verify import verify as verify_lifecycle
from verify_sain import check as verify_sain


AIM_PATHS = {"RecalcTarget", "CheckDistAndRecalc"}
BODY_PARTS = {"Head", "Chest", "Stomach", "LeftArm", "RightArm", "LeftLeg", "RightLeg"}
CONTROL_OWNERS = ("registered", "excluded")
CONTROL_CELLS = tuple(product(CONTROL_OWNERS, (5, 10, 25, 50), ("Head", "Chest")))
CONTROLLERS = ("miss", "legacy")


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def token(value):
    return type(value) is int and value > 0


def vector(value):
    return isinstance(value, list) and len(value) == 3 and all(map(number, value))


def key(row, field):
    return row["world"], row[field]


def aim_results(records, mode):
    recalc = {}
    latest = {}
    writes = {}
    steering = {}
    paths = set()
    reviewed = set()
    excluded = set()
    previous_firing = set()
    lost = {}
    regained = set()
    repeated = set()
    failures = []
    legacy = {"original": 0, "skipped": 0}
    for index, row in enumerate(records):
        kind = row["kind"]
        if kind == "aim_write" and row.get("source") == "UpdateEndTargetPoint":
            legacy["original" if row.get("original") is True else "skipped"] += 1
            if row.get("owner") == "excluded" and row.get("original") is False:
                failures.append(f"Excluded shooter skipped original UpdateEndTargetPoint at frame {row['frame']}.")
        if kind not in {"recalc", "aim_write", "steer", "aim_state", "fire"}:
            continue
        if not token(row.get("shooter")) or not token(row.get("target")):
            continue
        pair = row["world"], row["shooter"], row["target"]
        if kind == "aim_state":
            if row.get("aiming") is False and pair in previous_firing:
                lost[pair] = index
                regained.discard(pair)
            elif row.get("aiming") is True and pair in lost:
                regained.add(pair)
            continue
        if kind == "recalc":
            recalc[key(row, "recalc")] = index, row
            latest[pair] = row["recalc"]
            continue
        if kind == "aim_write":
            writes[key(row, "write")] = index, row
            continue
        if kind == "steer":
            steering[key(row, "steer")] = index, row
            continue
        if row.get("aiming") is not True or not token(row.get("recalc")) or latest.get(pair) != row["recalc"]:
            continue
        route_index, route = recalc.get(key(row, "recalc"), (-1, {}))
        direction = row.get("direction")
        if (route.get("path") not in AIM_PATHS or not 0 <= row["frame"] - route["frame"] <= 2
                or not same_aim(row, route) or route_index <= lost.get(pair, -1)
                or not vector(direction) or not 0.9 <= math.hypot(*direction) <= 1.1):
            continue
        delegated = recalc.get((row["world"], route.get("delegated")))
        route_paths = {route["path"]}
        if delegated is not None:
            inner_index, inner = delegated
            if (not lost.get(pair, -1) < inner_index < route_index or inner["frame"] != route["frame"]
                    or inner.get("path") not in AIM_PATHS or not same_aim(row, inner)
                    or not same_point(route.get("end"), inner.get("end"))):
                continue
            route_paths.add(inner["path"])
        elif route.get("delegated") != 0:
            continue
        if row.get("owner") == "excluded" and row.get("combat") is False:
            if route.get("original") is False or (delegated is not None and inner.get("original") is False):
                failures.append(f"Excluded shooter skipped original {route['path']} at shot {row['shot']}.")
            elif (route.get("original") is True and (delegated is None or inner.get("original") is True)
                    and row.get("write") == 0 and same_point(route.get("end"), row.get("end"))
                    and same_point(route.get("real"), row.get("real"))):
                excluded.update(route_paths)
            continue
        if row.get("owner") != "registered" or row.get("combat") is not True or not token(row.get("steer")):
            continue
        steer_index, steer = steering.get(key(row, "steer"), (-1, {}))
        if (steer_index <= route_index or not same_aim(row, steer) or steer.get("recalc") != row["recalc"]
                or steer.get("write") != row.get("write") or not 0 <= row["frame"] - steer["frame"] <= 2
                or not same_point(steer.get("point"), steer.get("end"))
                or not same_point(steer.get("point"), row.get("end"))
                or not same_point(steer.get("real"), row.get("real"))):
            continue
        sample = route
        multiplier = 1
        write_id = row.get("write")
        if token(write_id):
            write_index, sample = writes.get((row["world"], write_id), (-1, {}))
            if (not lost.get(pair, -1) < write_index < steer_index or not same_aim(row, sample)
                    or sample.get("owner") != "registered" or sample.get("combat") is not True):
                continue
            if mode == "SetEndPoint":
                if (sample.get("source") != mode or sample.get("original") is not True
                        or type(sample.get("prepared")) is not bool or not route_index < write_index
                        or sample.get("recalc") != row["recalc"]):
                    continue
                multiplier = 0.1 if sample["prepared"] else 1
            elif (sample.get("source") != "UpdateEndTargetPoint" or sample.get("original") is not False
                  or not (route.get("legacy") == write_id and write_index < route_index
                          or sample.get("recalc") == row["recalc"] and route_index < write_index)):
                continue
        elif mode == "SetEndPoint" or write_id != 0 or route.get("legacy") != 0:
            continue
        end, real, offset = (sample.get(field) for field in ("end", "real", "offset"))
        scale = sample.get("scale")
        if sample is route and same_point(offset, steer.get("offset")):
            end = steer["point"]
        if (not same_point(end, steer.get("point")) or not same_point(real, steer.get("real"))
                or not vector(offset) or not number(scale)):
            continue
        expected = [point + delta * scale * multiplier for point, delta in zip(real, offset)]
        if math.dist(expected, real) < 0.002:
            continue
        error = math.dist(expected, end)
        before_scale = sample.get("beforeScale")
        if error > 0.001 and number(before_scale) and before_scale != scale:
            before_expected = [point + delta * before_scale for point, delta in zip(real, offset)]
            if same_point(before_expected, end):
                continue
        paths.update(route_paths)
        reviewed.add(key(row, "shot"))
        if error > 0.001:
            failures.append(f"Shot {row['shot']} after {route['path']} differs from one offset by {error:.4g} m.")
        if pair in regained:
            repeated.add(pair)
        previous_firing.add(pair)
    missing = [f"registered firing after {path}" for path in sorted(AIM_PATHS - paths)]
    if not excluded:
        missing.append("excluded firing after an original recalculation")
    if not repeated:
        missing.append("same-shooter, same-target loss and reacquisition between observed shots")
    return failures, missing, (f"{len(reviewed)} registered firing samples, {len(excluded)} excluded paths, "
                               f"UpdateEndTargetPoint calls {sum(legacy.values())} ({legacy['skipped']} original skipped)")


def same_aim(first, second):
    return all(first.get(field) == second.get(field) for field in ("shooter", "target"))


def same_point(first, second):
    return vector(first) and vector(second) and math.dist(first, second) <= 0.001


def damage_results(records):
    shots = {key(row, "shot"): row for row in records if row["kind"] == "fire"}
    decisions = {}
    covered = set()
    failures = []
    for row in records:
        if row["kind"] == "decision" and token(row.get("impact")) and row.get("controller") == "miss":
            decisions.setdefault(key(row, "impact"), []).append(row)
        if row["kind"] != "impact" or not token(row.get("shot")) or not token(row.get("impact")):
            continue
        matching = decisions.get(key(row, "impact"), [])
        fire = shots.get(key(row, "shot"))
        part = row.get("part")
        if (len(matching) != 1 or fire is None or fire["frame"] > row["frame"]
                or not token(row.get("shooter")) or fire.get("shooter") != row["shooter"]
                or not token(row.get("target")) or part not in BODY_PARTS or row.get("damageable") is not True
                or row.get("local") is not True):
            continue
        decision = matching[0]
        owner = decision.get("owner")
        if fire["frame"] > decision["frame"] or decision["frame"] != row["frame"]:
            continue
        if any(row.get(field) != decision.get(field) for field in ("shooter", "target", "part", "shot")):
            continue
        allowed, original, damage = (decision.get(field) for field in ("allowed", "original", "damage"))
        before, after = row.get("before"), row.get("after")
        if (type(allowed) is not bool or not all(map(number, (before, after, damage)))
                or damage <= 0 or before <= 0 or after < 0):
            continue
        label = f"{owner} {part}, shot {row['shot']}"
        if owner == "registered" and not allowed:
            failures.append(f"Controller refused damage for {label}.")
        if owner != "registered" and original is False:
            failures.append(f"Controller skipped the original decision for {label}.")
        if owner != "registered" and (owner != "excluded" or original is not True):
            continue
        if (not allowed and abs(before - after) > 0.001) or after > before:
            failures.append(f"Decision and health change disagree for {label}.")
        if allowed and before - after <= 0.001:
            continue
        covered.add((owner, "head" if part == "Head" else "body"))
    expected = {(owner, part) for owner in ("registered", "excluded") for part in ("head", "body")}
    missing = [f"{owner} {part} hit on the local PMC with decision and health" for owner, part in sorted(expected - covered)]
    return failures, missing, f"{len(covered)} of {len(expected)} impact controls observed"


def shot_worlds(records):
    ready = [row for row in records if row.get("kind") == "ready"]
    if len(ready) != 1 or ready[0].get("schema") not in {1, 2}:
        raise ValueError("Missing supported shot probe registration record.")
    if any(row.get("kind") == "error" for row in records):
        raise ValueError("Shot probe reported an error.")
    worlds = set()
    ended = set()
    seen = set()
    last_frame = -1
    for row in records:
        world, frame = row.get("world"), row.get("frame")
        kind = row.get("kind")
        if type(world) is not int or world < 0 or type(frame) is not int or frame < last_frame:
            raise ValueError("Missing or out-of-order world or frame.")
        last_frame = frame
        if not world:
            if kind != "ready":
                raise ValueError("Unexpected record outside a world.")
            continue
        if world in ended or worlds and world < max(worlds):
            raise ValueError("Records followed world completion or crossed world boundaries.")
        worlds.add(world)
        if kind == "end":
            ended.add(world)
        field = {"fire": "shot", "recalc": "recalc", "impact": "impact",
                 "steer": "steer", "aim_write": "write",
                 "command": "command", "release": "command"}.get(kind)
        if field:
            value = row.get(field)
            identity = kind, world, value
            if not token(value) or identity in seen:
                raise ValueError(f"Invalid or duplicate {field} identity.")
            seen.add(identity)
    if not worlds or worlds != ended:
        raise ValueError("Missing completed raid trace.")
    return ready[0], sorted(worlds)


def verify(records, trial, trace=None):
    if trial == "controlled":
        return verify_controlled([(records, trace)])
    if any(row.get("kind") == "command" for row in records):
        return "inconclusive", ["Commanded shots require --controlled."]
    try:
        ready, worlds = shot_worlds(records)
    except ValueError as error:
        return "inconclusive", [str(error)]
    mode = ready.get("aim")
    if trial == "aim" and (ready.get("schema") != 2 or mode not in {"recalc", "SetEndPoint"}):
        return "inconclusive", ["Shot probe lacks recalculation and steering samples."]
    if trial == "aim":
        failures, missing, summary = aim_results(records, mode)
    else:
        if trace is not None:
            records = damage_window(records, trace, worlds)
        failures, missing, summary = damage_results(records)
    if failures:
        return "fail", [*failures, *(f"Missing {case}." for case in missing), summary]
    if missing:
        return "inconclusive", [*(f"Missing {case}." for case in missing), summary]
    return "pass", [summary]


def damage_windows(trace, worlds):
    if not trace.rstrip().endswith("2 Done complete"):
        raise ValueError("Incomplete damage trial")
    windows = {}
    for world in worlds:
        prefix = f" {world} Raid "
        events = [line.split(prefix, 1)[1] for line in trace.splitlines() if prefix in line]
        marks = [line for line in events if line.startswith(("damage start ", "damage end ", "test-pmc ",
                                                              "damage coefficient=", "damage ready ", "damage player-killed",
                                                              "encounter spawn-verified ", "encounter cleanup-verified "))]
        killed = "damage player-killed" in marks
        if killed:
            results = [line.split(f" {world} Results ", 1)[1] for line in trace.splitlines()
                       if f" {world} Results " in line]
            sequence = [r for r in results if r in {"disposed", "damage verified-killed", "results-main-menu", "results-exit-next"}]
            if len(sequence) != 3 or sequence[:2] != ["disposed", "damage verified-killed"] or not sequence[2].startswith("results-"):
                raise ValueError(f"Raid {world} missing disposal or exit after lethal damage")
        match = re.fullmatch(r"test-pmc damageable\ndamage coefficient=0\.1\n"
                             r"encounter spawn-verified slot=1 role=assault side=Savage\ndamage ready full-health\n"
                             r"damage start shooter=(-?\d+) frame=(\d+)\ndamage end frame=(\d+)\n"
                             r"(?:encounter cleanup-verified slot=1|damage player-killed)", "\n".join(marks))
        if not match:
            raise ValueError(f"Raid {world} missing controlled damage trial or cleanup")
        unit, start, end = map(int, match.groups())
        if not unit or end <= start:
            raise ValueError(f"Raid {world} invalid damage trial window")
        windows[world] = unit, start, end, killed
    return windows


def damage_window(records, trace, worlds):
    windows = damage_windows(trace, worlds)
    selected = []
    for row in records:
        if row["world"] not in windows:
            continue
        unit, start, end, _ = windows[row["world"]]
        if start <= row["frame"] <= end and (row["kind"] != "fire" or
                                            (row.get("unit") == unit and row.get("role") == "assault")):
            selected.append(row)
    return selected


def valid_control_range(row, distance):
    measured = row.get("distance")
    return number(measured) and abs(measured - distance) <= 0.35 + 1e-6


def controlled_hit(command, events, unit, killed, stats, distances, failures, label):
    identity = ("shooter", "unit", "role", "owner")
    controls = ("full", "clear", "hostile", "acquired", "ready")
    shooter, target = command.get("shooter"), command.get("target")
    attempt = command["command"]
    distance, part = command["range"], command["part"]
    fires = [(index, row) for index, row in enumerate(events) if row["kind"] == "fire" and
             (row.get("command") == attempt or row.get("unit") == unit or row.get("shooter") == shooter)]
    stats["shots"] += len(fires)
    distances.extend(row["distance"] for _, row in fires if number(row.get("distance")))
    if (not token(shooter) or not token(target) or shooter == target
            or type(command.get("unit")) is not int or command["unit"] != unit
            or command.get("role") != "assault" or not all(command.get(flag) is True for flag in controls)
            or not valid_control_range(command, distance)):
        return "invalid command preconditions"

    releases = [(index, row) for index, row in enumerate(events) if row["kind"] == "release"]
    if len(releases) != 1 or releases[0][1].get("command") != attempt:
        return "missing or mismatched release"
    release_index, release = releases[0]
    if release.get("accepted") is not True:
        return "fire request rejected"
    if release.get("stable") is not True:
        return "placement changed"
    if type(release.get("count")) is not int or release["count"] != 1 or len(fires) != 1:
        return "expected one projectile"
    fire_index, fire = fires[0]
    shot = fire["shot"]
    cleared = (fire.get("target") == 0 and fire["frame"] == command["frame"]
               and same_point(fire.get("end"), command.get("point")))
    if (fire_index >= release_index or not token(fire.get("command")) or fire["command"] != attempt
            or any(type(fire.get(field)) is not int for field in ("shooter", "target", "unit"))
            or (fire["target"] != target and not cleared)
            or any(fire.get(field) != command[field] for field in identity)
            or not valid_control_range(fire, distance)):
        return "projectile does not match command"

    local = [(index, row) for index, row in enumerate(events)
             if row["kind"] == "impact" and row.get("local") is True]
    impacts = [(index, row) for index, row in local if row.get("shot") == shot]
    for _, row in impacts:
        actual = row.get("part")
        if actual in BODY_PARTS:
            stats[f"landed {actual}"] += 1
    if len(impacts) != len(local):
        return "other projectile hit the local PMC"
    if not impacts:
        if any(row["kind"] == "decision" and row.get("shooter") == shooter and row.get("target") == target
               for row in events):
            return "decision without a matched impact"
        stats["misses"] += 1
        return "no local impact"
    hits = [(index, row) for index, row in impacts if row.get("part") == part]
    if len(hits) != 1:
        return "wrong body part" if not hits else "multiple intended-part impacts"
    impact_index, hit = hits[0]
    if (impact_index <= fire_index or any(not token(hit.get(field)) for field in ("shot", "shooter", "target"))
            or hit["shooter"] != shooter or hit["target"] != target
            or hit.get("damageable") is not True or hit.get("coefficient") != 0.1):
        return "unverified local impact"

    decisions = {}
    for index, row in enumerate(events):
        if row["kind"] != "decision":
            continue
        if row.get("impact") != hit["impact"]:
            if (row.get("impact") == 0 and row["frame"] == hit["frame"] and row.get("shooter") == shooter
                    and row.get("target") == target and row.get("part") == part):
                if (index > impact_index and row.get("damage") == 0 and row.get("allowed") is True
                        and row.get("original") is True and row.get("owner") == command["owner"]
                        and row.get("type") == "Bullet" and type(fire.get("fireIndex")) is int
                        and row.get("fireIndex") == fire["fireIndex"]):
                    stats["zero damage follow-ups"] += 1
                    continue
                return "unlinked controller decision"
            continue
        controller = row.get("controller")
        if (controller not in CONTROLLERS or controller in decisions or not fire_index < index < impact_index
                or any(not token(row.get(field)) for field in ("impact", "shot", "shooter", "target"))
                or row.get("type") != "Bullet" or type(row.get("fireIndex")) is not int
                or type(fire.get("fireIndex")) is not int or row["fireIndex"] != fire["fireIndex"]
                or row["frame"] != hit["frame"]
                or any(row.get(field) != hit.get(field) for field in ("shot", "shooter", "target", "part"))
                or any(type(row.get(field)) is not bool for field in ("allowed", "original", "armor", "combat"))
                or not number(row.get("damage")) or row["damage"] <= 0):
            return "ambiguous controller decision"
        decisions[controller] = row
    if not decisions:
        return "missing controller decision"

    skipped = False
    for controller, row in decisions.items():
        stats[f"{controller} {'allow' if row['allowed'] else 'deny'}"] += 1
        if controller == "miss" and row["original"]:
            if type(row.get("initial")) is not bool:
                return "missing initial decision"
            if row["initial"] != row["allowed"]:
                stats["changed decisions"] += 1
                if (row.get("owner") != "registered" or part != "Head" or not row["allowed"]
                        or row["armor"] or hit.get("armor") is not False):
                    failures.append(f"{label}: unexpected change to the original {part} decision for {row.get('owner')}.")
                    return "unexpected decision change"
        if not row["original"]:
            stats[f"{controller} skipped"] += 1
            skipped = True
            failures.append(f"{label}: {controller} skipped the original decision for {row.get('owner')}.")
    if skipped:
        return "original decision skipped"
    if any(row.get("owner") != command["owner"] for row in decisions.values()):
        return "owner unconfirmed at decision"
    if hit.get("armor") is not False or any(row["armor"] for row in decisions.values()):
        return "armor evidence"
    before, after = hit.get("before"), hit.get("after")
    if not all(map(number, (before, after))) or before <= 0 or after < 0:
        return "invalid health evidence"

    denied = [controller for controller, row in decisions.items() if not row["allowed"]]
    change = before - after
    if denied and abs(change) > 0.001:
        return "health changed despite a denial"
    if not denied and change <= 0.001:
        return "health did not decrease after allowance"
    if denied and command["owner"] == "registered":
        if killed:
            return "lethal raid cannot establish refusal"
        for controller in denied:
            stats[f"{controller} refusals"] += 1
            failures.append(f"{label}: {controller} refused damage for the registered shooter with unchanged health.")
    if "miss" not in decisions:
        return "missing miss-controller decision"
    stats["valid hits"] += 1
    if cleared:
        stats["cleared target"] += 1
    return None


def verify_controlled(captures):
    counts = {cell: Counter() for cell in CONTROL_CELLS}
    distances = {cell: [] for cell in CONTROL_CELLS}
    reasons = {cell: Counter() for cell in CONTROL_CELLS}
    failures, invalid = [], []
    seen = set()
    for capture, (records, trace) in enumerate(captures, 1):
        try:
            if not trace or trace in seen:
                raise ValueError("Missing or duplicate controlled capture.")
            seen.add(trace)
            ready, worlds = shot_worlds(records)
            if ready["schema"] != 2 or worlds != [1, 2]:
                raise ValueError("Controlled mode requires a schema 2 shot trace for two raids.")
            windows = damage_windows(trace, worlds)
        except ValueError as error:
            invalid.append(f"Capture {capture}: {error}")
            continue
        for world, (unit, start, end, killed) in windows.items():
            commands = []
            for row in records:
                if row["world"] != world or not start <= row["frame"] <= end:
                    continue
                if row["kind"] == "command":
                    commands.append((row, []))
                elif commands:
                    commands[-1][1].append(row)
            for command, events in commands:
                owner = CONTROL_OWNERS[world - 1]
                cell = owner, command.get("range"), command.get("part")
                label = f"Capture {capture}, raid {world}, command {command['command']}"
                if type(cell[1]) is not int or not isinstance(cell[2], str) or cell not in counts or command.get("owner") != owner:
                    invalid.append(f"{label}: unexpected owner, range or target part.")
                    continue
                stats = counts[cell]
                stats["commands"] += 1
                reason = controlled_hit(command, events, unit, killed, stats, distances[cell], failures, label)
                if reason:
                    reasons[cell][reason] += 1

    details = []
    missing = False
    for cell, stats in counts.items():
        owner, distance, part = cell
        observed = distances[cell]
        measured = f"{min(observed):.2f}-{max(observed):.2f} m" if observed else "unavailable"
        hits = stats["valid hits"]
        missing |= hits < 2
        details.append(f"{owner} {distance} m {part}: commands={stats['commands']}, "
                       f"actual projectiles={stats['shots']}, measured range={measured}, misses={stats['misses']}, "
                       f"valid hits={hits}/2")
        if any(name.startswith("landed ") for name in stats):
            details.append("  Local impacts: " + ", ".join(f"{name[7:]}={n}" for name, n in sorted(stats.items())
                                                           if name.startswith("landed ")))
        for controller in CONTROLLERS:
            details.append(f"  {controller}: allowed={stats[f'{controller} allow']}, denied={stats[f'{controller} deny']}, "
                           f"original skipped={stats[f'{controller} skipped']}, confirmed refusals={stats[f'{controller} refusals']}")
        if reasons[cell]:
            details.append("  Incomplete: " + ", ".join(f"{reason} ({n})" for reason, n in reasons[cell].most_common()))
        if stats["zero damage follow-ups"]:
            details.append(f"  Additional zero-damage callbacks={stats['zero damage follow-ups']}")
        if stats["cleared target"]:
            details.append(f"  Same-frame shots with cleared goal and matching aim point={stats['cleared target']}")
        if stats["changed decisions"]:
            details.append(f"  Miss-controller results changed after the original call={stats['changed decisions']}")
    status = "inconclusive" if missing or invalid else "pass"
    if failures:
        status = "fail"
    return status, [*failures, *invalid, *details]


def read_capture(path, trial):
    log = path.with_suffix(".jsonl").read_bytes().splitlines()
    if trial == "controlled":
        verify_sain(log, path.with_suffix(".sain").read_bytes().splitlines(), map_id="factory4_day")
    else:
        verify_lifecycle(log, map_id="factory4_day")
    ends = [(r["world"], r["frame"]) for r in map(json.loads, log) if r["kind"] == "world_end"]
    with path.with_suffix(".shots").open(encoding="utf-8") as capture:
        records = [json.loads(line) for line in capture if line.strip()]
    if any(not isinstance(row, dict) for row in records):
        raise ValueError("expected JSON records")
    if [(r["world"], r["frame"]) for r in records if r["kind"] == "end"] != ends:
        raise ValueError("Missing or mismatched shot trace")
    trace = path.with_suffix(".driver").read_text() if trial in {"damage", "controlled"} else None
    return records, trace


def main():
    parser = argparse.ArgumentParser(description="Review observed aim or damage evidence from a raid.")
    parser.add_argument("capture", type=Path, nargs="+", help="paired observer .jsonl capture(s)")
    trial = parser.add_mutually_exclusive_group(required=True)
    trial.add_argument("--aim", dest="trial", action="store_const", const="aim")
    trial.add_argument("--damage", dest="trial", action="store_const", const="damage")
    trial.add_argument("--controlled", dest="trial", action="store_const", const="controlled")
    args = parser.parse_args()
    if args.trial != "controlled" and len(args.capture) != 1:
        parser.error("multiple captures require --controlled")
    try:
        if args.trial == "controlled":
            captures = [read_capture(path, args.trial) for path in args.capture]
            status, details = verify_controlled(captures)
        else:
            records, trace = read_capture(args.capture[0], args.trial)
            status, details = verify(records, args.trial, trace)
    except (OSError, KeyError, ValueError, TypeError, OverflowError) as error:
        status, details = "inconclusive", [str(error)]
    print(status)
    for detail in details:
        print(detail)
    return {"pass": 0, "fail": 1, "inconclusive": 2}[status]


if __name__ == "__main__":
    raise SystemExit(main())

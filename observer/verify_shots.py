import argparse
import json
import math
import re
from pathlib import Path

from verify import verify as verify_lifecycle


AIM_PATHS = {"RecalcTarget", "CheckDistAndRecalc"}
BODY_PARTS = {"Head", "Chest", "Stomach", "LeftArm", "RightArm", "LeftLeg", "RightLeg"}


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


def verify(records, trial, trace=None):
    ready = [row for row in records if row.get("kind") == "ready"]
    if len(ready) != 1 or ready[0].get("schema") not in {1, 2}:
        return "inconclusive", ["Missing supported shot probe registration record."]
    mode = ready[0].get("aim")
    if trial == "aim" and (ready[0].get("schema") != 2 or mode not in {"recalc", "SetEndPoint"}):
        return "inconclusive", ["Shot probe lacks recalculation and steering samples."]
    if any(row.get("kind") == "error" for row in records):
        return "inconclusive", ["Shot probe reported an error."]
    worlds = set()
    ended = set()
    seen = set()
    last_frame = -1
    for row in records:
        world, frame = row.get("world"), row.get("frame")
        kind = row.get("kind")
        if type(world) is not int or world < 0 or type(frame) is not int or frame < last_frame:
            return "inconclusive", ["Missing or out-of-order world or frame."]
        last_frame = frame
        if not world:
            if kind != "ready":
                return "inconclusive", ["Unexpected record outside a world."]
            continue
        if world in ended or worlds and world < max(worlds):
            return "inconclusive", ["Records followed world completion or crossed world boundaries."]
        worlds.add(world)
        if kind == "end":
            ended.add(world)
        field = {"fire": "shot", "recalc": "recalc", "impact": "impact",
                 "steer": "steer", "aim_write": "write"}.get(kind)
        if field:
            value = row.get(field)
            identity = kind, world, value
            if not token(value) or identity in seen:
                return "inconclusive", [f"Invalid or duplicate {field} identity."]
            seen.add(identity)
    if not worlds or worlds != ended:
        return "inconclusive", ["Missing completed raid trace."]
    if trial == "aim":
        failures, missing, summary = aim_results(records, mode)
    else:
        if trace is not None:
            records = damage_window(records, trace, sorted(worlds))
        failures, missing, summary = damage_results(records)
    if failures:
        return "fail", [*failures, *(f"Missing {case}." for case in missing), summary]
    if missing:
        return "inconclusive", [*(f"Missing {case}." for case in missing), summary]
    return "pass", [summary]


def damage_window(records, trace, worlds):
    if not trace.rstrip().endswith("2 Done complete"):
        raise ValueError("Incomplete damage trial")
    selected = []
    for world in worlds:
        prefix = f" {world} Raid "
        events = [line.split(prefix, 1)[1] for line in trace.splitlines() if prefix in line]
        marks = [line for line in events if line.startswith(("damage start ", "damage end ", "test-pmc ",
                                                              "damage coefficient=", "damage ready ", "damage player-killed",
                                                              "encounter spawn-verified ", "encounter cleanup-verified "))]
        if "damage player-killed" in marks:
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
        selected.extend(row for row in records if row["world"] == world and start <= row["frame"] <= end
                        and (row["kind"] != "fire" or (row.get("unit") == unit and row.get("role") == "assault")))
    return selected


def main():
    parser = argparse.ArgumentParser(description="Review observed aim or damage evidence from a raid.")
    parser.add_argument("capture", type=Path, help="paired observer .jsonl file")
    trial = parser.add_mutually_exclusive_group(required=True)
    trial.add_argument("--aim", dest="trial", action="store_const", const="aim")
    trial.add_argument("--damage", dest="trial", action="store_const", const="damage")
    args = parser.parse_args()
    try:
        log = args.capture.with_suffix(".jsonl").read_bytes().splitlines()
        verify_lifecycle(log, map_id="factory4_day")
        ends = [(r["world"], r["frame"]) for r in map(json.loads, log) if r["kind"] == "world_end"]
        with args.capture.with_suffix(".shots").open(encoding="utf-8") as capture:
            records = [json.loads(line) for line in capture if line.strip()]
        if any(not isinstance(row, dict) for row in records):
            raise ValueError("expected JSON records")
        if [(r["world"], r["frame"]) for r in records if r["kind"] == "end"] != ends:
            raise ValueError("Missing or mismatched shot trace")
        trace = args.capture.with_suffix(".driver").read_text() if args.trial == "damage" else None
        status, details = verify(records, args.trial, trace)
    except (OSError, KeyError, ValueError, TypeError, OverflowError) as error:
        status, details = "inconclusive", [str(error)]
    print(status)
    for detail in details:
        print(detail)
    return {"pass": 0, "fail": 1, "inconclusive": 2}[status]


if __name__ == "__main__":
    raise SystemExit(main())

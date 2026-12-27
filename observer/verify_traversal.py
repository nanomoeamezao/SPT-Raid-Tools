import argparse
import json
import math
import re
from pathlib import Path

from verify import verify
from verify_combat import trial_windows, vector


ROUTES = {
    1: ((9.03, -2.65, 19.97), (11.32, -2.67, 19.86), (14.78, -2.65, 20.56),
        (13.50, -1.92, 20.90), (12.50, -1.03, 21.05), (11.0, 0.03, 21.1), (13.69, 0.227, 24.124)),
    2: ((-19.91, -3.89, -7.77), (-20.47, -2.28, -11.79), (-20.76, -1.10, -14.64),
        (-21.2, 0.085, -17.3), (-21.8, 0.074, -18.2)),
}
HAZARDS = {1: {"east": 1, "west": 4}, 2: {"ramp": 2}}
MAX_FRAME_GAP = 8
MAX_AIR_FRAMES = 12


def traversal_window(trace, world, opened, closed):
    prefix = f" {world} Raid traversal "
    events = [line.split(prefix, 1)[1] for line in trace.splitlines() if prefix in line]
    marks = [line for line in events if not line.startswith("place ")]
    match = re.fullmatch(r"(?:start unit=(-?\d+) frame=(\d+)\n)?end unit=(-?\d+) frame=(\d+) "
                         r"result=(arrived|unsupported|timeout|lost|no-path|no-placement)", "\n".join(marks))
    if not match:
        raise ValueError(f"Raid {world} missing or unordered traversal markers")
    unit, end = int(match[3]), int(match[4])
    start = int(match[2]) if match[2] is not None else end
    result = match[5]
    if (not unit or match[1] is not None and int(match[1]) != unit or not opened < start <= end < closed
            or start == end and result in ("arrived", "unsupported", "timeout")):
        raise ValueError(f"Raid {world} invalid traversal markers")
    return unit, start, end, result


def near(position, point, radius):
    return abs(position[1] - point[1]) <= 0.4 and math.dist(position[::2], point[::2]) <= radius


def support(row, side):
    data = row.get(side + "Support")
    if data is None:
        return None, False
    grounded, floor, collider, state = (data[key] for key in ("grounded", "floor", "collider", "state"))
    if (type(grounded) is not bool or not isinstance(state, str)
            or floor is not None and (type(floor) not in (int, float) or not math.isfinite(floor))
            or collider is not None and not isinstance(collider, str)):
        raise ValueError("Invalid floor evidence")
    return data, grounded and floor is not None and bool(collider) and abs(row[side][1] - floor) <= 0.35


def summarize(world, window, rows, identities):
    unit, start, end, result = window
    route = ROUTES[world]
    controls = {key: dict(steering=0, linkSkipped=0) for key in HAZARDS[world]}
    failures = {}
    missing, checkpoints = [], []
    report = dict(world=world, unit=unit, start=start, end=end, result=result, rows=len(rows), checkpoints=checkpoints,
                  controls=controls, failures=failures, missing=missing)
    if result == "unsupported":
        failures["driver observed unsupported descent"] = end
    elif result != "arrived":
        missing.append(f"driver {result}")
    if not rows:
        missing.append("no traversal movement rows")
        return report
    actors = {row["id"] for row in rows}
    if len(actors) != 1 or identities[rows[0]["id"]] != unit:
        missing.append("mixed observer identities")
        return report
    report["actor"] = rows[0]["id"]

    air_frame = None
    air_y = min_y = rows[0]["before"][1]
    max_air = max_gap = missing_support = air_samples = 0
    max_step = 0.0
    start_support, start_grounded = support(rows[0], "before")
    previous_frame, previous = start, rows[0]["before"]
    for row in rows:
        kind, frame = row["kind"], row["frame"]
        before, after = row["before"], row["after"]
        gap = frame - previous_frame
        step = math.dist(before, after)
        if gap <= MAX_FRAME_GAP:
            step = max(step, math.dist(previous, before))
        else:
            air_frame = None
        max_step, max_gap = max(max_step, step), max(max_gap, gap)
        if step > 1:
            failures.setdefault("position discontinuity", frame)
        if kind == "teleport" and row["ran"]:
            failures.setdefault("teleport during traversal", frame)
        if kind == "link" and row["ran"] and math.dist(before, after) > 0.05:
            failures.setdefault("native link displacement", frame)
        owns_path = (row["registered"] and row["active"] and not row["excluded"] and row["moving"]
                     and row["path"] is not None and row["layer"].startswith("SAIN : "))
        before_support, before_grounded = support(row, "before")
        after_support, after_grounded = support(row, "after")
        for position, data, grounded in ((before, before_support, before_grounded), (after, after_support, after_grounded)):
            min_y = min(min_y, position[1])
            if position[1] < route[0][1] - 1:
                failures.setdefault("below traversal floor", frame)
            if grounded or data is None or data["grounded"]:
                air_frame = None
            else:
                air_samples += 1
                if air_frame is None:
                    air_frame, air_y = frame, position[1]
                max_air = max(max_air, frame - air_frame + 1)
                if frame - air_frame >= MAX_AIR_FRAMES or air_y - position[1] > 0.55:
                    failures.setdefault("sustained loss of ground", frame)
            missing_support += data is None or data["grounded"] and not grounded
            index = len(checkpoints)
            if (index < len(route) and grounded and near(position, route[index], 1 if index in (0, len(route) - 1) else 0.8)
                    and abs(data["floor"] - route[index][1]) <= 0.4):
                checkpoints.append(dict(index=index, frame=frame, position=position, floor=data["floor"],
                                        collider=data["collider"], state=data["state"]))
        if owns_path and before_grounded:
            for name, index in HAZARDS[world].items():
                if near(before, route[index], 1):
                    controls[name]["steering"] += kind == "steer" and row["commands"] > 0
                    controls[name]["linkSkipped"] += kind == "link" and not row["ran"]
        previous_frame, previous = frame, after

    max_gap = max(max_gap, end - previous_frame)
    report.update(minY=min_y, maxFrameGap=max_gap, maxStep=round(max_step, 3), airborneSamples=air_samples,
                  maxAirborneFrames=max_air, missingSupportSamples=missing_support)
    if max_gap > MAX_FRAME_GAP:
        missing.append("movement frame gap")
    if (not start_grounded or not near(rows[0]["before"], route[0], 1)
            or abs(start_support["floor"] - route[0][1]) > 0.4):
        missing.append("missing supported start")
    if not after_grounded or not near(previous, route[-1], 1) or abs(after_support["floor"] - route[-1][1]) > 0.4:
        missing.append("missing supported end")
    if len(checkpoints) < len(route):
        missing.append(f"ordered supported checkpoints {len(checkpoints)}/{len(route)}")
    if missing_support:
        missing.append("unverified floor samples")
    for name, counts in controls.items():
        if not all(counts.values()):
            missing.append(f"{name} missing steering or skipped link")
    return report


def check(lines, windows, ends):
    rows = {world: [] for world in windows}
    identities = {world: {} for world in windows}
    previous = (0, 0)
    ended = {}
    for line in lines:
        row = json.loads(line)
        world, frame, kind = row["world"], row["frame"], row["kind"]
        if (type(world) is not int or world not in ends or type(frame) is not int or frame < 0
                or (world, frame) < previous or world in ended):
            raise ValueError("Invalid combat event order")
        previous = world, frame
        if kind == "end":
            if row["valid"] is not True:
                raise ValueError("Combat probe reported an error")
            ended[world] = frame
            continue
        if world not in windows or kind == "route":
            continue
        unit, start, end, _ = windows[world]
        if not start < frame < end:
            continue
        actor, observed = row["id"], row["unit"]
        if type(actor) is not int or actor <= 0 or type(observed) is not int or not observed:
            raise ValueError("Missing movement identity")
        if identities[world].setdefault(actor, observed) != observed:
            identities[world][actor] = None
        if observed != unit:
            continue
        if (kind not in {"move", "steer", "fixed", "sample", "link", "teleport"}
                or any(type(row[key]) is not bool for key in ("registered", "active", "excluded", "ran", "moving"))
                or not vector(row["before"]) or not vector(row["after"]) or not isinstance(row["layer"], str)
                or type(row["commands"]) is not int or row["commands"] < 0 or row["commands"] and not row["ran"]):
            raise ValueError("Invalid traversal movement evidence")
        rows[world].append(row)
    if ended != ends:
        raise ValueError("Combat trace missing or mismatched worlds")
    return [summarize(world, window, rows[world], identities[world]) for world, window in windows.items()]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check supported Factory traversal by the first controlled PMC in each raid.")
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    incomplete = []
    try:
        log = args.capture.read_bytes().splitlines()
        verify(log, map_id="factory4_day")
        events = [r for r in map(json.loads, log) if r["kind"] in ("world", "world_end")]
        starts = {r["world"]: r["frame"] for r in events if r["kind"] == "world"}
        ends = {r["world"]: r["frame"] for r in events if r["kind"] == "world_end"}
        trace = args.capture.with_suffix(".driver").read_text(encoding="utf-8-sig")
        if not trace.rstrip().endswith("2 Done complete"):
            incomplete.append("driver did not finish")
        windows = {}
        for world, end in ends.items():
            try:
                windows[world] = traversal_window(trace, world, starts[world], end)
                unit, _, traversal_end, _ = windows[world]
                _, first, _, combat_start, combat_end = trial_windows(trace, [world])[world]
                if unit != first or not traversal_end <= combat_start < combat_end < end:
                    raise ValueError(f"Raid {world} traversal and controlled combat markers disagree")
                removed = re.findall(rf" {world} Raid encounter cleanup-verified slot=(\d+)$", trace, re.M)
                if sorted(removed) != ["1", "2"]:
                    raise ValueError(f"Raid {world} missing controlled bot cleanup")
            except ValueError as error:
                incomplete.append(str(error))
        with args.capture.with_suffix(".combat").open(encoding="utf-8-sig") as data:
            reports = check(data, windows, ends)
        for report in reports:
            print(json.dumps(report))
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"INCOMPLETE - {error}\n")
    if any(report["failures"] for report in reports):
        parser.exit(1, "FAIL - observed traversal failures\n")
    incomplete.extend(f"raid {report['world']} {', '.join(report['missing'])}" for report in reports if report["missing"])
    if incomplete:
        parser.exit(2, f"INCOMPLETE - {'; '.join(incomplete)}\n")
    print("PASS - supported Factory traversal in both raids")

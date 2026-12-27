import argparse
import json
import math
import re
from pathlib import Path

from verify import verify


def analyze(rows, marks):
    failures, missing = [], []
    prefix = ["silence", "aim", "lower", "walk", "settle"]
    endings = (["place", "breach", "end"], ["unavailable"], ["place", "unavailable"])
    if (not any(list(marks) == prefix + ending for ending in endings)
            or list(marks.values()) != sorted(set(marks.values()))):
        raise ValueError("Missing or unordered cue markers")
    if any(marks["silence"] <= row["frame"] < marks["aim"] and row["data"]["kind"] in ("sent", "played")
           for row in rows):
        failures.append("Unrequested cue in silent control")
    calibrated = any(r["frame"] < marks["silence"] and r["data"]["kind"] == "sent"
                     and r["data"]["cue"] == "GearSound" and r["data"]["range"] == 1.125 for r in rows)
    for start, stop, cue in (("aim", "lower", "GearSound"), ("walk", "settle", "FootStep"), ("breach", "end", "Door")):
        if start == "breach" and "unavailable" in marks:
            missing.append("Breach unavailable")
            continue
        trial = [row for row in rows if marks[start] <= row["frame"] < marks[stop] and row["data"].get("cue") == cue]
        sources = [row for row in trial if row["data"]["kind"] == "played"]
        sent = [row for row in trial if row["data"]["kind"] == "sent"]
        heard = [r for r in rows if r["data"]["kind"] == "heard" and r["data"]["cue"] == cue]
        if not sources or (cue != "FootStep" and len(sources) != 1):
            missing.append(f"{cue} playback count {len(sources)}")
            continue
        if any(row["data"]["kind"] == "dropped" for row in trial):
            missing.append(f"{cue} dropped by the sound cache")
            continue
        if not sent and not calibrated:
            missing.append(f"{cue} lacks delivery control")
            continue
        if len(sent) != len(sources):
            failures.append(f"{cue} played {len(sources)}, sent {len(sent)}")
            continue
        for source, event in zip(sources, sent):
            expected, actual = source["data"], event["data"]
            if abs(source["time"] - event["time"]) > (0.15 if cue == "FootStep" else 0.02):
                missing.append(f"{cue} timing mismatch")
                continue
            distance = math.dist(expected["position"], actual["position"])
            if (not math.isfinite(distance) or distance > (1 if cue == "FootStep" else 0.05)
                    or not math.isclose(actual["range"], expected["range"], abs_tol=0.001)
                    or not 0 < actual["volume"] < math.inf or ("volume" in expected
                    and not math.isclose(actual["volume"], expected["volume"], abs_tol=0.001))):
                failures.append(f"{cue} wrong position, range or volume at frame {event['frame']}")
            reactions = [h["listener"] for r in heard if r["frame"] >= event["frame"] and r["time"] >= event["time"]
                         and abs((h := r["data"])["created"] - event["time"]) < 0.001
                         and h["range"] == actual["range"] and math.dist(h["position"], actual["position"]) < 0.05]
            if len(reactions) != len(set(reactions)):
                failures.append(f"{cue} repeated reaction by the same listener")
            if not reactions:
                missing.append(f"{cue} listener reaction at frame {event['frame']}")
    return failures, missing


def grenades(rows):
    failures, missing = [], []
    pending, released, collisions = {}, set(), {}
    for row in rows:
        data = row["data"]
        if data["kind"] == "collision":
            collisions.setdefault((data["grenade"], row["frame"]), []).append(data["range"])
    bounces = 0
    denied = False
    for row in rows:
        data = row["data"]
        kind = data["kind"]
        if kind == "throw":
            if data["accepted"] and not data["enabled"]:
                failures.append(f"Disabled throw accepted for bot {data['id']}")
            if not data["enabled"] and not data["accepted"]:
                denied = True
            if data["accepted"] and data["ran"]:
                if data["id"] in pending:
                    missing.append(f"Unresolved throw for bot {data['id']}")
                pending[data["id"]] = True
        elif kind == "release":
            if not data["enabled"]:
                failures.append(f"Disabled grenade released by bot {data['id']}")
            if pending.pop(data["id"], False):
                released.add(data["grenade"])
            else:
                missing.append(f"Release without accepted throw for bot {data['id']}")
        elif kind == "bounce" and data["grenade"] in released:
            bounces += 1
            delay = data["until"] - row["time"]
            if not math.isclose(delay, 0.35, abs_tol=0.001):
                failures.append(f"Frame {row['frame']} grenade timer {delay:.3f}s")
            sent = collisions.get((data["grenade"], row["frame"]))
            if not sent:
                missing.append(f"Frame {row['frame']} collision notification")
            elif sent != [35]:
                failures.append(f"Frame {row['frame']} collision notifications {sent}")
    if pending:
        missing.append(f"Accepted throws without release for bots {sorted(pending)}")
    if not denied:
        missing.append("No denied throw with grenades disabled")
    if not bounces:
        missing.append("No bounce linked to an accepted throw and release")
    return failures, missing


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Review local PMC playback, SAIN delivery and listener evidence.")
    parser.add_argument("capture", type=Path)
    parser.add_argument("--grenades", action="store_true", help="Check grenade releases, bounce timers and SAIN notifications")
    args = parser.parse_args()
    path = args.capture
    failed = incomplete = False
    try:
        log = path.read_bytes().splitlines()
        verify(log, map_id="factory4_day")
        trace = path.with_suffix(".driver").read_text()
        if not trace.rstrip().endswith("2 Done complete"):
            raise ValueError("Driver did not finish")
        events = list(map(json.loads, path.with_suffix(".sounds").read_bytes().splitlines()))
        ends = [(r["world"], r["frame"]) for r in map(json.loads, log) if r["kind"] == "world_end"]
        if [(e["world"], e["frame"]) for e in events if e["data"]["kind"] == "end"
                and e["data"]["valid"] is True] != ends:
            raise ValueError("Missing or failed sound probe")
        for world, _ in ends:
            rows = [e for e in events if e["world"] == world]
            if args.grenades:
                failures, missing = grenades(rows)
                failed |= bool(failures)
                incomplete |= bool(missing)
                print(f"Raid {world} failures={failures} missing={missing}")
                continue
            pairs = re.findall(rf" {world} Raid sound (\w+) frame=(\d+)", trace)
            if len(pairs) != len(dict(pairs)):
                raise ValueError("Repeated cue markers")
            failures, missing = analyze(rows, {k: int(v) for k, v in pairs})
            failed |= bool(failures)
            incomplete |= bool(missing)
            print(f"Raid {world} failures={failures} missing={missing}")
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"INCOMPLETE - {error}\n")
    raise SystemExit(1 if failed else 2 if incomplete else 0)

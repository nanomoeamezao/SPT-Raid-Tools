import argparse
import json
import sys
from pathlib import Path


def verify(lines):
    instances = set()
    reports = []
    first_map = None
    world = 0
    phase = "startup"
    last_frame = -1
    for number, line in enumerate(lines, 1):
        try:
            event = json.loads(line)
            kind, frame, data = event["kind"], event["frame"], event["data"]
            if type(frame) is not int or frame < last_frame:
                raise ValueError("invalid or decreasing frame number")
            last_frame = frame
            if event["world"] != world + (kind == "world"):
                raise ValueError("stale or skipped world number")
            if kind == "loaded" and phase == "startup":
                phase = "waiting for menu"
            elif kind == "menu" and phase in ("waiting for menu", "menu"):
                phase = "menu"
            elif kind == "world" and phase == "menu":
                instance = data["instance"]
                if type(instance) is not int or not instance or instance in instances:
                    raise ValueError("missing or repeated Unity world instance")
                instances.add(instance)
                world += 1
                phase = "raid"
                location = None
                bots = {}
                roles = set()
                samples = 0
                last_sample = -1
                totals = dict.fromkeys(("updates", "worldTicks", "hookTicks", "controllerTicks"), 0)
            elif phase != "raid" or kind in ("hook_error", "error"):
                raise ValueError(f"unexpected {kind} during {phase} ({data})")
            elif kind == "map":
                if location or data["map"].lower() not in ("factory4_day", "factory4_night", "interchange"):
                    raise ValueError(f"expected one Factory or Interchange map, got {data['map']}")
                location = data["map"]
                if first_map and location.lower() != first_map:
                    raise ValueError(f"map changed from {first_map} to {location}")
                first_map = location.lower()
            elif kind == "bot":
                bots[data["id"]] = data["state"]
                if data["state"] == "Active":
                    roles.add(data["role"])
            elif kind == "left":
                del bots[data["id"]]
            elif kind == "ticks":
                if frame <= last_sample:
                    raise ValueError("duplicate tick sample")
                last_sample = frame
                if data["active"] and data["active"] != sum(s == "Active" for s in bots.values()):
                    raise ValueError("active count disagrees with observed bots")
                if data["status"] == "Started" and data["player"] is True and data["active"] > 0:
                    for counter in totals:
                        totals[counter] += data[counter]
                    if all(data[counter] > 0 for counter in totals):
                        samples += 1
            elif kind == "world_end":
                if data["tracked"] != len(bots):
                    raise ValueError(f"world {world} has an inconsistent final roster")
                signals = ["OnDispose"]
                if "disposeHook" in data or "disposeEvent" in data:
                    signals = [name for key, name in (("disposeEvent", "OnDispose"), ("disposeHook", "Dispose()"))
                               if data[key] is True]
                if data["disposed"] is not True or not signals:
                    raise ValueError(f"world {world} disappeared without a recorded disposal signal")
                if not location or not roles or samples < 2:
                    raise ValueError(f"world {world} has insufficient evidence, map={location}, "
                                     f"active roles={sorted(roles)}, complete samples={samples}, totals={totals}")
                reports.append(f"World {world} on {location}, {samples} complete samples, "
                               f"active roles {', '.join(sorted(roles))}, teardown via {' and '.join(signals)}, {totals}")
                phase = "waiting for menu"
            else:
                raise ValueError(f"unexpected {kind} in raid")
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(f"line {number}, {error}") from error
    if phase != "menu" or len(reports) != 2:
        raise ValueError(f"need two completed raids on the same map and menu return, got {len(reports)}, {phase}")
    return reports


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check two Factory or Interchange raids in one client session.")
    parser.add_argument("log", nargs="?", type=Path, help="Defaults to the latest capture in the current directory.")
    path = parser.parse_args().log
    if path is None:
        path = max(Path.cwd().glob("*.jsonl"), default=None)
    if path is None:
        sys.exit("No Raid Observer capture found.")
    print(path)
    try:
        with path.open(encoding="utf-8-sig") as log:
            print(*verify(log), sep="\n")
    except (OSError, ValueError) as error:
        sys.exit(f"INCOMPLETE - {error}")
    print("PASS - two raids with active bots, repeated ticks, disposal and menu return.")

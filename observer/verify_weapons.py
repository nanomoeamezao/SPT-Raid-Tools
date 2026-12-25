import json
import sys
from pathlib import Path

from verify import verify


def report(path):
    capture = path.read_bytes().splitlines()
    verify(capture)
    events = list(map(json.loads, capture))
    data = path.with_suffix(".weapons")
    if not data.exists():
        data = path.with_suffix(".sain")
    worlds = list(map(json.loads, data.read_bytes().splitlines()))
    if [r["world"] for r in worlds] != [1, 2]:
        raise ValueError("two weapon reports required")
    for row in worlds:
        world = row["world"]
        raid = [r for r in events if r["world"] == world]
        roster = {r["data"]["id"]: r["data"]["role"] for r in raid
                  if r["kind"] == "bot" and r["data"]["state"] == "Active"}
        bots = row["bots"]
        if (row["frame"] != next(r["frame"] for r in raid if r["kind"] == "world_end")
                or len(roster) != len(bots) or {b["Id"]: b["Role"] for b in bots} != roster):
            raise ValueError(f"world {world} has a different roster or disposal frame")
        if row["unassignedErrors"]:
            raise ValueError(f"world {world} has unattributed errors")
        print(f"Raid {world}, {len(bots)} bots")
        for bot in bots:
            timeline = bot["Animation"]
            if ([f"{e['frame']} {e['action']}" for e in timeline] != bot["MagazineEvents"]
                    or sum(e["action"] == "error" for e in timeline) != bot["UtilityErrors"].count("CheckMagazine")):
                raise ValueError(f"world {world} incomplete animation data")
            steps = [e for e in timeline if e["action"] != "sain"]
            if steps or bot["Role"] == "gifter":
                print(bot["Id"], bot["Role"], *(f"{e['frame']} {e['action']} invisible={e['invisible']} "
                      f"camera={e['camera']} arms={e['arms']} update={e['update']}" for e in steps))


if __name__ == "__main__":
    for name in sys.argv[1:]:
        report(Path(name))

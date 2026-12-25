import re
import sys
from datetime import datetime
from pathlib import Path


def verify_encounters(trace):
    raids = {"1": [], "2": []}
    for line in trace.splitlines():
        stamp, world, phase, action = line.split(" ", 3)
        if phase == "Raid" and action.startswith("encounter "):
            raids[world].append((datetime.fromisoformat(stamp), action[10:]))
    if not trace.rstrip().endswith("2 Done complete"):
        raise ValueError("driver did not finish")
    for world, rows in raids.items():
        outcome = rows[-1][1] if rows else "missing trial"
        if outcome != "outcome pass paired-acquisition-and-bullet-hit":
            raise ValueError(f"raid {world} {outcome}")
        actions = [action for stamp, action in rows]
        if len(actions) not in (10, 11) or any(t > u for (t, _), (u, _) in zip(rows, rows[1:])):
            raise ValueError(f"raid {world} incomplete or unordered evidence")
        sides = {"pmcBEAR": "Bear", "pmcUSEC": "Usec", "assault": "Savage"}
        actors = set()
        for index in (0, 1):
            match = re.fullmatch(f"spawn-request slot={index+1} role=(pmcBEAR|pmcUSEC|assault)", actions[index * 2])
            if not match or match[1] in actors or actions[index * 2 + 1] != (
                    f"spawn-verified slot={index+1} role={match[1]} side={sides[match[1]]}"):
                raise ValueError(f"raid {world} unverified role")
            actors.add(match[1])
        if (not actions[4].startswith("placement-verified slot1=(")
                or not set(actions[5:-4]) <= {"acquired slot=1", "acquired slot=2"}
                or actions[-4] != "observed pass paired-acquisition-and-bullet-hit acquisition=True paired-hit=True"
                or set(actions[-3:-1]) != {"cleanup-verified slot=1", "cleanup-verified slot=2"}):
            raise ValueError(f"raid {world} incomplete placement, combat or cleanup")
        elapsed = (rows[5][0] - rows[4][0]).total_seconds()
        yield f"Raid {world} first paired goal observed {elapsed:.3f}s after placement check, hit and cleanup verified"


if __name__ == "__main__":
    try:
        print(*verify_encounters(Path(sys.argv[1]).read_text()), sep="\n")
    except (ValueError, KeyError) as error:
        sys.exit(f"INCOMPLETE - {error}")

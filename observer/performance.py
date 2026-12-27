import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

from verify import verify


@dataclass
class RaidTiming:
    world: int
    counts: list = field(default_factory=list)
    memory: list = field(default_factory=list)
    frames: dict = field(default_factory=dict)
    active_frames: list = field(default_factory=list)
    deaths: list = field(default_factory=list)


def timings(lines):
    lines = list(lines)
    verify(lines)
    previous_menu = None
    raid = None
    for line in lines:
        event = json.loads(line)
        data, kind, frame = event["data"], event["kind"], event["frame"]
        if kind == "loaded":
            data = data if isinstance(data, dict) else {}
            extended = type(data.get("timingVersion")) is int and data["timingVersion"] == 2
            death_hook = extended and data.get("deathHook") is True
        elif kind == "world":
            raid = RaidTiming(event["world"])
            previous, previous_active = None, False
        elif kind == "bot_death":
            if not death_hook:
                raise ValueError(f"bot death without a confirmed timing hook at frame {frame}")
            raid.deaths.append(frame)
        elif kind == "ticks":
            active = data["active"] > 0
            measuring = (data["player"] is True and data["status"] == "Started"
                         and (active or (extended and previous is not None)))
            batch, mib = data.get("frameMs"), data.get("privateMiB")
            if not measuring:
                if extended and (batch is not None or mib is not None):
                    raise ValueError(f"Unexpected timing data at frame {frame}")
                previous, previous_active = None, False
                continue
            expected = 0 if previous is None else frame - previous
            if (not isinstance(batch, list) or len(batch) != expected
                    or not all(type(ms) in (float, int) and 0 < ms < 60000 for ms in batch)
                    or not valid_memory(mib)):
                raise ValueError(f"Missing or invalid timing data at frame {frame}")
            start = frame - expected + 1
            raid.frames.update(enumerate(batch, start))
            if active:
                raid.counts.append(data["active"])
                raid.memory.append(mib)
                if previous_active:
                    raid.active_frames.extend(range(start, frame + 1))
            previous, previous_active = frame, active
        elif kind == "menu":
            mib = data.get("privateMiB") if isinstance(data, dict) else None
            if raid is not None:
                yield raid, death_hook, previous_menu, mib
                raid = None
            previous_menu = mib


def valid_memory(mib):
    return type(mib) is int and mib > 0


def frame_stats(samples):
    samples = sorted(samples)
    count = len(samples)
    if not count:
        return 0, "-", "-", "-"
    return count, *(samples[math.ceil(p * count / 100) - 1] for p in (50, 95, 99))


def report(lines):
    for raid, _, _, _ in timings(lines):
        if not raid.active_frames:
            raise ValueError("No complete active intervals")
        yield (raid.world, min(raid.counts), max(raid.counts),
               *frame_stats(raid.frames[frame] for frame in raid.active_frames),
               raid.memory[0], max(raid.memory), raid.memory[-1])


def compare(lines):
    for raid, death_hook, before, after in timings(lines):
        covered = 0
        excluded, death_frames = set(), set()
        for frame in raid.deaths:
            window = set(range(frame - 2, frame + 6))
            excluded.update(window)
            if window <= raid.frames.keys():
                covered += 1
                death_frames.update(window)
        baseline = frame_stats(raid.frames[frame] for frame in raid.active_frames if frame not in excluded)
        measured = frame_stats(raid.frames[frame] for frame in death_frames)
        incomplete = []
        if not death_hook:
            incomplete.append("bot death timing hook unavailable")
        elif not raid.deaths:
            incomplete.append("no confirmed bot deaths")
        elif covered != len(raid.deaths):
            incomplete.append(f"{len(raid.deaths) - covered} of {len(raid.deaths)} confirmed bot death windows incomplete")
        if not baseline[0]:
            incomplete.append("no complete active baseline frames")
        if not valid_memory(before) or not valid_memory(after):
            incomplete.append("missing or invalid menu private memory")
        before = before if valid_memory(before) else "-"
        after = after if valid_memory(after) else "-"
        delta = after - before if isinstance(before, int) and isinstance(after, int) else "-"
        yield (raid.world, *baseline, len(raid.deaths), covered, *measured, before, after, delta), incomplete


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Report frame times and process private memory from Raid Observer captures.")
    parser.add_argument("--comparison", action="store_true", help="Require confirmed bot deaths and ready-menu memory.")
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()
    if args.comparison:
        print("capture raid activeFrames activeP50ms activeP95ms activeP99ms deaths coveredDeaths "
              "deathFrames deathP50ms deathP95ms deathP99ms menuBeforeMiB menuAfterMiB menuDeltaMiB")
    else:
        print("capture raid botsMin botsMax frames p50ms p95ms p99ms startMiB peakMiB endMiB")
    failed = False
    for path in args.paths:
        try:
            with path.open(encoding="utf-8-sig") as log:
                rows = compare(log) if args.comparison else ((row, ()) for row in report(log))
                for row, incomplete in rows:
                    print(path.stem, *row)
                    if incomplete:
                        failed = True
                        print(f"INCOMPLETE - {path.stem} world {row[0]}: {', '.join(incomplete)}", file=sys.stderr)
        except (OSError, ValueError) as error:
            failed = True
            print(f"INCOMPLETE - {path.stem}: {error}", file=sys.stderr)
    sys.exit(int(failed))

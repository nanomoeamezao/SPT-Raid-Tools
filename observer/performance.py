import json
import math
import sys
from pathlib import Path

from verify import verify


def report(lines):
    verify(lines)
    for line in lines:
        event = json.loads(line)
        data = event["data"]
        if event["kind"] == "world":
            frames, memory, counts = [], [], []
            previous = None
        elif event["kind"] == "ticks":
            if not (data["active"] and data["player"] and data["status"] == "Started"):
                previous = None
                continue
            batch, mib = data.get("frameMs"), data.get("privateMiB")
            expected = 0 if previous is None else event["frame"] - previous
            if (not isinstance(batch, list) or len(batch) != expected
                    or not all(type(ms) in (float, int) and 0 < ms < 60000 for ms in batch)
                    or type(mib) is not int or mib <= 0):
                raise ValueError(f"Missing or invalid timing data at frame {event['frame']}")
            frames.extend(batch)
            counts.append(data["active"])
            memory.append(mib)
            previous = event["frame"]
        elif event["kind"] == "world_end":
            if not frames:
                raise ValueError("No complete active intervals")
            frames.sort()
            yield (event["world"], min(counts), max(counts), len(frames),
                   *(frames[math.ceil(p * len(frames) / 100) - 1] for p in (50, 95, 99)),
                   memory[0], max(memory), memory[-1])


if __name__ == "__main__":
    print("capture raid botsMin botsMax frames p50ms p95ms p99ms startMiB peakMiB endMiB")
    for path in map(Path, sys.argv[1:]):
        for row in report(path.read_bytes().splitlines()):
            print(path.stem, *row)

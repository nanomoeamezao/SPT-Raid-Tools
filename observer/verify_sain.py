import argparse
import json
import sys
from pathlib import Path

from verify import verify


def check_hearing(result):
    world = result["world"]
    bots = result["bots"]
    scavs = [b for b in bots if b["Excluded"] and b["Role"] == "assault"]
    pmcs = [b for b in bots if b["Role"] in ("pmcUSEC", "pmcBEAR")]
    if result.get("vanillaScavs") is not True or not scavs or not pmcs or any(b["Excluded"] for b in pmcs):
        raise ValueError(f"world {world} needs vanilla Scavs and SAIN PMCs")
    for role, group in (("Scav", scavs), ("PMC", pmcs)):
        if not any(bot["Weak"]["Received"] and bot["Loud"]["Received"] for bot in group):
            raise ValueError(f"world {world} lacks paired {role} inputs")
    for bot in bots:
        for key in ("Weak", "Loud"):
            cue = bot[key]
            if (any(type(cue[k]) is not int or cue[k] not in (0, 1)
                    for k in ("Received", "Vanilla", "Heard", "Sain")) or
                    cue["Heard"] > cue["Vanilla"] or cue["Sain"] > cue["Received"] or
                    (bot["Excluded"] and (cue["Sain"] or cue["Vanilla"] != cue["Received"])) or
                    (not bot["Excluded"] and (cue["Vanilla"] or cue["Heard"])) or
                    (key == "Weak" and (cue["Heard"] or cue["Sain"]))):
                raise ValueError(f"world {world} bot {bot['Id']} unexpected {key} sound processing: {cue}")
    vanilla = sum(b["Loud"]["Vanilla"] for b in scavs)
    heard = sum(b["Loud"]["Heard"] for b in scavs)
    sain = sum(b["Loud"]["Sain"] for b in pmcs)
    if not vanilla or not heard or not sain:
        raise ValueError(f"world {world} insufficient loud reactions: vanilla inputs={vanilla}, Scavs={heard}, PMCs={sain}")
    return f"World {world}: {heard} vanilla Scav and {sain} SAIN PMC reactions to the loud cue"


def check_magazine(result):
    world, bots = result["world"], result["bots"]
    if result["unassignedErrors"] or any(b["UtilityErrors"] for b in bots):
        raise ValueError(f"world {world} has a utility error")
    gifters = [b for b in bots if b["Role"] == "gifter" and not b["Excluded"]]
    if not gifters:
        raise ValueError(f"world {world} needs a SAIN gifter")
    for bot in gifters:
        events = [entry.split() for entry in bot["MagazineEvents"]]
        steps = [(int(frame), action) for frame, action in events if action not in ("start", "sain")]
        if ([action for _, action in steps] != ["controller", "event"] or
                not 0 < steps[0][0] <= steps[1][0] <= result["frame"]):
            raise ValueError(f"world {world} incomplete gifter magazine sequence: {steps}")
    return f"World {world}: gifter received the EFT magazine animation event"


def check(capture, probe, hearing=False, magazine=False, personalities=False, *, raids=2, map_id=None, orbit=False):
    personalities = personalities or orbit
    verify(capture, raids=raids, map_id=map_id)
    active = {world: {} for world in range(1, raids + 1)}
    ends = {}
    for row in map(json.loads, capture):
        data, world = row["data"], row["world"]
        if row["kind"] == "bot" and data["state"] == "Active":
            active[world][data["id"]] = data["role"]
        if row["kind"] == "world_end":
            ends[world] = row["frame"]
    results = list(map(json.loads, probe))
    if [r["world"] for r in results] != list(active):
        raise ValueError(f"expected {raids} ordered probe reports")
    reports = []
    for result in results:
        world = result["world"]
        bots = result["bots"]
        if result["frame"] != ends[world] or len(bots) != len(active[world]) or {
            b["Id"]: b["Role"] for b in bots
        } != active[world]:
            raise ValueError(f"world {world} probe does not cover the observed active roster")
        if result["defaults"] != 6 or result["preset"] != "Default" or result["socket"] is not True:
            raise ValueError(f"world {world} needs six defaults, default preset and connected preset socket")
        enabled = [b for b in bots if not b["Excluded"]]
        if not enabled:
            raise ValueError(f"world {world} has no SAIN bots")
        for bot in bots:
            expected = 0 if bot["Excluded"] else 1
            ticks = bot["Updates"]
            if (bot["Samples"] < 2 or bot["Mismatches"] or bot["Adds"] != expected or
                    bot["Disposals"] != expected or (ticks < 2 if expected else ticks != 0)):
                raise ValueError(f"world {world} bot lifecycle failed: {bot}")
            if personalities:
                choice = bot.get("Personality")
                valid = isinstance(choice, str) and choice not in ("", "None")
                if bot["Excluded"]:
                    valid = "Personality" in bot and choice is None
                if (not valid or bot.get("PersonalitySamples") != expected * bot["Samples"] or
                        bot.get("PersonalityChanges") != 0 or bot.get("PersonalityMismatches") != 0):
                    raise ValueError(f"world {world} bot {bot['Id']} has missing or inconsistent personality evidence")
        if personalities:
            reports.append(f"World {world}: {len(enabled)} stable SAIN personalities with current preset settings")
        if orbit:
            pmcs = [b for b in enabled if b["Role"] in ("pmcUSEC", "pmcBEAR")]
            observed = [b for b in pmcs if b.get("OrbitChoices")]
            for bot in observed:
                if bot["OrbitChoices"] != [bot["Personality"]]:
                    raise ValueError(f"world {world} bot {bot['Id']} ORBIT mismatch, "
                                     f"read {bot['OrbitChoices']}, expected {bot['Personality']}")
            if not pmcs or len(observed) != len(pmcs):
                raise ValueError(f"world {world} ORBIT coverage {len(observed)}/{len(pmcs)} SAIN PMCs")
            reports.append(f"World {world}: ORBIT read matching personalities for {len(pmcs)} PMCs")
        retained = {k: result[k] for k in ("dictionary", "activeSet", "groups") if result[k] != 0}
        if not result["worldReleased"] or retained:
            raise ValueError(f"world {world} teardown incomplete: {retained}")
        if hearing:
            reports.append(check_hearing(result))
        if magazine:
            reports.append(check_magazine(result))
        if "unassignedErrors" in result:
            if any("TransformMuzzles" in b or "TransformFallbacks" in b for b in bots):
                if (any(type(b.get("TransformMuzzles")) is not int or b["TransformMuzzles"] < 0
                        or type(b.get("TransformFallbacks")) is not int or b["TransformFallbacks"] for b in bots)
                        or not any(b["TransformMuzzles"] for b in enabled)):
                    raise ValueError(f"world {world} invalid firearm tracking at transform update")
            muzzles = sum(b["LiveMuzzles"] for b in enabled)
            if not muzzles or any(b["ManagedFirearms"] != b["NativeFirearms"] or b["RootFallbacks"]
                                  or not 0 <= b["LiveMuzzles"] <= b["NativeFirearms"] <= b["Samples"] for b in bots):
                raise ValueError(f"world {world} firearm tracking failed or has no usable muzzle samples")
            errors = result["unassignedErrors"] + sum(len(b["UtilityErrors"]) for b in bots)
            reports.append(f"World {world}: muzzle samples={muzzles}, utility errors={errors}")
        if any("SoundCallbacks" in bot for bot in bots):
            callbacks = sum(b["SoundCallbacks"] for b in enabled)
            processed = sum(b["VanillaSounds"] for b in enabled)
            timing = ""
            if all("AfterRemoval" in b and "BeforeActivation" in b for b in enabled):
                if any(not (0 <= b["BeforeActivation"] <= b["BeforeActivation"] + b["AfterRemoval"]
                            <= b["VanillaSounds"]) for b in enabled):
                    raise ValueError(f"world {world} impossible hearing timing counts")
                late = sum(b["AfterRemoval"] for b in enabled)
                early = sum(b["BeforeActivation"] for b in enabled)
                timing = f" ({early} before activation, {processed-early-late} during, {late} after removal)"
            direct = result.get("directHearing") is True
            inputs = sum(b["SainInputs"] for b in enabled) if direct else callbacks
            if not inputs or processed or (direct and (callbacks or any(b["SainInputs"] for b in bots if b["Excluded"]))):
                raise ValueError(f"world {world} SAIN hearing isolation failed: {inputs} inputs, {callbacks} EFT callbacks, {processed} vanilla{timing}")
            reports.append(f"World {world}: {inputs} {'direct inputs' if direct else 'callbacks'} to SAIN bots, {processed} vanilla inner calls, "
                           f"{sum(b['SainSounds'] for b in enabled)} SAIN reactions")
        reports.append(f"World {world}: {len(enabled)} SAIN, {len(bots)-len(enabled)} vanilla, "
                       f"{sum(b['Updates'] for b in enabled)} SAIN updates, clean disposal")
    return reports


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check paired observer and SAIN probe logs.")
    parser.add_argument("capture", type=Path)
    parser.add_argument("--hearing", action="store_true")
    parser.add_argument("--magazine", action="store_true")
    parser.add_argument("--personalities", action="store_true", help="Require stable choices and matching preset settings")
    parser.add_argument("--orbit", action="store_true", help="Also require matching ORBIT reads for each SAIN PMC")
    parser.add_argument("--raids", type=int, default=2)
    parser.add_argument("--map", help="Require this location ID instead of Factory or Interchange.")
    args = parser.parse_args()
    path = args.capture
    try:
        print(*check(path.read_bytes().splitlines(), path.with_suffix(".sain").read_bytes().splitlines(),
                     hearing=args.hearing, magazine=args.magazine, personalities=args.personalities,
                     raids=args.raids, map_id=args.map, orbit=args.orbit), sep="\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"INCOMPLETE - {error}")

"""Check archived or newly collected Auto Battle acceptance traces."""

import argparse
from datetime import datetime
import json
from pathlib import Path


CAPTURES = Path(__file__).resolve().parents[1] / "research/screenshots/auto-combat"
AUTO_SWITCH = 11214
ATTACK = 12890
LIVE_CASES = {
    "with_target": frozenset({"target", "skill"}),
    "without_target": frozenset({"skill"}),
    "without_skill": frozenset({"target"}),
}
QUIET_SECONDS = 33


def load_trace(path):
    """Read archived rows in recorded order and require valid timestamps.

    Args:
        path: Path to the saved JSONL capture.

    Returns:
        Event dictionaries with parsed timestamps.
    """
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("time"), str):
            raise ValueError(f"{path.name}: expected an event with a timestamp")
        if "fields" in row and not isinstance(row["fields"], dict):
            raise ValueError(f"{path.name}: expected an object for recorded fields")
        row["time"] = datetime.fromisoformat(row["time"])
    if any(row["time"].utcoffset() is None for row in rows):
        raise ValueError(f"{path.name}: expected timezone offsets")
    if any(previous["time"] > current["time"] for previous, current in zip(rows, rows[1:])):
        raise ValueError(f"{path.name}: events are out of timestamp order")
    return rows


def switch_rows(rows, repetitions, label):
    """Find complete on/off pairs, preserving their recorded row positions.

    Args:
        rows: Parsed capture in recording order.
        repetitions: Expected number of on/off pairs.
        label: Capture name for diagnostics.

    Returns:
        Indices of the on/off rows in recording order.
    """
    indices = [index for index, row in enumerate(rows) if row.get("packet") == AUTO_SWITCH]
    expected = [{"1": 1, "2": 1}, {"1": 0, "2": 0}] * repetitions
    if [rows[index].get("fields") for index in indices] != expected:
        raise ValueError(f"{label}: expected {repetitions} complete Auto on/off pairs")
    if any(rows[start]["time"] >= rows[stop]["time"] for start, stop in zip(indices[::2], indices[1::2])):
        raise ValueError(f"{label}: expected a positive interval for each on/off pair")
    return indices


def check_target(rows):
    """Verify the recorded attack count and stop boundary for the target case.

    Args:
        rows: Parsed capture with a target and a recorded observation end.

    Returns:
        Attack count, same-timestamp residual count and quiet interval.
    """
    start, stop = switch_rows(rows, 1, "Target trace")
    fixtures = [row for row in rows[:start] if row.get("event") == "lab_autobattle_fixture"]
    if len(fixtures) != 1 or not fixtures[0].get("target") or not fixtures[0].get("skill"):
        raise ValueError("Target trace: expected one target and skill setup before enabling Auto")
    target = fixtures[0]["target"]
    attacks = [index for index, row in enumerate(rows) if row.get("packet") == ATTACK]
    if any(rows[index]["fields"].get("2") != target for index in attacks):
        raise ValueError("Target trace: attack did not address the recorded target")
    active = [index for index in attacks if start < index < stop]
    if len(attacks) != 24 or len(active) != 23:
        raise ValueError("Target trace: expected 23 active attacks and one final boundary row")
    if attacks[-1] <= stop or rows[attacks[-1]]["time"] != rows[stop]["time"]:
        raise ValueError("Target trace: final attack must follow the stop row at the same timestamp")
    if rows[-1].get("event") != "lab_trace_observation_end":
        raise ValueError("Target trace: missing recorded observation end")
    quiet = (rows[-1]["time"] - rows[stop]["time"]).total_seconds()
    if quiet < 33:
        raise ValueError("Target trace: recorded less than 33 seconds after the stop row")
    return {"attack_requests": len(attacks), "at_stop_timestamp": 1, "quiet_after_stop_seconds": quiet}


def check_controls(rows):
    """Verify the recorded no-target and no-skill controls through their stops.

    Args:
        rows: Parsed capture containing the two control cases in sequence.

    Returns:
        Recorded attack counts and active durations by control case.
    """
    first_on, first_off, second_on, second_off = switch_rows(rows, 2, "Control trace")
    initial = [row for row in rows[:first_on] if row.get("direction") == "GC"]
    setup = [row for row in rows[first_off + 1:second_on] if row.get("direction") == "GC"]
    if len(initial) != 1 or initial[0].get("packet") != 11754 or not initial[0].get("fields"):
        raise ValueError("Control trace: expected a skill and no logged target in the first setup")
    if [row.get("packet") for row in setup] != [11754, 10870] or setup[0].get("fields") != {}:
        raise ValueError("Control trace: expected the empty skill list and target in the second setup")
    if any(row.get("direction") == "CG" and row.get("packet") in (10748, ATTACK, 13032) for row in rows):
        raise ValueError("Control trace: unexpected target, attack or movement request")
    return {
        label: {"attack_requests": 0, "active_seconds": (rows[stop]["time"] - rows[start]["time"]).total_seconds()}
        for label, start, stop in (("without_target", first_on, first_off), ("without_skill", second_on, second_off))
    }


def check_live_case(rows, case):
    """Verify one new run from its fixture, complete switch pair, and quiet window.

    Use recorded row order for the stop boundary even if two rows share a
    timestamp. The positive case can issue any number of in-window requests.

    Args:
        rows: Parsed capture with a synthetic setup and explicit observation end.
        case: Name of the positive case or one of the two controls.

    Returns:
        Request count, active duration, and observed duration after Stop.

    Raises:
        ValueError: The setup, requests, or observation interval do not match the case.
    """
    switches = [index for index, row in enumerate(rows) if row.get("event") == "game_auto_probe_state"]
    if len(switches) != 2 or rows[switches[0]].get("active") is not True or rows[switches[1]].get("active") is not False:
        raise ValueError(f"{case}: expected one complete Auto on/off pair")
    start, stop = switches
    if rows[start]["time"] >= rows[stop]["time"]:
        raise ValueError(f"{case}: expected a positive interval for Auto")
    setups = [index for index, row in enumerate(rows) if row.get("event") == "lab_autobattle_fixture"]
    if len(setups) != 1 or setups[0] >= start:
        raise ValueError(f"{case}: expected one fixture before enabling Auto")
    fixture = rows[setups[0]]
    for field in ("target", "skill"):
        value = fixture.get(field)
        if field in LIVE_CASES[case]:
            if type(value) is not int or value <= 0:
                raise ValueError(f"{case}: expected a positive fixture {field}")
        elif value is not None:
            raise ValueError(f"{case}: fixture must not specify {field}")

    attacks = [index for index, row in enumerate(rows) if row.get("event") == "game_auto_probe_attack_attempt"]
    if any(not start < index < stop for index in attacks):
        raise ValueError(f"{case}: attack request outside the Auto interval")
    if case == "with_target":
        if not attacks or any(rows[index].get("target_id") != fixture["target"] for index in attacks):
            raise ValueError(f"{case}: expected attack requests for the recorded target")
    elif attacks:
        raise ValueError(f"{case}: expected no attack requests")

    if rows[-1].get("event") != "lab_trace_observation_end":
        raise ValueError(f"{case}: missing recorded observation end")
    quiet = (rows[-1]["time"] - rows[stop]["time"]).total_seconds()
    if quiet < QUIET_SECONDS:
        raise ValueError(f"{case}: recorded less than {QUIET_SECONDS} seconds after Stop")
    return {"attack_requests": len(attacks), "active_seconds": (rows[stop]["time"] - rows[start]["time"]).total_seconds(),
            "quiet_after_stop_seconds": quiet}


def main():
    """Print the verified summary or exit with a diagnostic."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-target", type=Path, default=CAPTURES / "level-7-trace.jsonl")
    parser.add_argument("--controls", type=Path, default=CAPTURES / "5582-controls.jsonl")
    parser.add_argument("--live", type=Path, metavar="RUN_DIRECTORY",
                        help="directory with new with_target, without_target, and without_skill JSONL captures")
    args = parser.parse_args()
    try:
        if args.live is not None:
            result = {case: check_live_case(load_trace(args.live / f"{case}.jsonl"), case) for case in LIVE_CASES}
        else:
            result = {"with_target": check_target(load_trace(args.with_target))}
            result.update(check_controls(load_trace(args.controls)))
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

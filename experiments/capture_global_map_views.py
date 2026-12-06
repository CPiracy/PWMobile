#!/usr/bin/env python3
"""Capture map entries, movement, and camera views in an isolated Global APK."""

import argparse
from functools import partial
import json
from math import isclose
from pathlib import Path
from time import monotonic, sleep

from capture_android_frame import adb, adb_command, add_device_arguments, image, read_device, read_gles
from check_lab_space import require_free_space


def events_since(log, start, end=None):
    if end is not None and end < start:
        raise ValueError("Invalid server log range")
    with log.open("rb") as stream:
        stream.seek(start)
        lines = stream if end is None else stream.read(end - start).splitlines(keepends=True)
        return [json.loads(line) for line in lines if line.startswith(b"{") and line.endswith((b"}\n", b"}\r\n"))]

class PointDeclined(ValueError):
    pass


def place(args, destination, point=None):
    start = args.server_log.stat().st_size
    pending = args.request.with_suffix(args.request.suffix + ".next")
    request = {"account_id": args.account, "role_id": args.role, "scene_class": destination}
    if point is not None:
        request["position"] = point
    with pending.open("x", encoding="utf-8") as file:
        json.dump(request, file)
    pending.replace(args.request)
    wait_for_arrival(args, destination, start, point)
    return start


def wait_for_arrival(args, destination, start, point):
    deadline = monotonic() + args.ack_timeout
    while monotonic() < deadline:
        assigned = False
        for event in events_since(args.server_log, start):
            if event.get("role_id") != args.role:
                continue
            kind = event["event"]
            if point is None and kind == "map_test_result" and event.get("destination") == destination:
                if not event["transferred"]:
                    raise ValueError(f"Server declined the transfer to scene {destination}")
            if event.get("scene") != destination:
                continue
            if point is not None and kind == "map_test_point":
                if event["position"] is None:
                    raise PointDeclined(f"Scene {destination} declined point {point}")
                return
            if point is None:
                if kind == "game_scene_acknowledged" and assigned:
                    return
                assigned |= kind == "game_scene_assigned"
        sleep(0.5)
    if point is not None:
        raise TimeoutError(f"No placement result for point {point} in scene {destination}")
    raise TimeoutError(f"No scene acknowledgement for {destination}")


def copy_exit_result(events, role, source, destination, expected_position):
    route = (event for event in events if event.get("role_id") == role and event["event"] in {
        "game_scene_transition", "game_scene_assigned", "game_scene_acknowledged",
    })
    transition = next((event for event in route if event["event"] == "game_scene_transition"), None)
    if transition is None:
        return None
    if (transition["source"], transition["destination"]) != (source, destination):
        raise ValueError(f"Expected exit {source} → {destination}, got {transition['source']} → {transition['destination']}")
    assignment = next(route, None)
    if assignment is None:
        return None
    if assignment["event"] != "game_scene_assigned" or assignment["scene"] != destination:
        raise ValueError(f"The server did not assign exit scene {destination}")
    position = assignment["position"]
    if len(position) != 3 or position != transition["position"] or not all(
        isclose(actual, expected, rel_tol=0, abs_tol=0.005) for actual, expected in zip(position, expected_position)
    ):
        raise ValueError(f"Unexpected exit position for scene {destination}: {position}")
    acknowledgement = next(route, None)
    if acknowledgement is None:
        return None
    if acknowledgement["event"] != "game_scene_acknowledged" or acknowledgement["scene"] != destination:
        raise ValueError(f"APK did not acknowledge the assigned exit scene {destination}")
    return {"source": source, "destination": destination, "position": position,
            "instance": assignment["instance"], "acknowledged": True}


def leave_copy_scene(args, command, source, point):
    start = args.server_log.stat().st_size
    adb(command, "shell", "input", "tap", *point(796, 90))
    sleep(2)
    image(command, args.out / f"{source}-exit-confirm.png", gles=args.gles, device=args.device)
    adb(command, "shell", "input", "tap", *point(551, 360))
    deadline = monotonic() + args.ack_timeout
    while monotonic() < deadline:
        result = copy_exit_result(events_since(args.server_log, start), args.role, source,
                                  args.expect_exit_to, args.expect_exit_position)
        if result is not None:
            sleep(args.settle_seconds)
            image(command, args.out / f"{source}-exit-target.png", gles=args.gles, device=args.device)
            return result
        sleep(0.5)
    raise TimeoutError(f"APK did not acknowledge the exit from {source} to {args.expect_exit_to}")


def capture(args, command, destination, *, point=None, label=None, observe_entry=False):
    if observe_entry:
        start = args.server_log.stat().st_size
        print(f"Waiting for role {args.role} to enter scene {destination}", flush=True)
        wait_for_arrival(args, destination, start, None)
    else:
        start = place(args, destination, point)
    placed_at = monotonic()
    prefix = args.out / (label or str(destination))
    snapshot = partial(image, command, gles=args.gles, device=args.device)
    samples = []

    def sample(frame, seconds):
        sleep(max(0, placed_at + seconds - monotonic()))
        before = args.server_log.stat().st_size if point is not None else None
        capture_start = monotonic()
        size = snapshot(prefix.with_name(frame))
        samples.append({"file": frame, "start_seconds": round(capture_start - placed_at, 6),
                        "end_seconds": round(monotonic() - placed_at, 6)})
        return size, before

    for seconds in args.sample_at:
        sample(f"{prefix.name}-settle-{seconds}s.png", seconds)
    (width, height), before_entry = sample(f"{prefix.name}-entry.png", args.settle_seconds)

    def screen_point(x, y):
        return round(x * width / 960), round(y * height / 540)

    def changes_since(offset, end=None):
        return [event for event in events_since(args.server_log, offset, end)
                if event.get("role_id") == args.role and event.get("scene") == destination]

    arrival = "map_test_point" if point is not None else "game_scene_assigned"
    assignment = next(event for event in changes_since(start) if event["event"] == arrival)
    walk_probes = []
    directions = ((83, 390), (89, 429), (103, 467))
    for index, (x, y) in enumerate(directions[:args.walk_count], 1):
        offset = args.server_log.stat().st_size
        before = next((event["position"] for event in reversed(changes_since(start, offset))
                       if event["event"] == "game_position_saved"), assignment["position"])
        adb(command, "shell", "input", "touchscreen", "swipe", *screen_point(121, 431), *screen_point(x, y), args.walk_ms)
        sleep(2)
        frame = prefix.with_name(f"{prefix.name}-walk-{index}.png")
        snapshot(frame)
        motion = changes_since(offset, args.server_log.stat().st_size)
        saved = [event["position"] for event in motion if event["event"] == "game_position_saved"]
        walk_probes.append({
            "frame": frame.name,
            "start_position": before,
            "last_saved_position": saved[-1] if saved else None,
            "saved_count": len(saved),
            "rejected_count": sum(event["event"] == "game_position_rejected" for event in motion),
        })

    if args.look_around:
        camera = screen_point(483, 443)
        adb(command, "shell", "input", "tap", *camera)
        sleep(3)
        for name, end in (("side", (814, 256)), ("down", (689, 367))):
            adb(command, "shell", "input", "touchscreen", "swipe", *screen_point(688, 256), *screen_point(*end), 850)
            sleep(3)
            snapshot(prefix.with_name(f"{prefix.name}-{name}.png"))
        adb(command, "shell", "input", "tap", *camera)

    changes = changes_since(start)
    saved = [event["position"] for event in changes if event["event"] == "game_position_saved"]
    rejected = [event["position"] for event in changes if event["event"] == "game_position_rejected"]
    result = {"class_id": destination, "instance": assignment["instance"], "entry": assignment["position"],
              "saved_positions": saved, "rejected_positions": rejected, "walk_probes": walk_probes,
              "device": args.device,
              "gles": args.gles,
              "entry_timeline": {
                  "relative_to": "map_test_point_observed" if point is not None else "game_scene_acknowledged_observed",
                  "frames": samples,
              }}
    if point is not None:
        reported = [event["position"] for event in changes_since(start, before_entry)
                    if event["event"] == "game_position_saved"]
        result["requested_xyz"] = point
        result["client_position"] = next(
            (xyz for xyz in reported if all(isclose(actual, expected, rel_tol=0, abs_tol=0.05)
                                           for actual, expected in zip(xyz, assignment["position"], strict=True))),
            None,
        )
    if args.expect_exit_to is not None:
        result["exit"] = leave_copy_scene(args, command, destination, screen_point)
    prefix.with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Scene {destination}: {len(set(map(tuple, saved)))} unique saved positions, {len(rejected)} rejected",
          flush=True)
    return result


def capture_points(args, command, parser):
    try:
        points = json.loads(args.points.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        parser.error(f"Cannot read --points: {error}")
    if not isinstance(points, list) or not points or any(
        not isinstance(point, list) or len(point) != 3 for point in points
    ):
        parser.error("--points must contain a nonempty JSON array of XYZ arrays")
    destination, = args.classes
    failed = 0
    for index, point in enumerate(points, 1):
        label = f"{destination}-point-{index:03d}"
        try:
            result = capture(args, command, destination, point=point, label=label)
        except PointDeclined as error:
            result = {"class_id": destination, "requested_xyz": point, "declined": True}
            (args.out / f"{label}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            print(error, flush=True)
            failed += 1
            continue
        if result["client_position"] is None:
            print(f"{label} had no matching client position before the entry frame", flush=True)
            failed += 1
    if failed:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("classes", type=int, nargs="+", help="scene classes in the order to visit")
    parser.add_argument("--server-log", required=True, type=Path)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--account")
    parser.add_argument("--observe-entry", action="store_true", help="wait for a player-driven scene entry")
    parser.add_argument("--role", required=True, type=int)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--points", type=Path, help="JSON array of XYZ points in the current scene")
    parser.add_argument("--ack-timeout", type=int, default=120)
    parser.add_argument("--settle-seconds", type=int, default=15)
    parser.add_argument("--sample-at", type=int, nargs="+", default=[],
                        help="extra screenshot times after scene confirmation or point placement")
    parser.add_argument("--walk-ms", type=int, default=4900)
    parser.add_argument("--walk-count", type=int, choices=(0, 1, 2, 3))
    parser.add_argument("--look-around", action="store_true", help="capture additional 3D camera angles")
    parser.add_argument("--expect-exit-to", type=int, help="test the Leave/Confirm UI route to this scene")
    parser.add_argument("--expect-exit-position", type=float, nargs=3, metavar=("X", "Y", "Z"),
                        help="expected coordinates of the Leave/Confirm destination")
    add_device_arguments(parser)
    args = parser.parse_args()
    if args.walk_count is None:
        args.walk_count = 0 if args.observe_entry else 3
    if args.observe_entry:
        if (len(args.classes) != 1 or args.request is not None or args.account is not None
                or args.points is not None or args.walk_count or args.look_around or args.expect_exit_to is not None):
            parser.error("--observe-entry requires one scene and no transfer, movement, or camera controls")
    elif args.request is None or args.account is None:
        parser.error("--request and --account are required for transfers and point placement")
    timeline = [0, *args.sample_at, args.settle_seconds]
    if args.settle_seconds < 0 or (args.sample_at and any(a >= b for a, b in zip(timeline, timeline[1:]))):
        parser.error("Sample times must be increasing and between 0 and --settle-seconds")
    if (args.expect_exit_to is None) != (args.expect_exit_position is None):
        parser.error("Specify both --expect-exit-to and --expect-exit-position to check the Leave/Confirm route")
    if args.expect_exit_to in args.classes:
        parser.error("The exit destination must differ from the tested copy scenes")
    if args.points is not None and (len(args.classes) != 1 or args.expect_exit_to is not None):
        parser.error("--points requires one already loaded scene and no exit route")
    require_free_space(args.out)
    command = adb_command(args)
    args.device = read_device(command)
    args.gles = read_gles(command)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.points is None:
        for destination in args.classes:
            capture(args, command, destination, observe_entry=args.observe_entry)
    else:
        capture_points(args, command, parser)


if __name__ == "__main__":
    main()

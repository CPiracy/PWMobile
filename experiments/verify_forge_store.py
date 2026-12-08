#!/usr/bin/env python3
"""Exercise the Forge Store in an isolated Global APK and verify the committed purchase."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from time import monotonic, sleep

from capture_android_frame import adb, adb_command, add_device_arguments, image, read_device, read_gles
from capture_global_map_views import events_since


FORGE_SCENE = 592
FORGE_SHOP = 8
RIVER_JOURNEY = 96568
PRICE = 50
STARTING_SILVER = 100


def snapshot(path, role_id):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        role = db.execute(
            "SELECT profession, scene_class FROM global_roles WHERE character_id = ?", (role_id,)
        ).fetchone()
        if role != (9, FORGE_SCENE):
            raise ValueError("The test role must be a Blade Soul in Tellus City")
        silver = db.execute(
            "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role_id,)
        ).fetchone()
        if silver is None:
            raise ValueError("The test role must have a stored silver balance")
        bag = {slot: (item_id, guid, bound, quantity) for slot, item_id, guid, bound, quantity in db.execute(
            "SELECT slot, item_id, guid, bound, quantity FROM global_bag WHERE character_id = ?", (role_id,)
        )}
    return silver[0], bag


def verify_purchase(before, after, trades):
    before_silver, before_bag = before
    after_silver, after_bag = after
    added = after_bag.keys() - before_bag.keys()
    if len(added) != 1 or any(after_bag.get(slot) != item for slot, item in before_bag.items()):
        raise ValueError("The purchase must add one bag slot and preserve the existing bag")
    slot, = added
    item_id, _, bound, quantity = after_bag[slot]
    if (item_id, bound, quantity) != (RIVER_JOURNEY, 1, 1) or after_silver != before_silver - PRICE:
        raise ValueError("Expected one bound River Journey and exactly 50 silver deducted")
    if len(trades) != 1 or any(trades[0][field] != expected for field, expected in {
        "operation": "buy", "shop_id": FORGE_SHOP, "slots": [slot],
    }.items()):
        raise ValueError("Expected one committed purchase from Forge Store for the new slot")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_device_arguments(parser)
    parser.add_argument("--state", required=True, type=Path, help="copied local world SQLite file")
    parser.add_argument("--server-log", required=True, type=Path)
    parser.add_argument("--role", required=True, type=int)
    parser.add_argument("--entry-offset", required=True, type=int,
                        help="local log byte offset recorded before this device entered the role")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--speak", required=True, type=int, nargs=2, metavar=("X", "Y"),
                        help="Forger Speak button on a 960×540 reference view")
    args = parser.parse_args()
    command = adb_command(args)
    device, gles = read_device(command), read_gles(command)
    if not device.startswith("emulator-"):
        parser.error("Use an isolated Android emulator with the local profile already configured")
    if not 0 <= args.entry_offset < args.server_log.stat().st_size:
        parser.error("--entry-offset must precede the current local entry")
    before = snapshot(args.state, args.role)
    if before[0] != STARTING_SILVER or any(item[0] == RIVER_JOURNEY for item in before[1].values()):
        parser.error(f"Use a copied test role with exactly {STARTING_SILVER} silver and no River Journey in the bag")
    entries = [event for event in events_since(args.server_log, args.entry_offset)
               if event.get("role_id") == args.role and event["event"] == "game_scene_acknowledged"]
    if not entries or entries[-1].get("scene") != FORGE_SCENE:
        parser.error("Open the given test role in Tellus City and target Forger first")
    args.out.mkdir(parents=True, exist_ok=False)

    def capture(name):
        return image(command, args.out / f"{name}.png", gles=gles, device=device)

    width, height = capture("01-forger")

    def tap(x, y):
        adb(command, "shell", "input", "tap", round(x * width / 960), round(y * height / 540))

    tap(*args.speak)
    sleep(2)
    capture("02-dialog")
    tap(825, 341)
    sleep(2)
    capture("03-offer")
    offset = args.server_log.stat().st_size
    tap(714, 486)

    deadline = monotonic() + 10
    trades = []
    while monotonic() < deadline:
        trades = [event for event in events_since(args.server_log, offset)
                  if event.get("role_id") == args.role and event["event"] == "game_shop_trade"]
        if trades:
            break
        sleep(0.25)

    sleep(1)
    capture("04-after-buy")
    trades = [event for event in events_since(args.server_log, offset)
              if event.get("role_id") == args.role and event["event"] == "game_shop_trade"]
    after = snapshot(args.state, args.role)
    verify_purchase(before, after, trades)
    evidence = {"device": device, "gles": gles, "role": args.role, "before": before, "after": after, "trades": trades}
    (args.out / "purchase.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"Forge Store verified on {device}: silver {before[0]} → {after[0]}")


if __name__ == "__main__":
    main()

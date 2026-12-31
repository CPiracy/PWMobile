#!/usr/bin/env python3
"""Serve the private native Windows Gale: Amber comparison fixture."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread


SITE = Path(__file__).resolve().parent
SCRATCH = SITE.parents[1]
RUNTIME = SCRATCH / "pwm-1600-runtime"
SOURCE = SCRATCH / "pwm-stage4-activeness/run"
RUN = SITE / "run"
DB = RUN / "world.sqlite3"
ROLE, ITEM, FASHION = 1, 20136, 91
ROLE_STATE = ("LabActivity", 4, 15, 93)
TICKET_SECONDS = 1800

sys.path.insert(0, str(RUNTIME))
import stage4
import global_game as game
import global_mount_skins as mount_skins
from global_inventory import UPDATE_ITEM, add_items, item_use_arguments
from global_item_data import backpack_from_tables
from global_wire import scalar_fields, transform


ITEM_TABLES = stage4.WORK / "mobile-caches/Global_com.pwrd.pwm_1.799.0_ASTC_3715/ResData/EN/Table"


def open_read_only(path, *, immutable=False):
    options = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    return closing(sqlite3.connect(path.resolve(strict=True).as_uri() + options, uri=True))


def role_state(database):
    return database.execute("""
        SELECT c.name, r.profession, s.level, r.scene_class FROM characters c
        JOIN global_roles r ON r.character_id = c.id JOIN global_role_stats s ON s.character_id = c.id
        WHERE c.id = ? AND c.account_id = ?
    """, (ROLE, stage4.ACCOUNT)).fetchone()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def prepare_database(target, bag):
    source_db = SOURCE / "world.sqlite3"
    if any(source_db.with_name(source_db.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("Close the source test fixture database before preparing an Amber copy")
    password, salt = secrets.token_urlsafe(24), secrets.token_bytes(16)
    with open_read_only(source_db, immutable=True) as source, closing(sqlite3.connect(target)) as database, database:
        if role_state(source) != ROLE_STATE:
            raise ValueError("Expected the saved level 15 Blademaster LabActivity in scene 93")
        source.backup(database)
        database.execute("BEGIN IMMEDIATE")
        account = database.execute("""
            UPDATE registered_accounts SET salt=?, password_hash=? WHERE id=?
        """, (salt, stage4.password_hash(password, salt), stage4.ACCOUNT))
        if account.rowcount != 1:
            raise ValueError("Expected one isolated Stage4 account")
        database.execute("DELETE FROM global_bag WHERE character_id=?", (ROLE,))
        database.execute(mount_skins.MOUNT_SKIN_SCHEMA)
        database.execute("DELETE FROM global_mount_skins WHERE character_id=?", (ROLE,))
        if not add_items(database, ROLE, bag, ITEM, 1, bound=bag.items[ITEM].pickup_bound):
            raise ValueError("The isolated backpack could not receive Gale: Amber")
    write_json(target.with_name("credentials.json"), {"account_id": stage4.ACCOUNT, "password": password})


def prepare():
    if RUN.exists():
        raise ValueError("An Amber fixture already exists. Keep it as evidence and use it with snapshot or run")
    for service in ("world", "cdn"):
        stage4.server_tls(service)
    selection = json.loads((SITE / "amber-bag.json").read_text(encoding="utf-8-sig"))
    metadata = json.loads((SITE / "mount-skins.json").read_text(encoding="utf-8-sig"))
    bag = backpack_from_tables(ITEM_TABLES, selection)
    if (bag.items[ITEM].max_stack, bag.items[ITEM].pickup_bound) != (1, True):
        raise ValueError("The saved Global 17990 data does not match Gale: Amber binding")
    scene = json.loads((SOURCE / "scene.json").read_text(encoding="utf-8-sig"))
    if scene["class_id"] != ROLE_STATE[3] or not Path(scene["ground_poles"]).is_file():
        raise ValueError("The saved Celestial Vale scene is unavailable")
    scene.pop("npcs", None)
    with TemporaryDirectory(prefix="prepare-", dir=SITE) as temporary:
        staged = Path(temporary) / "run"
        stage4.private_directory(staged)
        (staged / "Android_HW.txt").write_text(stage4.lab_world_list(), encoding="utf-8")
        (staged / "NewServerList_ZS.txt").touch(exist_ok=False)
        for name, value in (("scene", scene), ("bag", selection), ("mount-skins", metadata)):
            write_json(staged / f"{name}.json", value)
        stage4.load_scene(staged / "scene.json")
        prepare_database(staged / "world.sqlite3", bag)
        staged.rename(RUN)
    snapshot()


def snapshot():
    with open_read_only(DB) as database:
        role = role_state(database)
        if role != ROLE_STATE:
            raise ValueError("Unexpected Amber comparison role")
        stacks = database.execute("""
            SELECT slot,item_id,bound,quantity FROM global_bag WHERE character_id=? ORDER BY slot
        """, (ROLE,)).fetchall()
        fields = {row[1] for row in database.execute("PRAGMA table_info(global_mount_skins)")}
        optional_fields = ",auto_mount_id,charm_value" if {"auto_mount_id", "charm_value"} <= fields else ""
        skins = database.execute(f"""
            SELECT fashion_id,color_index,color_id,color_count{optional_fields}
            FROM global_mount_skins WHERE character_id=? ORDER BY fashion_id
        """, (ROLE,)).fetchall()
    print(json.dumps({"role": role, "bag": stacks, "skins": skins}), flush=True)


def signed(number):
    return number if number < 2**31 else number - 2**64


class AmberHandler(game.GameHandler):
    def dispatch(self, message, body, *, sequence=None):
        if self.role_id == ROLE and message == game.USE_ITEM:
            req = item_use_arguments(transform(body, self.nonce))
            game.record("amber_lab_use", valid=req is not None, count=req[1] if req else None)
        return super().dispatch(message, body, sequence=sequence)

    def reply(self, message, body):
        super().reply(message, body)
        if self.role_id != ROLE or message not in (UPDATE_ITEM, 10431, 13062, 12299, 12336, 12366):
            return
        fields = list(scalar_fields(body))
        if message == UPDATE_ITEM:
            pack = dict(fields)
            item = dict(scalar_fields(pack[3]))
            if signed(item[1]) in (ITEM, -1):
                game.record("amber_lab_bag", pack=pack[1], slot=pack[2], item=signed(item[1]), quantity=item.get(4, 1))
        elif message in (10431, 13062):
            for record_field, record_body in fields:
                if record_field != 1:
                    continue
                entry = list(scalar_fields(record_body))
                values = dict(entry)
                if values[1] == FASHION:
                    colors = [value for field, value in entry if field == 3]
                    game.record("amber_lab_wardrobe", message_id=message, fashion=values[1], deadline=signed(values[2]),
                                color=values[4], color_count=len(colors),
                                unlocked=[index for index, value in enumerate(colors) if value])
        else:
            values = dict(fields)
            names = {12299: {2: "mount_id", 3: "fashion_id", 4: "mount_color"},
                     12336: {1: "auto_mount_id", 2: "current_mount_id"},
                     12366: {1: "charm_value", 2: "pv_charm_value"}}[message]
            game.record("amber_lab_mount_state", message_id=message,
                        **{name: signed(values[field]) for field, name in names.items() if field in values})


class AmberServer(game.GlobalGameServer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.RequestHandlerClass = AmberHandler


def run():
    if getattr(mount_skins, "FASHION_COLOR_SLOTS", None) != 50:
        raise ValueError("Integrate both Amber code commits into pwm-1600-integration before serving")
    stage4.load_send_mask(stage4.MASK)
    game.TICKET_SECONDS = TICKET_SECONDS
    snapshot()
    files = [(f"/1799/conf/serverlist/{name}", str(RUN / name))
             for name in ("Android_HW.txt", "NewServerList_ZS.txt")]
    mounts = [(url, str(path)) for url, path in stage4.RESOURCE_MOUNTS]
    options = {"state": DB, "port": stage4.API_PORT, "game-port": stage4.GAME_PORT, "game-bag-data": ITEM_TABLES,
               "game-send-mask-file": stage4.MASK, "tls-cert": stage4.TLS / "world-chain.pem",
               "tls-key": stage4.TLS / "world.key"}
    options.update({f"game-{name}": RUN / f"{name}.json" for name in ("scene", "bag", "mount-skins")})
    argv = [argument for flag, value in options.items() for argument in (f"--{flag}", str(value))]
    with stage4.ResourceServer(("127.0.0.1", stage4.CDN_PORT), stage4.CDN_HOST, mounts, files) as cdn:
        cdn.socket = stage4.server_tls("cdn").wrap_socket(cdn.socket, server_side=True)
        thread = Thread(target=cdn.serve_forever, daemon=True)
        thread.start()
        try:
            os.environ.pop("PWM_LAB_ACCESS_KEY", None)
            stage4.serve_world(argv, game_factory=AmberServer)
        finally:
            cdn.shutdown()
            thread.join()


def guest(action, ticket):
    import prefs

    prefs.checked_device()
    if action == "enter":
        prefs.enter(RUN, ticket)
    else:
        prefs.stopped_app()
        prefs.write_prefs((RUN / "prefs-reference.xml").read_bytes(),
                          (RUN / "prefs-reference.mode").read_text(encoding="ascii").strip())
        print("Original guest preferences restored and verified byte for byte")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "snapshot", "run", "ticket", "restore"):
        actions.add_parser(action)
    actions.add_parser("enter").add_argument("ticket", type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 14):
        parser.error("Invoke this file with native Windows Python 3.14")
    commands = {"prepare": prepare, "snapshot": snapshot, "run": run, "ticket": lambda: stage4.issue_ticket(RUN)}
    try:
        if args.action in commands:
            commands[args.action]()
        else:
            guest(args.action, getattr(args, "ticket", None))
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

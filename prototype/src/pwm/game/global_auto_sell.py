"""Persist the two independent Bag auto-sale settings without initiating a transaction."""

import json
import sqlite3

from pwm.protocol.messages import inventory_request, message_type

AutoSellSwitch = message_type("AutoSellSwitch")
AutoSellSelection = message_type("AutoSellSelection")
AutoSellSettings = message_type("AutoSellSettings")

SELECT = 12453
SAVE = 10239
SELECTED = 11915
SAVED = 10959
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_auto_sell (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        shop INTEGER NOT NULL CHECK (shop IN (0, 1)),
        enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
        item_ids TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY (character_id, shop)
    )
"""


def selections(database, role_id):
    """Load each configured destination with its own switch and ordered item IDs."""
    rows = database.execute(
        """
        SELECT shop, enabled, item_ids FROM global_auto_sell WHERE character_id=? ORDER BY shop
    """,
        (role_id,),
    )
    return {shop: (enabled, json.loads(ids)) for shop, enabled, ids in rows}


def settings(database, role_id):
    """Return one complete settings update for each store configured by the role."""
    return {
        shop: AutoSellSettings(shop=shop, item_ids=ids, enabled=bool(enabled)).SerializeToString()
        for shop, (enabled, ids) in selections(database, role_id).items()
    }


def update(database, role_id, message, payload):
    """Apply one complete selection or switch and return its acknowledgement after validation."""
    if message not in (SELECT, SAVE):
        return None
    cls = AutoSellSwitch if message == SELECT else AutoSellSelection
    request = inventory_request(cls, payload)
    if request is None or not request.HasField("shop") or request.shop not in (0, 1):
        return None
    shop = request.shop
    if message == SELECT:
        if not request.HasField("enabled"):
            return None
        saved = database.execute(
            """
            INSERT INTO global_auto_sell (character_id, shop, enabled) VALUES (?, ?, ?)
            ON CONFLICT (character_id, shop) DO UPDATE SET enabled = excluded.enabled
        """,
            (role_id, shop, request.enabled),
        )
    else:
        values = list(request.item_ids)
        if len(set(values)) != len(values) or any(not 0 < key < 2**31 for key in values):
            return None
        other = 1 - shop
        _, previous = selections(database, role_id).get(other, (False, []))
        moved = set(previous).intersection(values)
        if moved:
            remaining = [key for key in previous if key not in moved]
            changed = database.execute(
                """
                UPDATE global_auto_sell SET item_ids=? WHERE character_id=? AND shop=?
            """,
                (json.dumps(remaining), role_id, other),
            )
            if changed.rowcount != 1:
                raise sqlite3.IntegrityError("Previous auto-sale destination was not cleared")
        saved = database.execute(
            """
            INSERT INTO global_auto_sell (character_id, shop, item_ids) VALUES (?, ?, ?)
            ON CONFLICT (character_id, shop) DO UPDATE SET item_ids = excluded.item_ids
        """,
            (role_id, shop, json.dumps(values)),
        )
    if saved.rowcount != 1:
        raise sqlite3.IntegrityError("Auto-sale settings were not saved")
    if message == SELECT:
        return [(SELECTED, request.SerializeToString())]
    current = settings(database, role_id)
    return [(SAVED, current[key]) for key in ((shop, other) if moved else (shop,))]

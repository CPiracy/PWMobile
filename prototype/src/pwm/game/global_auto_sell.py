"""Persist the two independent Bag auto-sale settings without initiating a transaction."""

from pwm.db import auto_sell as store
from pwm.db.auto_sell import SCHEMA as SCHEMA
from pwm.db.auto_sell import selections as selections
from pwm.protocol.messages import message_type, varint_request

AutoSellSwitch = message_type("AutoSellSwitch")
AutoSellSelection = message_type("AutoSellSelection")
AutoSellSettings = message_type("AutoSellSettings")

SELECT = 12453
SAVE = 10239
SELECTED = 11915
SAVED = 10959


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
    request = varint_request(cls, payload)
    if request is None or not request.HasField("shop") or request.shop not in (0, 1):
        return None
    shop = request.shop
    if message == SELECT:
        if not request.HasField("enabled"):
            return None
        store.save_switch(database, role_id, shop, request.enabled)
        return [(SELECTED, request.SerializeToString())]
    values = list(request.item_ids)
    if len(set(values)) != len(values) or any(not 0 < key < 2**31 for key in values):
        return None
    other = 1 - shop
    _, previous = selections(database, role_id).get(other, (False, []))
    moved = set(previous).intersection(values)
    if moved:
        remaining = [key for key in previous if key not in moved]
        store.remove_moved(database, role_id, other, remaining)
    store.save_selection(database, role_id, shop, values)
    current = settings(database, role_id)
    return [(SAVED, current[key]) for key in ((shop, other) if moved else (shop,))]

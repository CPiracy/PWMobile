"""Persist unlocked talismans and redeem surplus shards for a configured roster."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import positive_item_integer, spend_material
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import blob, integer, scalar_fields

REQUEST = 10290
ACTIVATE = 12470
SYNC = 11840
ACTIVATED = 12230
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_talismans (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        data_id INTEGER NOT NULL,
        PRIMARY KEY(character_id, data_id)
    )
"""


@dataclass(frozen=True)
class Talisman:
    data_id: int
    server_level: int
    shard: int
    quantity: int
    silver: int
    reward: int
    yield_per_shard: int


def parse_profile(config, bag, limits):
    """Validate unique slots, shard sources and non-recursive salvage outputs."""
    if config is None:
        return {}
    if not isinstance(config, dict) or not config or not bag or limits is None:
        raise ValueError("Talismans require a bag, server level and roster")
    catalog = {}
    shards = set()
    ids = set()
    for key, row in config.items():
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdigit()
            or len(key) > 10
            or str(int(key)) != key
            or int(key) > 2**31 - 1
            or not isinstance(row, dict)
            or row.keys() != Talisman.__annotations__.keys()
            or not all(positive_item_integer(value) for value in row.values())
        ):
            raise ValueError("Invalid talisman slot or cost")
        rule = Talisman(**row)
        if rule.data_id in ids or rule.shard in shards or rule.shard not in bag.items or rule.reward not in bag.items:
            raise ValueError("Talisman IDs and shards must be unique and items must exist")
        ids.add(rule.data_id)
        shards.add(rule.shard)
        catalog[int(key)] = rule
    if any(rule.reward in shards for rule in catalog.values()):
        raise ValueError("A talisman cannot yield activation shards")
    return catalog


def owned(database, role_id):
    """Return persistent identities independently of the current slot order."""
    return {row[0] for row in database.execute("SELECT data_id FROM global_talismans WHERE character_id=?", (role_id,))}


def snapshot(database, role_id, catalog, server_level):
    """Encode the configured roster without gems, upgrades or equipment score."""
    active = owned(database, role_id)
    entries = []
    for index, rule in sorted(catalog.items()):
        entry = (
            integer(1, rule.data_id)
            + integer(2, int(rule.data_id in active))
            + integer(3, int(server_level >= rule.server_level))
            + integer(5, index)
        )
        entries.append(blob(2, entry))
    return integer(1, 0) + b"".join(entries) + integer(3, 0)


def activate(database, role_id, catalog, server_level, initial_silver, bag, payload):
    """Spend shards and silver in the caller's transaction for one inactive slot."""
    try:
        [(_, index)] = scalar_fields(payload, wire_types={1: 0})
    except (ValueError, IndexError):
        return None
    rule = catalog.get(index)
    if not rule or server_level < rule.server_level or rule.data_id in owned(database, role_id):
        return None
    shard = bag.items[rule.shard]
    if not database.execute(
        """
        SELECT 1 FROM global_role_stats WHERE character_id=? AND level BETWEEN ? AND ?
    """,
        (role_id, shard.min_level, shard.max_level),
    ).fetchone():
        return None
    balance = wallet_balance(database, role_id, SILVER_COIN, initial_silver) - rule.silver
    if balance < 0:
        return None
    slots = spend_material(database, role_id, rule.shard, rule.quantity)
    if slots is None:
        return None
    save_wallet_balance(database, role_id, SILVER_COIN, balance)
    saved = database.execute(
        "INSERT INTO global_talismans(character_id, data_id) VALUES (?, ?)", (role_id, rule.data_id)
    )
    if saved.rowcount != 1:
        raise IntegrityError("Talisman activation was not saved")
    return slots, balance, integer(1, index)

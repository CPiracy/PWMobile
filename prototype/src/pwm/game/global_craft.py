"""One ordinary gather and recipe profile for the Global lab client."""

import random
import sqlite3
from dataclasses import dataclass, field, replace

from pwm.game.global_inventory import add_items, consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

GATHER = 12377
MAKE = 12125
CREATE_GATHER = 12143
DELETE_GATHER = 10161
LIFE_SKILL_LEVELS = 12331
LIFE_SKILL_COUNT = 12062
LIFE_SKILL_LEVEL_UP = 12358
LIFE_SKILL_LEVEL_UP_RESULT = 10724
HERB_GATHERING = 2
COOKING = 11
PRODUCT_DRUG = 12
GATHER_COUNT = 3
MAKE_COUNT = 1
GATHER_LIMIT_FIELD = 326
MAKE_LIMIT_FIELD = 327
GUILD_CONTRIBUTION_FIELD = 32
VIGOR_FIELD = 50


@dataclass(frozen=True)
class GatherSource:
    scene_class: int
    pos_id: int
    index: int
    position: tuple[float, float, float]
    radius: float
    item_id: int
    quantity: int
    vigor: int
    skill_level: int
    rich: bool = False
    respawn_seconds: int | None = None

    def spawn_packet(self):
        return (
            integer(1, self.pos_id)
            + integer(2, 0) * self.index
            + integer(2, self.rich)
            + integer(3, 0) * self.index
            + integer(3, 1)
        )

    def point_packet(self):
        return integer(1, self.pos_id) + integer(2, self.index)


@dataclass(frozen=True)
class Byproduct:
    item_id: int
    quantity: int
    chance: float

    def __post_init__(self):
        if (
            not positive_item_integer(self.item_id)
            or not positive_item_integer(self.quantity)
            or type(self.chance) not in (int, float)
            or not 0 <= self.chance <= 1
        ):
            raise ValueError("Invalid recipe byproduct item, quantity or chance")


@dataclass(frozen=True)
class Recipe:
    item_id: int
    quantity: int
    material_id: int
    material_quantity: int
    vigor: int
    skill_level: int
    skill_type: int = COOKING
    byproduct: Byproduct | None = None


@dataclass(frozen=True)
class RankCost:
    player_level: int
    contribution: int
    silver: int


@dataclass(frozen=True)
class RankProfile:
    starting_contribution: int
    rows: dict[int, RankCost]


@dataclass(frozen=True)
class CraftProfile:
    starting_vigor: int
    min_role_level: int
    gather_level: int
    cooking_level: int
    source: GatherSource
    recipe: Recipe
    rank_up: RankProfile | None = None
    gather_limit: int | None = None
    make_limit: int | None = None
    ap_caps: dict[int, int] = field(default_factory=dict)
    potion_level: int = 0


def nonnegative_amount(value):
    return type(value) is int and 0 <= value < 2**31


def parse_rank_up(config):
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() != {"starting_contribution", "rows"}:
        raise ValueError("Invalid life skill rank-up profile")
    starting_contribution = config["starting_contribution"]
    rows = config["rows"]
    if not nonnegative_amount(starting_contribution) or not isinstance(rows, dict) or not rows:
        raise ValueError("Rank-up requires a starting contribution balance and cost rows")
    costs = {}
    for key, row in rows.items():
        if not isinstance(key, str) or not 4 <= len(key) <= 5 or not key.isascii() or not key.isdecimal():
            raise ValueError("Invalid LifeSkillLevelUp row ID")
        row_id = int(key)
        skill, level = divmod(row_id, 1000)
        if str(row_id) != key or skill not in (HERB_GATHERING, COOKING, PRODUCT_DRUG) or level == 0:
            raise ValueError("Invalid LifeSkillLevelUp row ID")
        try:
            cost = RankCost(**row)
        except TypeError as error:
            raise ValueError("Invalid LifeSkillLevelUp row fields") from error
        if not positive_item_integer(cost.player_level) or not all(
            map(nonnegative_amount, (cost.contribution, cost.silver))
        ):
            raise ValueError("Invalid life skill rank-up requirements")
        costs[row_id] = cost
    return RankProfile(starting_contribution, costs)


def parse_ap_caps(caps):
    if not isinstance(caps, dict):
        raise ValueError("AP caps require LevelUp rows keyed by level")
    for level, cap in caps.items():
        if (
            not isinstance(level, str)
            or not level.isascii()
            or not level.isdecimal()
            or len(level) > 10
            or level.startswith("0")
            or not positive_item_integer(int(level))
            or not positive_item_integer(cap)
        ):
            raise ValueError("Invalid LevelUp Stamina entry")
    return {int(level): cap for level, cap in caps.items()}


def parse_craft(config, bag):
    if config is None:
        return None
    try:
        profile = CraftProfile(**config)
        source = GatherSource(**profile.source)
        recipe = Recipe(**profile.recipe)
    except TypeError as error:
        raise ValueError("Invalid gathering and recipe profile") from error
    if (
        not all(
            map(
                positive_item_integer,
                (
                    profile.min_role_level,
                    source.scene_class,
                    source.pos_id,
                    source.item_id,
                    source.quantity,
                    source.vigor,
                    source.skill_level,
                    recipe.item_id,
                    recipe.quantity,
                    recipe.material_id,
                    recipe.material_quantity,
                    recipe.vigor,
                    recipe.skill_level,
                ),
            )
        )
        or not nonnegative_amount(profile.starting_vigor)
        or not all(
            type(level) is int and 0 <= level < 1000
            for level in (profile.gather_level, profile.cooking_level, profile.potion_level)
        )
    ):
        raise ValueError("Invalid gathering and recipe amounts or requirements")
    if type(recipe.skill_type) is not int or recipe.skill_type not in (COOKING, PRODUCT_DRUG):
        raise ValueError("The recipe requires Cooking or Potion Alchemy")
    if any(
        limit is not None and not positive_item_integer(limit) for limit in (profile.gather_limit, profile.make_limit)
    ):
        raise ValueError("Craft limits must be positive integers")
    if source.respawn_seconds is not None and not positive_item_integer(source.respawn_seconds):
        raise ValueError("Gather respawn seconds must be a positive integer")
    if (
        type(source.index) is not int
        or not 0 <= source.index < 4
        or type(source.rich) is not bool
        or not isinstance(source.position, (list, tuple))
        or len(source.position) != 3
        or not all(type(value) in (float, int) and -1e6 <= value <= 1e6 for value in source.position)
        or type(source.radius) not in (float, int)
        or not 0 < source.radius <= 1e6
    ):
        raise ValueError("Invalid gather point")
    if (
        bag is None
        or source.item_id != recipe.material_id
        or recipe.item_id == recipe.material_id
        or not {source.item_id, recipe.item_id} <= bag.items.keys()
        or bag.items[source.item_id].bound
    ):
        raise ValueError("Crafting requires a backpack with ordinary material and a different product")
    if recipe.byproduct is not None:
        try:
            byproduct = Byproduct(**recipe.byproduct)
        except TypeError as error:
            raise ValueError("Invalid recipe byproduct profile") from error
        if byproduct.item_id not in bag.items:
            raise ValueError("The recipe byproduct must be present in the backpack profile")
        recipe = replace(recipe, byproduct=byproduct)
    return replace(
        profile,
        source=source,
        recipe=recipe,
        rank_up=parse_rank_up(profile.rank_up),
        ap_caps=parse_ap_caps(profile.ap_caps),
    )


def craft_request(payload, fields):
    try:
        values = list(scalar_fields(payload, wire_types={tag: 0 for tag in range(1, fields + 1)}))
    except (IndexError, ValueError):
        return None
    parsed = dict(values)
    if len(values) == fields and parsed.keys() == set(range(1, fields + 1)):
        return tuple(parsed[tag] for tag in range(1, fields + 1))


def initialize_craft(database):
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_craft_roles (
            role_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
            vigor INTEGER NOT NULL CHECK (vigor >= 0),
            gathered INTEGER NOT NULL CHECK (gathered >= 0),
            made INTEGER NOT NULL CHECK (made >= 0)
        )
    """)
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_gather_depleted (
            scene_class INTEGER NOT NULL, instance INTEGER NOT NULL, pos_id INTEGER NOT NULL, point_index INTEGER NOT NULL,
            ready_at REAL,
            PRIMARY KEY (scene_class, instance, pos_id, point_index)
        )
    """)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_gather_depleted)")}
    if "ready_at" not in columns:
        database.execute("ALTER TABLE global_gather_depleted ADD COLUMN ready_at REAL")
    initialize_craft_ranks(database)


def initialize_craft_ranks(database):
    """Prepare the shared Contribution store and its legacy craft rank rows.

    Args:
        database: Connection in the schema initialization transaction.
    """
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_craft_ranks (
            role_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
            gathering INTEGER NOT NULL CHECK (gathering BETWEEN 0 AND 999),
            cooking INTEGER NOT NULL CHECK (cooking BETWEEN 0 AND 999),
            contribution INTEGER NOT NULL CHECK (contribution >= 0),
            product_drug INTEGER CHECK (product_drug BETWEEN 0 AND 999)
        )
    """)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_craft_ranks)")}
    if "product_drug" not in columns:
        database.execute(
            "ALTER TABLE global_craft_ranks ADD COLUMN product_drug INTEGER CHECK (product_drug BETWEEN 0 AND 999)"
        )
    database.execute("""
        CREATE TABLE IF NOT EXISTS global_craft_contribution (
            role_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
            contribution INTEGER NOT NULL CHECK (contribution >= 0)
        )
    """)


def contribution_balance(database, role_id, default):
    """Read the shared Contribution balance, preferring the craft rank row.

    Args:
        database: Open local world connection.
        role_id: Character whose balance is being queried.
        default: Starting balance for a character without any saved entry.

    Returns:
        Current Contribution amount.
    """
    return database.execute(
        """
        SELECT COALESCE(
            (SELECT contribution FROM global_craft_ranks WHERE role_id = :role_id),
            (SELECT contribution FROM global_craft_contribution WHERE role_id = :role_id), :default
        )
    """,
        {"role_id": role_id, "default": default},
    ).fetchone()[0]


def craft_ranks(database, role_id, profile):
    """Read saved craft levels and the shared Contribution balance.

    Args:
        database: Open local world connection.
        role_id: Character whose craft levels and Contribution are read.
        profile: Craft rules including the starting rank and balance.

    Returns:
        Skill levels and current Contribution.
    """
    levels = {HERB_GATHERING: profile.gather_level, COOKING: profile.cooking_level, PRODUCT_DRUG: profile.potion_level}
    if profile.rank_up is None:
        return levels, 0
    state = database.execute(
        "SELECT gathering,cooking,product_drug,contribution FROM global_craft_ranks WHERE role_id=?", (role_id,)
    ).fetchone()
    if state is None:
        return levels, contribution_balance(database, role_id, profile.rank_up.starting_contribution)
    gathering, cooking, potion, contribution = state
    levels.update({HERB_GATHERING: gathering, COOKING: cooking})
    if potion is not None:
        levels[PRODUCT_DRUG] = potion
    return levels, contribution


def save_craft_contribution(database, role_id, contribution):
    """Write Contribution to the current storage row inside a transaction.

    Args:
        database: Connection in the caller's write transaction.
        role_id: Character whose balance changes.
        contribution: New shared balance.

    Raises:
        sqlite3.IntegrityError: The balance could not be saved.
    """
    if database.execute("SELECT 1 FROM global_craft_ranks WHERE role_id=?", (role_id,)).fetchone() is not None:
        saved = database.execute(
            "UPDATE global_craft_ranks SET contribution=? WHERE role_id=?", (contribution, role_id)
        )
    else:
        saved = database.execute(
            """
            INSERT INTO global_craft_contribution (role_id, contribution) VALUES (?,?)
            ON CONFLICT(role_id) DO UPDATE SET contribution=excluded.contribution
        """,
            (role_id, contribution),
        )
    if saved.rowcount != 1:
        raise sqlite3.IntegrityError("Could not save Contribution balance")


def save_craft_ranks(database, role_id, levels, contribution):
    database.execute(
        """
        INSERT INTO global_craft_ranks (role_id,gathering,cooking,contribution,product_drug) VALUES (?,?,?,?,?)
        ON CONFLICT(role_id) DO UPDATE SET gathering=excluded.gathering,cooking=excluded.cooking,
            contribution=excluded.contribution,product_drug=excluded.product_drug
    """,
        (role_id, levels[HERB_GATHERING], levels[COOKING], contribution, levels[PRODUCT_DRUG]),
    )
    database.execute("DELETE FROM global_craft_contribution WHERE role_id=?", (role_id,))


def advance_craft_rank(database, role, profile, skill, starting_silver):
    """Spend the already available share of both balances and persist the next rank."""
    role_id = role["id"]
    levels, contribution = craft_ranks(database, role_id, profile)
    level = levels[skill] + 1
    if level >= 1000:
        return None
    cost = profile.rank_up.rows.get(skill * 1000 + level)
    if cost is None or role["level"] < cost.player_level or contribution < cost.contribution:
        return None
    silver = wallet_balance(database, role_id, SILVER_COIN, starting_silver) - cost.silver
    if silver < 0:
        return None
    contribution -= cost.contribution
    levels[skill] = level
    save_wallet_balance(database, role_id, SILVER_COIN, silver)
    save_craft_ranks(database, role_id, levels, contribution)
    return level, contribution, silver


def craft_state(database, role_id, starting_vigor):
    state = database.execute(
        "SELECT vigor,gathered,made FROM global_craft_roles WHERE role_id=?", (role_id,)
    ).fetchone()
    return tuple(state) if state is not None else (starting_vigor, 0, 0)


def save_craft_state(database, role_id, state):
    saved = database.execute(
        """
        INSERT INTO global_craft_roles (role_id,vigor,gathered,made) VALUES (?,?,?,?)
        ON CONFLICT(role_id) DO UPDATE SET vigor=excluded.vigor,gathered=excluded.gathered,made=excluded.made
    """,
        (role_id, *state),
    )
    if saved.rowcount != 1:
        raise sqlite3.IntegrityError("Could not save craft state")


def source_available(database, source, instance, now):
    return (
        database.execute(
            """
        SELECT 1 FROM global_gather_depleted WHERE scene_class=? AND instance=? AND pos_id=? AND point_index=?
        AND (ready_at IS NULL OR ready_at > ?)
    """,
            (source.scene_class, instance, source.pos_id, source.index, now),
        ).fetchone()
        is None
    )


def gather_once(database, role_id, bag, source, instance, now):
    if not source_available(database, source, instance, now):
        return None
    slots = add_items(database, role_id, bag, source.item_id, source.quantity)
    if slots is None:
        return None
    ready_at = None if source.respawn_seconds is None else now + source.respawn_seconds
    saved = database.execute(
        """
        INSERT INTO global_gather_depleted (scene_class,instance,pos_id,point_index,ready_at) VALUES (?,?,?,?,?)
        ON CONFLICT(scene_class,instance,pos_id,point_index) DO UPDATE SET ready_at=excluded.ready_at
    """,
        (source.scene_class, instance, source.pos_id, source.index, ready_at),
    )
    if saved.rowcount != 1:
        raise sqlite3.IntegrityError("Could not save gather depletion")
    return slots


def make_recipe(database, role_id, bag, recipe, *, grant=add_items):
    """Consume ordinary material and grant outputs in the caller's write transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Character whose backpack is used.
        bag: The backpack profile for ingredients and outputs.
        recipe: The eligible recipe to make.
        grant: Transactional delivery operation shared by the product and bonus.

    Returns:
        Changed backpack slots, or None if the caller must roll back a refusal.

    Raises:
        sqlite3.IntegrityError: An expected backpack write did not take effect.
    """
    materials = {
        slot: stack
        for slot, stack in load_bag(database, role_id).items()
        if stack.item_id == recipe.material_id and not stack.bound
    }
    needed = recipe.material_quantity
    if sum(stack.quantity for stack in materials.values()) < needed:
        return None
    changes = {}
    for slot, stack in materials.items():
        consumed = min(stack.quantity, needed)
        changes.update(consume_item_stack(database, role_id, slot, stack, consumed))
        needed -= consumed
        if not needed:
            break
    products = grant(database, role_id, bag, recipe.item_id, recipe.quantity)
    if products is None:
        return None
    if (byproduct := recipe.byproduct) is not None and random.random() < byproduct.chance:
        bonus = grant(database, role_id, bag, byproduct.item_id, byproduct.quantity)
        if bonus is None:
            return None
        products.update(bonus)
    return changes | products

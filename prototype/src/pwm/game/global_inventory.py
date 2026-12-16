"""Persistent backpack slots and item updates for the Global lab server."""

import csv
import gzip
from dataclasses import dataclass, field
from datetime import datetime
from itertools import chain
from sqlite3 import IntegrityError

from pwm.game import global_resale, global_study_bag
from pwm.game.global_chat_frames import CHAT_FRAME_ITEM
from pwm.game.global_mount_skins import FASHION_COLOR_SLOTS, MountSkin
from pwm.protocol.global_wire import blob, integer, scalar_fields
from pwm.protocol.messages import message_type, varint_request

BagSort = message_type("BagSort")
BagUse = message_type("BagUse")
SelectedBagStack = message_type("SelectedBagStack")

UPDATE_ITEM = 10408
RESIZE_BAG = 11606
SORT_BAG = 10562
AUTO_USE_SILVER = 1
AUTO_USE_SPIRIT = 2
AUTO_USE_CONTRIBUTION = 3
AUTO_USE_HONOR = 4
AUTO_USE_PAPERCLIP = 5
AUTO_USE_LOW_GRADE_SHARDS = 6
AUTO_USE_EXP_RUNES = 7
AUTO_USE_BOUNTY = 8
AUTO_USE_DRAGON_TREASURE = 11
AUTO_USE_REPUTATION = 12
AUTO_USE_INGOTS = 13
AUTO_USE_A_SHARDS = 14
AUTO_USE_ARTIFACT_SHARDS = 15
AUTO_USE_RANK_ONE = 16
AUTO_USE_TALISMAN_SHARDS = 17
AUTO_USE_MANUAL_PAGES = 18
MERGE_ITEM = 12172
USE_ITEM = 10894
OPEN_REWARD_BOX = 10598
EXCHANGE_REWARD_BOX = 10215
DISCARD_ITEM = 10310
UPDATE_COOLDOWN = 10241
BACKPACK = 0
KITBAG = 9
EQUIPPED_CONTAINER_SLOT = 24
KITBAG_SLOTS = 40
DEFAULT_BACKPACK_SLOTS = 40
MAX_ITEM_INTEGER = 2**31 - 1
MAX_BAG_GUID = 2**63 - 1
MAX_BACKPACK_SLOTS_WITH_KITBAG = MAX_ITEM_INTEGER - (KITBAG_SLOTS - 1)
BAG_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_bag (
        guid INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot >= 0),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        UNIQUE (character_id, slot)
    )
"""
BAG_SPLIT_RECEIPTS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_bag_split_receipts (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        request_id TEXT NOT NULL,
        command TEXT NOT NULL,
        response TEXT NOT NULL,
        PRIMARY KEY (character_id, request_id)
    )
"""
KITBAG_SCHEMA = f"""
    CREATE TABLE IF NOT EXISTS global_kitbag (
        guid INTEGER PRIMARY KEY CHECK (guid > 0),
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot >= 0 AND slot < {KITBAG_SLOTS}),
        item_id INTEGER NOT NULL CHECK (item_id BETWEEN 1 AND 2147483647),
        bound INTEGER NOT NULL CHECK (bound IN (0, 1)),
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        UNIQUE (character_id, slot)
    )
"""
COOLDOWN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_bag_cooldowns (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        cooldown_id INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        PRIMARY KEY (character_id, cooldown_id)
    )
"""


@dataclass(frozen=True)
class BagItem:
    max_stack: int
    bound: bool
    restore_resource: str | None = None
    restore_amount: int = 0
    cooldown_id: int = 0
    cooldown_ms: int = 0
    min_level: int = 0
    max_level: int = MAX_ITEM_INTEGER
    pickup_bound: bool | None = None
    can_batch_use: bool = False
    wallet_credit: tuple[int, int] | None = None
    mount_skin: MountSkin | None = None
    discardable: bool = False
    mount_skin_duration_seconds: int = 0
    costume: int | None = None
    costume_visual: int | None = None
    auto_use_category: int | None = None
    pneuma_card: int | None = None
    pneuma_grade: int | None = None
    pneuma_color: int | None = None
    exp_rune_card: int | None = None


@dataclass(frozen=True)
class EquipmentRule:
    slot: int
    min_level: int
    max_level: int
    profession: int
    visual_id: int | None = None
    strength_bonus: int = 0
    physical_attack_bonus: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class EquipmentSetRule:
    item_ids: frozenset[int]
    pieces: int
    strength_bonus: int
    physical_critical_rate_bonus_bp: int = 0


@dataclass(frozen=True)
class RefinementStep:
    material_quantity: int
    min_level: int


@dataclass(frozen=True)
class RefinementRule:
    item_id: int
    material_id: int
    material_quantity: int
    min_level: int
    npc_data_id: int | None = None
    npc_radius: int | None = None
    ladder: tuple[RefinementStep, ...] = ()
    allow_transfer: bool = False
    allow_auto: bool = False
    physical_attack_bonus_by_rank: tuple[int, ...] = ()


@dataclass(frozen=True)
class EquippedContainer:
    item_id: int
    slots: int
    advertise_kitpack: bool = False
    native_sack_slot: bool = False


@dataclass(frozen=True)
class GemSocketRule:
    item_id: int
    gem_id: int
    strength_bonus: int
    min_level: int = 0
    physical_attack_bonus: int = 0
    native_role_slot: bool = False


@dataclass(frozen=True)
class RewardBox:
    """Define two ordered choices for a single box from the backpack."""

    item_id: int
    choices: tuple[int, int]
    quantities: tuple[int, int] = (1, 1)
    allow_stack: bool = False

    def accepts(self, stack, max_stack):
        """Check that the stack belongs to the rule and can supply one box."""
        limit = max_stack if self.allow_stack else 1
        return stack.item_id == self.item_id and 0 < stack.quantity <= limit


FESTIVAL_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_festival_exchanges (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        run_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        count INTEGER NOT NULL CHECK (count > 0),
        PRIMARY KEY (character_id, run_id, item_id)
    )
"""


@dataclass(frozen=True)
class Festival:
    run_id: int
    starts_at: int
    ends_at: int
    offers: dict[int, tuple[int, dict[int, int]]]


def parse_festival(config, items):
    """Validate a timed exchange using catalog items and per-reward limits."""
    if (
        not isinstance(config, dict)
        or config.keys() - {"limit"} != {"run_id", "starts_at", "ends_at", "offers"}
        or not positive_item_integer(config["run_id"])
        or not positive_item_integer(config.get("limit", 10))
        or type(config["starts_at"]) is not int
        or type(config["ends_at"]) is not int
        or not 0 <= config["starts_at"] < config["ends_at"] < 2**53
    ):
        raise ValueError("Invalid festival run")

    def catalog_entries(entries):
        if not isinstance(entries, dict) or not entries:
            raise ValueError("Expected festival item entries")
        for key, value in entries.items():
            if (
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdecimal()
                or str(int(key)) != key
                or int(key) not in items
            ):
                raise ValueError("Unknown festival item")
            yield int(key), value

    offers = {}
    for item, offer in catalog_entries(config["offers"]):
        if not isinstance(offer, dict) or offer.keys() - {"limit"} != {"materials"}:
            raise ValueError("Invalid festival offer")
        limit = offer.get("limit", config.get("limit", 10))
        materials = dict(catalog_entries(offer["materials"]))
        if (
            item in materials
            or not positive_item_integer(limit)
            or not all(map(positive_item_integer, materials.values()))
        ):
            raise ValueError("Invalid festival recipe or limit")
        offers[item] = limit, materials
    return Festival(config["run_id"], config["starts_at"], config["ends_at"], offers)


def _event_time(value):
    """Return integral Unix seconds for an explicit local time and UTC offset."""
    if not value:
        raise ValueError("Festival start and end are required")
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None or timestamp.microsecond:
        raise ValueError("Festival times require a UTC offset and whole seconds")
    return int(timestamp.timestamp())


def resolve_festivals(bag, events):
    """Combine legacy and local exchange runs without overwriting existing rules.

    Args:
        bag: Parsed backpack catalog for this world.
        events: Calendar rules keyed by run ID.

    Returns:
        Validated exchange runs keyed by ID.

    Raises:
        ValueError: A run conflicts with a profile or has unsupported exchange terms.
    """
    runs = {bag.festival.run_id: bag.festival} if bag and bag.festival else {}
    for number, event in events.items():
        if bag is None or number in runs:
            raise ValueError(f"events.{number} requires a bag and a distinct run ID")
        materials = {str(item.id): item.quantity for item in event.materials}
        if len(materials) != len(event.materials):
            raise ValueError(f"events.{number} has duplicate materials")
        offers = {}
        for reward in event.rewards:
            if len(reward.items) != 1:
                raise ValueError(f"events.{number} requires one item per offer")
            item = reward.items[0]
            key = str(item.id)
            if item.quantity != 1 or item.chance is not None or key in offers:
                raise ValueError(f"events.{number} requires a distinct guaranteed single item per offer")
            offers[key] = {"materials": materials}
        config = {
            "run_id": number,
            "starts_at": _event_time(event.start),
            "ends_at": _event_time(event.end),
            "offers": offers,
        }
        if event.limit is not None:
            config["limit"] = event.limit
        runs[number] = parse_festival(config, bag.items)
    return runs


def exchange_festival_item(database, role_id, bag, now, run_id, item_id, *, runs=None):
    """Redeem one offer inside the inventory transaction. Roll back on refusal."""
    run = bag.festival if runs is None else runs.get(run_id)
    if not run or run_id != run.run_id or not run.starts_at <= now < run.ends_at or item_id not in run.offers:
        return None
    limit, materials = run.offers[item_id]
    saved = database.execute(
        """
        INSERT INTO global_festival_exchanges (character_id, run_id, item_id, count) VALUES (?, ?, ?, 1)
        ON CONFLICT (character_id, run_id, item_id) DO UPDATE SET count = count + 1 WHERE count < ?
    """,
        (role_id, run_id, item_id, limit),
    )
    if saved.rowcount != 1:
        return None
    changes = {}
    for material, count in materials.items():
        spent = spend_material(database, role_id, material, count)
        if spent is None:
            return None
        changes.update(spent)
    grant = add_items(database, role_id, bag, item_id, 1)
    return None if grant is None else changes | grant


@dataclass(frozen=True)
class BagProfile:
    slots: int
    items: dict[int, BagItem]
    equipment: dict[int, EquipmentRule] = field(default_factory=dict)
    mount_skins_enabled: bool = False
    refinement: RefinementRule | None = None
    mount_ids_by_fashion: dict[int, int] = field(default_factory=dict)
    chat_frame: bool = False
    equipment_set: EquipmentSetRule | None = None
    container: EquippedContainer | None = None
    gem_socket: GemSocketRule | None = None
    physical_attack_base: tuple[int, int] | None = None
    reward_box: RewardBox | None = None
    auto_sell: dict[int, dict[int, tuple[int, int]]] = field(default_factory=dict)
    festival: Festival | None = None


@dataclass(frozen=True)
class Stack:
    item_id: int
    guid: int
    bound: bool
    quantity: int

    def packet(self):
        return integer(1, self.item_id) + integer(2, self.guid) + integer(3, self.bound) + integer(4, self.quantity)


def positive_item_integer(value):
    return type(value) is int and 0 < value <= MAX_ITEM_INTEGER


def parse_bag(config):
    """Validate a backpack profile and its optional authored upgrades.

    Item entries can opt in to permanent discard independently of binding
    or use effects. An authored timed appearance is a cosmetic use effect.
    Equipped containers can opt in to the client KitPack gate and Sack slot.

    Args:
        config: Backpack settings, a parsed profile, or None to disable the backpack.

    Returns:
        The parsed profile or None for a disabled backpack.

    Raises:
        ValueError: A catalog entry or backpack option is invalid.
    """
    if config is None or isinstance(config, BagProfile):
        return config
    optional = {"refinement", "chat_frame", "container", "gem_socket", "reward_box", "auto_sell", "festival"}
    if not isinstance(config, dict) or config.keys() - optional != {"slots", "items"}:
        raise ValueError("A backpack profile requires slots and items")
    if not positive_item_integer(config["slots"]) or not isinstance(config["items"], dict):
        raise ValueError("Invalid backpack capacity or item catalogue")
    chat_frame = config.get("chat_frame", False)
    if type(chat_frame) is not bool:
        raise ValueError("Invalid backpack chat frame flag")
    items = {}
    costume_visuals = {}
    mount_ids_by_fashion = {}
    required = {"max_stack", "bound"}
    effect_fields = {"restore_hp", "restore_mp", "restore_vigor", "grant_contribution", "mount_skin", "costume"}
    cooldown_fields = {"cooldown_id", "cooldown_ms"}
    levels = {"min_level", "max_level"}
    restorative = (required | cooldown_fields, required | cooldown_fields | levels)
    for key, entry in config["items"].items():
        if not isinstance(key, str) or not key.isascii() or not key.isdecimal():
            raise ValueError("Backpack item IDs must be positive integers")
        item_id = int(key)
        if not positive_item_integer(item_id) or str(item_id) != key:
            raise ValueError("Invalid backpack item ID")
        if not isinstance(entry, dict):
            raise ValueError("A backpack item requires max_stack and bound")
        effect = entry.keys() & effect_fields
        allowed = restorative
        if "restore_vigor" in effect:
            allowed = (required, required | levels)
        elif "grant_contribution" in effect:
            allowed = (required | {"can_batch_use"}, required | {"can_batch_use"} | levels)
        elif effect & {"mount_skin", "costume"}:
            allowed = (required, required | levels)
        item_fields = entry.keys() - {"discardable", "costume_visual"}
        if "costume_visual" in entry and (effect != {"costume"} or not positive_item_integer(entry["costume_visual"])):
            raise ValueError("A costume visual requires a costume and a positive visual ID")
        if item_fields not in (required, required | levels) and (
            len(effect) != 1 or item_fields - effect not in allowed
        ):
            raise ValueError("A backpack item requires max_stack and bound and supports one use effect")
        if not positive_item_integer(entry["max_stack"]) or type(entry["bound"]) is not bool:
            raise ValueError("Invalid backpack item stack limit or binding")
        if type(entry.get("discardable", False)) is not bool:
            raise ValueError("Invalid backpack item discard flag")
        if "can_batch_use" in entry and type(entry["can_batch_use"]) is not bool:
            raise ValueError("Invalid backpack item batch use flag")
        numeric_effects = (effect - {"mount_skin"}) | (entry.keys() & cooldown_fields)
        if not all(positive_item_integer(entry[key]) for key in numeric_effects):
            raise ValueError("Invalid item effect amount or cooldown")
        if "min_level" in entry and (
            type(entry["min_level"]) is not int
            or not positive_item_integer(entry["max_level"])
            or not 0 <= entry["min_level"] <= entry["max_level"]
        ):
            raise ValueError("Invalid backpack item level limits")
        if effect == {"mount_skin"}:
            cosmetic = entry["mount_skin"]
            if (
                not isinstance(cosmetic, dict)
                or cosmetic.keys() - {"mount_id"} != {"fashion_id", "color_id", "duration_seconds"}
                or not positive_item_integer(cosmetic["fashion_id"])
                or type(cosmetic["color_id"]) is not int
                or not 0 <= cosmetic["color_id"] < FASHION_COLOR_SLOTS
                or not positive_item_integer(cosmetic["duration_seconds"])
            ):
                raise ValueError("Invalid authored timed mount appearance")
            properties = {key: value for key, value in entry.items() if key != "mount_skin"}
            if "mount_id" in cosmetic:
                mount_id = cosmetic["mount_id"]
                if (
                    not positive_item_integer(mount_id)
                    or mount_ids_by_fashion.setdefault(cosmetic["fashion_id"], mount_id) != mount_id
                ):
                    raise ValueError("Invalid or conflicting mount ID")
            skin = MountSkin(cosmetic["fashion_id"], 0, cosmetic["color_id"], 1)
            items[item_id] = BagItem(
                **properties, mount_skin=skin, mount_skin_duration_seconds=cosmetic["duration_seconds"]
            )
        elif effect == {"costume"}:
            if "costume_visual" in entry:
                visual = entry["costume_visual"]
                if costume_visuals.setdefault(entry["costume"], visual) != visual:
                    raise ValueError("A costume has conflicting visual IDs")
            items[item_id] = BagItem(**entry)
        elif effect:
            (field,) = effect
            properties = {key: value for key, value in entry.items() if key != field}
            resource = "contribution" if field == "grant_contribution" else field.removeprefix("restore_")
            items[item_id] = BagItem(**properties, restore_resource=resource, restore_amount=entry[field])
        else:
            items[item_id] = BagItem(**entry)
    refinement = parse_refinement_rule(config["refinement"], items) if "refinement" in config else None
    gem_socket = parse_gem_socket_rule(config["gem_socket"], items) if "gem_socket" in config else None
    container = None
    equipment = {}
    if "container" in config:
        rule = config["container"]
        if (
            not isinstance(rule, dict)
            or rule.keys() - {"advertise_kitpack", "native_sack_slot"} != {"item_id", "slots"}
            or not all(positive_item_integer(rule[key]) for key in ("item_id", "slots"))
        ):
            raise ValueError("An equipped container needs an item ID and a positive capacity")
        item = items.get(rule["item_id"])
        if item != BagItem(1, True) and not (rule.get("native_sack_slot") is True and item == BagItem(1, False)):
            raise ValueError("Only a native Sack may be an unbound single-stack container")
        if type(rule.get("advertise_kitpack", False)) is not bool:
            raise ValueError("The equipped container KitPack advertisement must be boolean")
        if type(rule.get("native_sack_slot", False)) is not bool:
            raise ValueError("The equipped container native Sack slot flag must be boolean")
        container = EquippedContainer(**rule)
        equipment[container.item_id] = EquipmentRule(EQUIPPED_CONTAINER_SLOT, 0, MAX_ITEM_INTEGER, -1)
    reward_box = parse_reward_box(config["reward_box"], items) if "reward_box" in config else None
    return BagProfile(
        config["slots"],
        items,
        equipment=equipment,
        refinement=refinement,
        chat_frame=chat_frame,
        mount_skins_enabled=any(item.mount_skin for item in items.values()),
        container=container,
        mount_ids_by_fashion=mount_ids_by_fashion,
        gem_socket=gem_socket,
        reward_box=reward_box,
        festival=parse_festival(config["festival"], items) if "festival" in config else None,
        auto_sell=parse_sale_prices(config.get("auto_sell", {}), items),
    )


def parse_sale_prices(config, items):
    """Validate opt-in net prices and level gates for each automatic sale destination."""
    if not isinstance(config, dict) or config.keys() - {"market", "pavilion"}:
        raise ValueError("Invalid automatic sale destination")
    prices = {}
    for shop, name in enumerate(("market", "pavilion")):
        if name not in config:
            continue
        offers = config[name]
        if not isinstance(offers, dict) or not offers:
            raise ValueError("Automatic sales require item prices")
        prices[shop] = {}
        for key, rule in offers.items():
            if (
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdecimal()
                or key.startswith("0")
                or int(key) not in items
                or not isinstance(rule, dict)
                or rule.keys() != {"price", "min_level"}
                or not all(positive_item_integer(value) for value in rule.values())
            ):
                raise ValueError("Invalid automatic sale item, price or level")
            prices[shop][int(key)] = rule["price"], rule["min_level"]
    return prices


def parse_reward_box(config, items):
    """Validate the authored box and its two ordered reward choices.

    Args:
        config: Box item ID and choice item IDs in client table order.
        items: Parsed item catalogue for the bag.

    Returns:
        A single-use reward box rule.

    Raises:
        ValueError: The box, choice items or stack option are invalid.
    """
    if not isinstance(config, dict) or config.keys() - {"quantities", "allow_stack"} != {"item_id", "choices"}:
        raise ValueError("A reward box requires an item ID and two choices")
    item_id, choices = config["item_id"], config["choices"]
    allow_stack = config.get("allow_stack", False)
    if type(allow_stack) is not bool:
        raise ValueError("A reward box stack option must be a boolean")
    if not positive_item_integer(item_id) or (item := items.get(item_id)) is None:
        raise ValueError("A reward box needs a configured backpack item")
    plain = (
        BagItem(
            item.max_stack,
            item.bound,
            min_level=item.min_level,
            max_level=item.max_level,
            pickup_bound=item.pickup_bound,
        )
        if allow_stack
        else BagItem(1, item.bound)
    )
    if item != plain:
        raise ValueError("A reward box requires a plain item with an explicitly allowed stack limit")
    if (
        not isinstance(choices, list)
        or len(choices) != 2
        or not all(positive_item_integer(choice) and choice != item_id and choice in items for choice in choices)
        or choices[0] == choices[1]
    ):
        raise ValueError("A reward box needs two distinct configured reward items")
    quantities = config.get("quantities", [1, 1])
    if not isinstance(quantities, list) or len(quantities) != 2 or not all(map(positive_item_integer, quantities)):
        raise ValueError("A reward box needs two positive reward quantities")
    return RewardBox(item_id, tuple(choices), tuple(quantities), allow_stack)


def parse_refinement_rule(config, items):
    """Validate an authored rank ladder for an eligible target and material.

    Args:
        config: First-rank requirements and optional higher ranks, NPC, or bonuses.
        items: Parsed backpack catalog for the authored profile.

    Returns:
        The configured rule up to the last authored rank.

    Raises:
        ValueError: The rule is malformed or its items cannot be used.
    """
    step_fields = {"material_quantity", "min_level"}
    fields = {"item_id", "material_id"} | step_fields
    npc_fields = {"npc_data_id", "npc_radius"}
    optional = {"ladder", "allow_transfer", "allow_auto", "physical_attack_bonus_by_rank"}
    if not isinstance(config, dict) or config.keys() - optional not in (fields, fields | npc_fields):
        raise ValueError("Invalid backpack refinement rule")
    allow_transfer = config.get("allow_transfer", False)
    allow_auto = config.get("allow_auto", False)
    base = {key: value for key, value in config.items() if key not in optional}
    if (
        type(allow_transfer) is not bool
        or type(allow_auto) is not bool
        or not all(map(positive_item_integer, base.values()))
    ):
        raise ValueError("Invalid backpack refinement rule")
    ladder = []
    if "ladder" in config:
        steps = config["ladder"]
        if not isinstance(steps, list) or not 1 <= len(steps) < MAX_ITEM_INTEGER:
            raise ValueError("Invalid backpack refinement ladder")
        for step in steps:
            if (
                not isinstance(step, dict)
                or step.keys() != step_fields
                or not all(map(positive_item_integer, step.values()))
            ):
                raise ValueError("Invalid backpack refinement step")
            ladder.append(RefinementStep(**step))
    attack_bonuses = config.get("physical_attack_bonus_by_rank", ())
    if "physical_attack_bonus_by_rank" in config and (
        not isinstance(attack_bonuses, list)
        or len(attack_bonuses) != 1 + len(ladder)
        or any(type(bonus) is not int or not 0 <= bonus <= MAX_ITEM_INTEGER for bonus in attack_bonuses)
    ):
        raise ValueError("Refinement physical attack requires one nonnegative bonus per rank")
    rule = RefinementRule(
        **base,
        ladder=tuple(ladder),
        allow_transfer=allow_transfer,
        allow_auto=allow_auto,
        physical_attack_bonus_by_rank=tuple(attack_bonuses),
    )
    item = items.get(rule.item_id)
    if (
        item is None
        or not item.bound
        or item.max_stack != 1
        or rule.material_id == rule.item_id
        or rule.material_id not in items
    ):
        raise ValueError("Refinement requires a bound single item and a different catalog material")
    return rule


def parse_gem_socket_rule(config, items):
    """Validate one socket and its authored eligibility and bonuses.

    Args:
        config: Socket target, gem, strength bonus, and optional minimum level and attack bonus.
        items: Parsed backpack catalog for the authored profile.
    Returns:
        The validated single socket rule.
    Raises:
        ValueError: The rule is malformed or refers to incompatible items.
    """
    required = {"item_id", "gem_id", "strength_bonus"}
    optional = {"min_level", "physical_attack_bonus", "native_role_slot"}
    if (
        not isinstance(config, dict)
        or not required <= config.keys() <= required | optional
        or not all(positive_item_integer(config[key]) for key in ("item_id", "gem_id"))
    ):
        raise ValueError("Invalid gem socket rule")
    native = config.get("native_role_slot", False)
    strength = config["strength_bonus"]
    if type(native) is not bool or not (
        type(strength) is int and strength == 0 if native else positive_item_integer(strength)
    ):
        raise ValueError("Invalid gem socket strength bonus or native mode")
    min_level = config.get("min_level", 0)
    if type(min_level) is not int or not 0 <= min_level <= MAX_ITEM_INTEGER:
        raise ValueError("Invalid gem socket minimum level")
    attack_bonus = config.get("physical_attack_bonus", 0)
    if type(attack_bonus) is not int or not 0 <= attack_bonus <= MAX_ITEM_INTEGER:
        raise ValueError("Invalid gem socket physical attack bonus")
    if native and (min_level != 15 or attack_bonus != 18):
        raise ValueError("Native gem socket requires the known level 15 and attack bonus 18")
    rule = GemSocketRule(**config)
    item, gem = items.get(rule.item_id), items.get(rule.gem_id)
    if (
        item is None
        or not item.bound
        or item.max_stack != 1
        or gem is None
        or not gem.bound
        or rule.gem_id == rule.item_id
    ):
        raise ValueError("Gem socket requires a bound single equipment item and a different bound gem")
    return rule


def kitbag_items_from_catalog(path):
    """Read the Global KitBagItem JD IDs from the existing APK catalogue export."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        if rows.fieldnames != ["table", "variant", "id"]:
            raise ValueError("Invalid APK row-identifiers catalogue")
        items = frozenset(int(row["id"]) for row in rows if (row["table"], row["variant"]) == ("KitBagItem", "JD"))
    if not items or not all(map(positive_item_integer, items)):
        raise ValueError("The APK catalogue requires positive KitBagItem JD IDs")
    return items


def load_bag(database, role_id, *, kitbag=False):
    table = "global_kitbag" if kitbag else "global_bag"
    return {
        slot: Stack(item_id, guid, bool(bound), quantity)
        for slot, item_id, guid, bound, quantity in database.execute(
            f"""
                SELECT slot, item_id, guid, bound, quantity FROM {table}
                WHERE character_id = ? ORDER BY slot
            """,
            (role_id,),
        )
    }


def backpack_sort_request(payload):
    """Return auto-use categories and explicit sale consent, or None for unsupported options."""
    request = varint_request(BagSort, payload)
    if request is None:
        return None
    categories = set(request.auto_use_item_type)
    if (
        len(categories) != len(request.auto_use_item_type)
        or not request.HasField("pack_type")
        or request.pack_type != BACKPACK
        or request.op_type != 1
        or not request.HasField("auto_sell_type")
        or request.auto_sell_type not in (-1, 0, 1)
        or not categories
        <= {
            AUTO_USE_SILVER,
            AUTO_USE_SPIRIT,
            AUTO_USE_CONTRIBUTION,
            AUTO_USE_HONOR,
            AUTO_USE_PAPERCLIP,
            AUTO_USE_LOW_GRADE_SHARDS,
            AUTO_USE_EXP_RUNES,
            AUTO_USE_BOUNTY,
            AUTO_USE_DRAGON_TREASURE,
            AUTO_USE_REPUTATION,
            AUTO_USE_INGOTS,
            AUTO_USE_A_SHARDS,
            AUTO_USE_ARTIFACT_SHARDS,
            AUTO_USE_RANK_ONE,
            AUTO_USE_TALISMAN_SHARDS,
            AUTO_USE_MANUAL_PAGES,
            global_study_bag.CATEGORY,
        }
    ):
        return None
    return categories, request.auto_sell_type == 1


def sort_bag(database, role_id):
    """Compact whole stacks by item ID inside the caller's write transaction.

    Stage stacks in temporary slots before writing final positions to avoid
    unique slot conflicts. Both batches must update every moved stack.

    Args:
        database: Connection in the transaction recording the sort.
        role_id: Character who owns the backpack.

    Returns:
        Changed slots mapped to their new stacks or None for vacated slots.

    Raises:
        IntegrityError: A batch did not update every moved stack.
    """
    before = load_bag(database, role_id)
    ordered = sorted(before.values(), key=lambda stack: stack.item_id)
    after = dict(enumerate(ordered))
    changes = {slot: after.get(slot) for slot in before.keys() | after.keys() if before.get(slot) != after.get(slot)}
    if not changes:
        return changes

    moves = [(slot, stack.guid) for slot, stack in changes.items() if stack is not None]
    temporary_slot = max(before) + 1
    update = "UPDATE global_bag SET slot = ? WHERE character_id = ? AND guid = ?"
    staged = database.executemany(
        update, ((temporary_slot + index, role_id, guid) for index, (_, guid) in enumerate(moves))
    )
    if staged.rowcount != len(moves):
        raise IntegrityError("Could not stage all backpack stacks for sorting")
    placed = database.executemany(update, ((slot, role_id, guid) for slot, guid in moves))
    if placed.rowcount != len(moves):
        raise IntegrityError("Could not place all sorted backpack stacks")
    return changes


def stack_request_guid(payload):
    """Read a backpack stack GUID from a single-field request.

    Args:
        payload: Encoded request containing only a stack GUID.

    Returns:
        The requested GUID or None if the request has an invalid shape.
    """
    request = varint_request(SelectedBagStack, payload)
    if request is not None and 0 < request.item_guid < 2**63:
        return request.item_guid
    return None


def merge_stacks(database, role_id, profile, guid, *, destination_guid=None):
    """Merge a fitting pair and keep the recipient's identity.

    Both slot writes must succeed in the caller's transaction before the
    result can be sent to the client.

    Args:
        database: Connection in the transaction recording the merge.
        role_id: Character who owns both stacks.
        profile: Backpack catalogue with the stack limit.
        guid: Selected stack's GUID.
        destination_guid: Matching recipient in an active slot for the local operation.
            Without it, use the existing automatic bound-stack selection.

    Returns:
        Changed slots, or None if the selected stack cannot be merged.

    Raises:
        IntegrityError: A validated slot write did not affect exactly one row.
    """
    occupied = load_bag(database, role_id)
    selected_slot, selected = next(
        ((slot, stack) for slot, stack in occupied.items() if stack.guid == guid), (None, None)
    )
    if selected is None or (item := profile.items.get(selected.item_id)) is None:
        return None
    if selected.quantity >= item.max_stack:
        return None
    if destination_guid is None:
        partial = [
            (slot, stack)
            for slot, stack in occupied.items()
            if stack.item_id == selected.item_id and stack.quantity < item.max_stack
        ]
        if len(partial) != 2:
            return None
        first, second = partial
        if first[1].bound == second[1].bound:
            return None
        (recipient_slot, recipient), (donor_slot, donor) = (first, second) if first[1].bound else (second, first)
    else:
        recipient_slot, recipient = next(
            ((slot, stack) for slot, stack in occupied.items() if stack.guid == destination_guid), (None, None)
        )
        if (
            recipient is None
            or not 0 <= recipient_slot < profile.slots
            or recipient_slot == selected_slot
            or recipient.item_id != selected.item_id
            or recipient.bound != selected.bound
        ):
            return None
        donor_slot, donor = selected_slot, selected
    quantity = recipient.quantity + donor.quantity
    if quantity > item.max_stack:
        return None

    updated = database.execute(
        "UPDATE global_bag SET quantity = ? WHERE character_id = ? AND guid = ?", (quantity, role_id, recipient.guid)
    )
    if updated.rowcount != 1:
        raise IntegrityError("Could not update the merge recipient stack")
    removed = database.execute("DELETE FROM global_bag WHERE character_id = ? AND guid = ?", (role_id, donor.guid))
    if removed.rowcount != 1:
        raise IntegrityError("Could not remove the merge donor stack")
    global_resale.restrict(database, recipient.guid, global_resale.deadline(database, donor.guid))
    return {recipient_slot: Stack(recipient.item_id, recipient.guid, recipient.bound, quantity), donor_slot: None}


def resize_message(slots, *, pack_type=BACKPACK):
    return integer(1, 0) + integer(2, slots) + integer(3, pack_type)


def item_message(slot, stack, *, pack_type=BACKPACK, refinement_level=None, fate_positions=None):
    """Encode a slot update with optional saved rank and Fate positions.

    Args:
        slot: Zero-based slot in the pack.
        stack: Occupied item stack, or None to clear the slot.
        pack_type: Client pack identifier.
        refinement_level: Rank to send, including zero to clear an existing rank.
        fate_positions: Encoded positions for all three Fate presets, or None for other items.

    Returns:
        Serialized item update payload.
    """
    item = stack if stack is not None else Stack(-1, 0, False, 0)
    payload = item.packet()
    if stack is not None and fate_positions is not None:
        payload += b"".join(integer(field, position) for field, position in enumerate(fate_positions, 6))
    if stack is not None and refinement_level is not None:
        payload += integer(14, refinement_level)
    return integer(1, pack_type) + integer(2, slot) + blob(3, payload) + integer(4, 0)


def item_use_arguments(payload):
    """Read the GUID and quantity for a direct backpack use request."""
    request = varint_request(BagUse, payload)
    if (
        request is not None
        and request.HasField("pack_type")
        and request.pack_type == BACKPACK
        and 0 < request.item_guid < 2**63
        and positive_item_integer(request.item_count)
        and not request.quick_same_item
    ):
        return request.item_guid, request.item_count
    return None


def reward_box_exchange_arguments(payload):
    """Decode the single-box exchange and its one selected option.

    Args:
        payload: Encoded box GUID, exchange count and selected index.

    Returns:
        Box GUID and choice index, or None for an unsupported request.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    guid, choice = values.get(1, 0), values.get(3)
    if len(fields) == 3 and 0 < guid <= MAX_BAG_GUID and values.get(2) == 1 and choice in (0, 1):
        return guid, choice


def cooldown_message(cooldown_id, milliseconds):
    return integer(1, cooldown_id) + integer(2, milliseconds)


def load_cooldowns(database, role_id, now_ms):
    return database.execute(
        """
        SELECT cooldown_id, expires_at - ? FROM global_bag_cooldowns
        WHERE character_id = ? AND expires_at > ? ORDER BY cooldown_id
    """,
        (now_ms, role_id, now_ms),
    ).fetchall()


def owned_bag_stack(database, role_id, guid):
    """Find a stack in the selected role's ordinary backpack.

    Args:
        database: Connection used for the current inventory operation.
        role_id: Character who must own the stack.
        guid: Requested stack GUID.

    Returns:
        The slot and stack, or None if the request does not address this bag.
    """
    entry = database.execute(
        """
        SELECT slot, item_id, bound, quantity FROM global_bag WHERE character_id = ? AND guid = ?
    """,
        (role_id, guid),
    ).fetchone()
    if entry is not None:
        slot, item_id, bound, quantity = entry
        return slot, Stack(item_id, guid, bool(bound), quantity)
    return None


def item_for_use(database, role, profile, guid, count, *, additional_item_ids=(), batch_item_id=None):
    """Return a selected backpack stack with an eligible use effect.

    Args:
        database: Connection used for the item transaction.
        role: Saved character who is using the item.
        profile: Backpack catalogue with use and level requirements.
        guid: Requested stack GUID.
        count: Quantity to use from the stack.
        additional_item_ids: Profile-owned item IDs with a separate authored use effect.
        batch_item_id: Optional profile item with a batch effect handled by the caller.

    Returns:
        Slot, stack, and effect rule, or None if the request is ineligible.
    """
    if (selected := owned_bag_stack(database, role["id"], guid)) is None:
        return None
    slot, stack = selected
    item = profile.items.get(stack.item_id)
    if item is None or not item.min_level <= role["level"] <= item.max_level or not 0 < count <= stack.quantity:
        return None
    if stack.item_id == batch_item_id:
        return slot, stack, item
    if (profile.chat_frame and stack.item_id == CHAT_FRAME_ITEM) or stack.item_id in additional_item_ids:
        return (slot, stack, item) if count == 1 else None
    if (
        item.restore_resource is None
        and item.wallet_credit is None
        and item.mount_skin is None
        and item.costume is None
        and item.exp_rune_card is None
    ):
        return None
    if count != 1 and item.restore_resource != "vigor" and not item.can_batch_use:
        return None
    return slot, stack, item


def consume_item_stack(database, role_id, slot, stack, count):
    """Remove a validated amount from a backpack stack in the caller's write transaction."""
    remaining = stack.quantity - count
    if remaining:
        write = database.execute(
            "UPDATE global_bag SET quantity = ? WHERE character_id = ? AND guid = ?", (remaining, role_id, stack.guid)
        )
    else:
        write = database.execute("DELETE FROM global_bag WHERE character_id = ? AND guid = ?", (role_id, stack.guid))
    if write.rowcount != 1:
        raise IntegrityError("Could not consume the validated backpack stack")
    return {slot: Stack(stack.item_id, stack.guid, stack.bound, remaining) if remaining else None}


def redeem_reward_box(database, role_id, profile, slot, stack, choice):
    """Spend one selected box and grant the chosen reward in a write transaction.

    The caller must roll back a refused redemption. On success, return the
    changed backpack slots, including the original GUID for any remaining boxes.
    """
    box = profile.reward_box
    if (
        box is None
        or type(choice) is not int
        or not 0 <= choice < len(box.choices)
        or not box.accepts(stack, profile.items[box.item_id].max_stack)
    ):
        return None
    consumed = consume_item_stack(database, role_id, slot, stack, 1)
    rewards = add_items(database, role_id, profile, box.choices[choice], box.quantities[choice])
    return None if rewards is None else consumed | rewards


def spend_material(database, role_id, item_id, cost, *, selected=None):
    """Spend the profile's material without committing the caller's transaction.

    Args:
        database: World database in the caller's write transaction.
        role_id: Character whose backpack is charged.
        item_id: Configured material identifier.
        cost: Required positive quantity.
        selected: Optional exact backpack GUID and amount pairs to charge.

    Returns:
        Updated backpack slots, or None if the balance is insufficient.

    Raises:
        IntegrityError: A validated material spend was not saved.
    """
    if selected is not None:
        ordered = dict(selected)
        if (
            len(ordered) != len(selected)
            or sum(ordered.values()) != cost
            or not all(map(positive_item_integer, ordered.values()))
        ):
            return None
        sources = []
        for guid, quantity in ordered.items():
            owned = owned_bag_stack(database, role_id, guid)
            if owned is None or owned[1].item_id != item_id or quantity > owned[1].quantity:
                return None
            sources.append((*owned, quantity))
        changed = {}
        for slot, stack, quantity in sources:
            changed.update(consume_item_stack(database, role_id, slot, stack, quantity))
        return changed
    stacks = [(slot, stack) for slot, stack in load_bag(database, role_id).items() if stack.item_id == item_id]
    if sum(stack.quantity for _, stack in stacks) < cost:
        return None
    changed = {}
    for slot, stack in stacks:
        quantity = min(cost, stack.quantity)
        changed.update(consume_item_stack(database, role_id, slot, stack, quantity))
        cost -= quantity
        if not cost:
            break
    return changed


def consume_restorative(database, role, slot, stack, item, count, now_ms):
    """Consume an item with a resource effect inside the caller's write transaction."""
    role_id = role["id"]
    resource = item.restore_resource
    if resource not in role.keys():
        return None
    current, maximum = role[resource], role[f"max_{resource}"]
    value = current + item.restore_amount * count
    if current >= maximum or (resource in ("vigor", "contribution") and value > maximum):
        return None
    if item.cooldown_id:
        cooldown = database.execute(
            """
            INSERT INTO global_bag_cooldowns (character_id, cooldown_id, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT (character_id, cooldown_id) DO UPDATE SET expires_at = excluded.expires_at
            WHERE expires_at <= ?
        """,
            (role_id, item.cooldown_id, now_ms + item.cooldown_ms, now_ms),
        )
        if not cooldown.rowcount:
            return None
    return consume_item_stack(database, role_id, slot, stack, count), min(value, maximum)


def reserve_bag_guids(database, count=0):
    """Reserve unique stack IDs in a write transaction, including optional Knapsack stacks."""
    (high_water,) = database.execute("""
        SELECT max(COALESCE((SELECT seq FROM sqlite_sequence WHERE name='global_bag'), 0),
                   COALESCE((SELECT max(guid) FROM global_bag), 0))
    """).fetchone()
    if database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='global_kitbag'").fetchone():
        high_water = max(high_water, database.execute("SELECT coalesce(max(guid), 0) FROM global_kitbag").fetchone()[0])
    reserved = high_water + count
    if reserved > MAX_BAG_GUID:
        return None
    if reserved:
        updated = database.execute("UPDATE sqlite_sequence SET seq=? WHERE name='global_bag'", (reserved,))
        if not updated.rowcount:
            database.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('global_bag', ?)", (reserved,))
    return iter(range(high_water + 1, reserved + 1))


def can_allocate_bag_guids(database, count):
    """Check whether the backpack sequence has enough identifiers left.

    Args:
        database: SQLite connection in the caller's write transaction.
        count: Number of new backpack stacks to allocate.

    Returns:
        Whether all requested identifiers fit the SQLite sequence.
    """
    return (
        database.execute(
            "SELECT 1 FROM sqlite_sequence WHERE name='global_bag' AND seq > ?", (MAX_BAG_GUID - count,)
        ).fetchone()
        is None
    )


def move_bag_stack(database, role_id, profile, guid, destination_slot):
    """Move a complete owned backpack stack to an empty slot.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Owner of the source and destination slots.
        profile: Profile supplying the ordinary backpack capacity.
        guid: Identifier of the stack to move.
        destination_slot: Requested zero-based slot for the stack.

    Returns:
        Source and destination updates, or None on refusal.

    Raises:
        IntegrityError: A validated slot write did not affect exactly one row.
    """
    if not 0 <= destination_slot < profile.slots or (origin := owned_bag_stack(database, role_id, guid)) is None:
        return None
    source_slot, stack = origin
    if (
        source_slot >= profile.slots
        or database.execute(
            """
        SELECT 1 FROM global_bag WHERE character_id = ? AND slot = ?
    """,
            (role_id, destination_slot),
        ).fetchone()
        is not None
    ):
        return None
    saved = database.execute(
        """
        UPDATE global_bag SET slot = ? WHERE character_id = ? AND guid = ?
    """,
        (destination_slot, role_id, guid),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the backpack stack position")
    return {source_slot: None, destination_slot: stack}


def split_stack(database, role_id, profile, guid, quantity, destination_slot):
    """Split an owned backpack stack into one empty slot in the caller's transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        role_id: Owner of the source and destination slots.
        profile: Backpack capacity and item catalogue.
        guid: Identifier of the original stack.
        quantity: Number of units to separate.
        destination_slot: Requested zero-based slot for the new stack.

    Returns:
        The two modified slots and their stacks, or None on refusal.

    Raises:
        IntegrityError: A validated item write did not affect exactly one row.
    """
    slots = load_bag(database, role_id)
    if not 0 <= destination_slot < profile.slots or destination_slot in slots:
        return None
    origin = next(((slot, stack) for slot, stack in slots.items() if stack.guid == guid), None)
    if origin is None:
        return None
    slot, stack = origin
    item = profile.items.get(stack.item_id)
    if (
        slot >= profile.slots
        or item is None
        or not 0 < quantity < stack.quantity
        or max(quantity, stack.quantity - quantity) > item.max_stack
        or not can_allocate_bag_guids(database, 1)
    ):
        return None

    changes = consume_item_stack(database, role_id, slot, stack, quantity)
    inserted = database.execute(
        """
        INSERT INTO global_bag (character_id, slot, item_id, bound, quantity)
        VALUES (?, ?, ?, ?, ?)
    """,
        (role_id, destination_slot, stack.item_id, stack.bound, quantity),
    )
    if inserted.rowcount != 1:
        raise IntegrityError("Could not save the separated backpack stack")
    global_resale.restrict(database, inserted.lastrowid, global_resale.deadline(database, guid))
    changes[destination_slot] = Stack(stack.item_id, inserted.lastrowid, stack.bound, quantity)
    return changes


def restore_sack(database, role_id, bag, item_id, source_guid, *, bound=False):
    """Restore a transferred empty Sack without assigning it a new identity."""
    if not 0 < source_guid <= MAX_BAG_GUID:
        return None
    locations = {
        "global_bag",
        "global_equipment",
        "global_depot",
        "global_account_storage",
        "global_guild_storage",
        "global_kitbag",
        "global_equipped_container",
    }
    tables = {name for (name,) in database.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    for table in locations & tables:
        if database.execute(f"SELECT 1 FROM {table} WHERE guid = ?", (source_guid,)).fetchone():
            return None
    occupied = load_bag(database, role_id)
    slot = next((i for i in range(bag.slots) if i not in occupied), None)
    if slot is None:
        return None
    saved = database.execute(
        """
        INSERT INTO global_bag (guid, character_id, slot, item_id, bound, quantity) VALUES (?, ?, ?, ?, ?, 1)
    """,
        (source_guid, role_id, slot, item_id, bound),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not restore the transferred Sack")
    return {slot: Stack(item_id, source_guid, bool(bound), 1)}


def add_items(database, role_id, profile, item_id, quantity, *, bound=None, kitbag=False):
    """Add an entire grant inside the caller's write transaction if it fits."""
    result = store_items(database, role_id, profile, item_id, quantity, bound=bound, kitbag=kitbag)
    return result[0] if result is not None else None


def store_items(database, role_id, profile, item_id, quantity, *, bound=None, kitbag=False, partial=False):
    """Plan a deposit before writing stacks in the caller's transaction.

    Args:
        database: Writable inventory connection.
        role_id: Inventory owner.
        profile: Capacity and stack limits.
        item_id: Configured item to deposit.
        quantity: Positive number of units to place.
        bound: Binding override, or None for the configured binding.
        kitbag: Whether to use the secondary inventory.
        partial: Allow a nonempty prefix if the caller preserves the balance.

    Returns:
        Changed slots and unplaced quantity, or None if no deposit is possible.

    Raises:
        IntegrityError: A planned change did not affect exactly one row.
    """
    item = profile.items[item_id]
    limit = item.max_stack
    capacity = KITBAG_SLOTS if kitbag else profile.slots
    if bound is None:
        bound = item.bound
    occupied = load_bag(database, role_id, kitbag=kitbag)
    merges = (
        (slot, stack)
        for slot, stack in occupied.items()
        if slot < capacity and stack.item_id == item_id and stack.bound == bound and stack.quantity < limit
    )
    empty = ((slot, None) for slot in range(capacity) if slot not in occupied)
    pending = []
    for slot, stack in chain(merges, empty):
        current = stack.quantity if stack is not None else 0
        added = min(quantity, limit - current)
        pending.append((slot, stack, current + added))
        quantity -= added
        if not quantity:
            break
    if not pending or (quantity and not partial):
        return None

    guids = None
    if new_stacks := sum(stack is None for _, stack, _ in pending):
        if kitbag:
            guids = reserve_bag_guids(database, new_stacks)
            if guids is None:
                return None
        elif not can_allocate_bag_guids(database, new_stacks):
            return None

    table = "global_kitbag" if kitbag else "global_bag"
    updated = {}
    for slot, stack, count in pending:
        if stack is None:
            result = database.execute(
                f"""
                INSERT INTO {table} (guid, character_id, slot, item_id, bound, quantity)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (next(guids) if guids is not None else None, role_id, slot, item_id, bound, count),
            )
            guid = result.lastrowid
        else:
            guid = stack.guid
            result = database.execute(f"UPDATE {table} SET quantity = ? WHERE guid = ?", (count, guid))
        if result.rowcount != 1:
            raise IntegrityError("Could not apply the validated item grant")
        updated[slot] = Stack(item_id, guid, bound, count)
    return updated, quantity

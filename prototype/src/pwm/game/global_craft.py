"""Ordinary gathering and production for the Global lab client."""

import random
from dataclasses import dataclass, field, replace

from pwm.db import craft
from pwm.db import missions as mission_store
from pwm.db.craft import contribution_balance as contribution_balance
from pwm.db.craft import craft_state as craft_state
from pwm.db.craft import initialize_craft as initialize_craft
from pwm.db.craft import initialize_craft_ranks as initialize_craft_ranks
from pwm.db.craft import save_craft_contribution as save_craft_contribution
from pwm.db.craft import save_craft_state as save_craft_state
from pwm.db.craft import source_available as source_available
from pwm.game.global_inventory import add_items, consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type

GATHER = 12377
MAKE = 12125
CREATE_GATHER = 12143
DELETE_GATHER = 10161
LIFE_SKILL_LEVELS = 12331
LIFE_SKILL_COUNT = 12062
LIFE_SKILL_LEVEL_UP = 12358
LIFE_SKILL_LEVEL_UP_RESULT = 10724
FISHING = 1
HERB_GATHERING = 2
COOKING = 11
PRODUCT_DRUG = 12
LUCKY_STAR = 21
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
    skill_type: int = HERB_GATHERING

    def spawn_packet(self):
        """Advertise this gather point in its configured group position.

        Returns:
            An encoded availability and richness update.
        """
        preceding = [False] * self.index
        return command_type(CREATE_GATHER)(
            f1=self.pos_id, f2=[*preceding, self.rich], f3=[*preceding, True]
        ).SerializeToString()

    def point_packet(self):
        """Identify the single gather point that disappeared.

        Returns:
            A serialized removal notification.
        """
        return command_type(DELETE_GATHER)(f1=self.pos_id, f2=self.index).SerializeToString()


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
    additional_recipes: tuple[Recipe, ...] = ()
    vigor_cap: int | None = None
    additional_sources: tuple[GatherSource, ...] = ()
    fishing_level: int | None = None
    lucky_level: int | None = None

    @property
    def sources(self):
        """Return the original resource group and the additional configured groups."""
        return (self.source, *self.additional_sources)

    @property
    def recipes(self):
        """Return the original recipe followed by any additional products."""
        return (self.recipe, *self.additional_recipes)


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
        if (
            str(row_id) != key
            or skill not in (FISHING, HERB_GATHERING, COOKING, PRODUCT_DRUG, LUCKY_STAR)
            or level == 0
        ):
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


def parse_recipe(config, bag):
    """Validate a recipe, its unbound ingredient and optional extra output.

    Args:
        config: Production rule selected by the native product ID.
        bag: Backpack catalog holding the material and every output.

    Returns:
        A recipe supported by Cooking or Potion Alchemy.

    Raises:
        ValueError: A recipe or referenced item is incompatible with production.
    """
    try:
        recipe = Recipe(**config)
    except TypeError as error:
        raise ValueError("Invalid production recipe") from error
    if not all(
        map(
            positive_item_integer,
            (
                recipe.item_id,
                recipe.quantity,
                recipe.material_id,
                recipe.material_quantity,
                recipe.vigor,
                recipe.skill_level,
            ),
        )
    ):
        raise ValueError("Invalid recipe amounts or requirements")
    if type(recipe.skill_type) is not int or recipe.skill_type not in (COOKING, PRODUCT_DRUG):
        raise ValueError("The recipe requires Cooking or Potion Alchemy")
    if (
        bag is None
        or recipe.item_id == recipe.material_id
        or not {recipe.item_id, recipe.material_id} <= bag.items.keys()
        or bag.items[recipe.material_id].bound
    ):
        raise ValueError("Crafting requires a backpack with ordinary material and a different product")
    if recipe.byproduct is None:
        return recipe
    try:
        byproduct = Byproduct(**recipe.byproduct)
    except TypeError as error:
        raise ValueError("Invalid recipe byproduct profile") from error
    if byproduct.item_id not in bag.items:
        raise ValueError("The recipe byproduct must be present in the backpack profile")
    return replace(recipe, byproduct=byproduct)


def parse_source(config, bag):
    """Load one native gathering group and check its configured inventory output."""
    try:
        source = GatherSource(**config)
    except TypeError as error:
        raise ValueError("Invalid gathering profile") from error
    if (
        not all(
            map(
                positive_item_integer,
                (
                    source.scene_class,
                    source.pos_id,
                    source.item_id,
                    source.quantity,
                    source.vigor,
                    source.skill_level,
                ),
            )
        )
        or type(source.index) is not int
        or not 0 <= source.index < 4
        or type(source.skill_type) is not int
        or source.skill_type not in (FISHING, HERB_GATHERING)
        or type(source.rich) is not bool
        or not isinstance(source.position, (list, tuple))
        or len(source.position) != 3
        or not all(type(value) in (float, int) and -1e6 <= value <= 1e6 for value in source.position)
        or type(source.radius) not in (float, int)
        or not 0 < source.radius <= 1e6
        or bag is None
        or source.item_id not in bag.items
    ):
        raise ValueError("Invalid gather point")
    if source.respawn_seconds is not None and not positive_item_integer(source.respawn_seconds):
        raise ValueError("Gather respawn seconds must be a positive integer")
    return source


def parse_craft(config, bag):
    """Resolve the gathering source and all network-selectable production recipes.

    Args:
        config: Authored life skill profile, or None to disable the activity.
        bag: Inventory catalog used to validate raw materials and outputs.

    Returns:
        The validated profile, or None for a disabled activity.

    Raises:
        ValueError: Missing references or conflicting sources and recipes.
    """
    if config is None:
        return None
    try:
        profile = CraftProfile(**config)
    except TypeError as error:
        raise ValueError("Invalid gathering and recipe profile") from error
    source = parse_source(profile.source, bag)
    if not isinstance(profile.additional_sources, (tuple, list)):
        raise ValueError("Additional gathering sources must be a sequence")
    additional_sources = tuple(parse_source(row, bag) for row in profile.additional_sources)
    if len({row.pos_id for row in (source, *additional_sources)}) != 1 + len(additional_sources):
        raise ValueError("Gathering sources require distinct native group IDs")
    recipe = parse_recipe(profile.recipe, bag)
    if not isinstance(profile.additional_recipes, (tuple, list)):
        raise ValueError("Additional recipes must be a sequence")
    additional = tuple(parse_recipe(row, bag) for row in profile.additional_recipes)
    if len({row.item_id for row in (recipe, *additional)}) != 1 + len(additional):
        raise ValueError("Craft recipes require distinct native product IDs")
    if (
        not positive_item_integer(profile.min_role_level)
        or not nonnegative_amount(profile.starting_vigor)
        or not all(
            type(level) is int and 0 <= level < 1000
            for level in (profile.gather_level, profile.cooking_level, profile.potion_level)
        )
    ):
        raise ValueError("Invalid gathering and recipe amounts or requirements")
    if any(
        limit is not None and not positive_item_integer(limit) for limit in (profile.gather_limit, profile.make_limit)
    ):
        raise ValueError("Craft limits must be positive integers")
    if profile.vigor_cap is not None and (
        not positive_item_integer(profile.vigor_cap) or profile.vigor_cap < profile.starting_vigor
    ):
        raise ValueError("The default vigor cap must cover the starting vigor")
    if source.item_id != recipe.material_id:
        raise ValueError("The gathering source must provide material for the primary recipe")
    if profile.fishing_level is None:
        if any(node.skill_type == FISHING for node in (source, *additional_sources)):
            raise ValueError("A fishing source requires an authored fishing level")
    elif type(profile.fishing_level) is not int or not 0 <= profile.fishing_level < 1000:
        raise ValueError("Invalid starting fishing level")
    if profile.lucky_level is not None and (
        type(profile.lucky_level) is not int or not 0 <= profile.lucky_level < 1000
    ):
        raise ValueError("Invalid starting Lucky Star level")
    return replace(
        profile,
        source=source,
        additional_sources=additional_sources,
        recipe=recipe,
        additional_recipes=additional,
        rank_up=parse_rank_up(profile.rank_up),
        ap_caps=parse_ap_caps(profile.ap_caps),
    )


def starting_skill_levels(profile):
    """Read the default ranks for the currently enabled life skills.

    Args:
        profile: Configured life skill progression policy.

    Returns:
        Mapping of native skill IDs to default ranks.
    """
    levels = {HERB_GATHERING: profile.gather_level, COOKING: profile.cooking_level, PRODUCT_DRUG: profile.potion_level}
    if profile.fishing_level is not None:
        levels[FISHING] = profile.fishing_level
    if profile.lucky_level is not None:
        levels[LUCKY_STAR] = profile.lucky_level
    return levels


def craft_ranks(database, role_id, profile):
    """Read saved craft levels and the shared Contribution balance.

    Args:
        database: Open local world connection.
        role_id: Character whose craft levels and Contribution are read.
        profile: Craft rules including the starting rank and balance.

    Returns:
        Skill levels and current Contribution.
    """
    levels = starting_skill_levels(profile)
    if profile.rank_up is None:
        return levels, 0
    extras = tuple(skill for skill in (FISHING, LUCKY_STAR) if skill in levels)
    state = craft.load_ranks(database, role_id, with_fishing=FISHING in levels, with_lucky=LUCKY_STAR in levels)
    if state is None:
        return levels, contribution_balance(database, role_id, profile.rank_up.starting_contribution)
    gathering, cooking, potion, contribution, *saved_optional = state
    levels.update({HERB_GATHERING: gathering, COOKING: cooking})
    if potion is not None:
        levels[PRODUCT_DRUG] = potion
    levels.update({skill: rank for skill, rank in zip(extras, saved_optional, strict=True) if rank is not None})
    return levels, contribution


def save_craft_ranks(database, role_id, levels, contribution):
    """Persist each enabled skill and the shared Contribution balance.

    Args:
        database: Transaction changing the role's life skills.
        role_id: Character whose ranks are saved.
        levels: Numeric skill IDs and current ranks.
        contribution: Remaining balance after any rank cost.
    """
    craft.save_ranks(
        database,
        role_id,
        levels[HERB_GATHERING],
        levels[COOKING],
        levels[PRODUCT_DRUG],
        contribution,
        fishing=levels.get(FISHING),
        lucky=levels.get(LUCKY_STAR),
    )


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


def gather_once(database, role_id, bag, source, instance, now, *, grant=add_items):
    """Deliver a resource and deplete its source in the caller's transaction."""
    if not source_available(database, source, instance, now):
        return None
    slots = grant(database, role_id, bag, source.item_id, source.quantity)
    if slots is None:
        return None
    ready_at = None if source.respawn_seconds is None else now + source.respawn_seconds
    craft.deplete_source(database, source, instance, ready_at)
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
        pwm.db.errors.IntegrityError: An expected backpack write did not take effect.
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


def validate_rank_objectives(quests, profile):
    """Require a usable training path for every configured skill objective.

    Args:
        quests: Missions requiring a persisted life skill rank.
        profile: Configured life skill policy or None.

    Raises:
        ValueError: A skill, starting level or necessary upgrade is missing.
    """
    if not quests:
        return
    if profile is None or profile.rank_up is None:
        raise ValueError("A life skill objective requires a configured training profile")
    levels = starting_skill_levels(profile)
    for quest in quests:
        requirement = quest.life_skill_rank
        start = levels.get(requirement.skill_id)
        if (
            start is None
            or start >= requirement.rank
            or any(
                requirement.skill_id * 1000 + rank not in profile.rank_up.rows
                for rank in range(start + 1, requirement.rank + 1)
            )
        ):
            raise ValueError(f"Mission {quest.mission_id} lacks a closed path to its specified life skill rank")


def sync_rank_objectives(database, role, quests, profile, now):
    """Open or complete teaching goals from the character's verified skill ranks.

    Args:
        database: Transaction containing current rank and mission progress.
        role: Saved character whose skill rules apply.
        quests: The world's life skill rank objectives.
        profile: Current life skill progression policy.
        now: World clock in seconds.

    Returns:
        Newly accepted quest definitions and newly completed objective IDs.
    """
    if not quests:
        return (), ()
    levels, _ = craft_ranks(database, role["id"], profile)
    accepted, completed = [], []
    for quest in quests:
        key, role_id = quest.mission_id, role["id"]
        stage = mission_store.mission_stage(database, role_id, key)
        if stage is None and quest.accept(database, role_id, now=now, automatic_parent=quest.prerequisites[0]):
            stage = mission_store.ACCEPTED
            accepted.append(quest)
        requirement = quest.life_skill_rank
        if (
            stage == mission_store.ACCEPTED
            and levels[requirement.skill_id] >= requirement.rank
            and quest.prerequisite_met(database, role_id)
            and quest.advance(database, role_id, mission_store.ACCEPTED, mission_store.COMPLETED)
        ):
            completed.append(key)
    return tuple(accepted), tuple(completed)

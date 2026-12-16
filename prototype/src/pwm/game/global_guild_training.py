"""Personal training ranks for an authored Global guild hall."""

from dataclasses import dataclass, field

from pwm.db import guild_training as store
from pwm.db.guild_training import ADDITION_SCHEMA as ADDITION_SCHEMA
from pwm.db.guild_training import SCHEMA as SCHEMA
from pwm.db.guild_training import guild_addition_is_open as guild_addition_is_open
from pwm.db.guild_training import personal_rank as personal_rank
from pwm.game.global_craft import contribution_balance, save_craft_contribution
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.local_guild import membership
from pwm.protocol.catalog import command_type, single_values, unsigned_arguments

GUILD_INFO = 11279
REQUEST_GUILD_INFO = 11369
SET_GUILD_ADDITION = 11291
OPEN_GUILD_TRAINING = 319
LEVEL_UP = 12639
TRAINING_RESULT = 10152
ADD_EXPERIENCE = 0
ATTRIBUTE_COUNT = 45


@dataclass(frozen=True)
class TrainingProfile:
    attribute_index: int
    guild_limits: dict[int, int]
    rank_costs: tuple[tuple[int, int], ...]
    basic_damage_per_rank: int = 0
    guild_hall_levels: dict[int, int] = field(default_factory=dict)


def parse_training(raw):
    """Validate costs, caps and the optional hall levels and basic damage bonus.

    Args:
        raw: Profile dictionary, or None when training is disabled.

    Returns:
        Validated profile or None.

    Raises:
        ValueError: The attribute, a cost, a guild cap or hall level, or the bonus is invalid.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.keys() - {"basic_damage_per_rank", "guild_hall_levels"} != {
        "attribute_index",
        "guild_limits",
        "rank_costs",
    }:
        raise ValueError("Guild training requires an attribute index, guild limits, and rank costs")
    damage_bonus = raw.get("basic_damage_per_rank", 0)
    if "basic_damage_per_rank" in raw and not positive_item_integer(damage_bonus):
        raise ValueError("Guild training basic damage per rank must be a positive damage integer")
    index, limits, entries = raw["attribute_index"], raw["guild_limits"], raw["rank_costs"]
    if (
        type(index) is not int
        or not 0 <= index < ATTRIBUTE_COUNT
        or not isinstance(limits, dict)
        or not limits
        or not isinstance(entries, list)
        or not entries
    ):
        raise ValueError("Invalid guild training attribute, limits, or costs")
    costs = []
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or entry.keys() != {"contribution", "silver"}
            or not positive_item_integer(entry["contribution"])
            or type(entry["silver"]) is not int
            or not 0 < entry["silver"] <= MAX_BALANCE
        ):
            raise ValueError("Guild training needs positive Contribution and silver costs")
        costs.append((entry["contribution"], entry["silver"]))
    guild_limits = {}
    for guild, cap in limits.items():
        if (
            not isinstance(guild, str)
            or not guild.isascii()
            or not guild.isdecimal()
            or guild.startswith("0")
            or len(guild) > 19
            or not 0 < int(guild) <= MAX_BALANCE
            or type(cap) is not int
            or not 1 <= cap <= len(costs)
        ):
            raise ValueError("Invalid guild ID or training rank cap")
        guild_limits[int(guild)] = cap
    levels = raw.get("guild_hall_levels", {})
    if (
        not isinstance(levels, dict)
        or not levels.keys() <= limits.keys()
        or not all(positive_item_integer(level) for level in levels.values())
    ):
        raise ValueError("Guild training hall levels require configured guild IDs and positive levels")
    return TrainingProfile(
        index,
        guild_limits,
        tuple(costs),
        basic_damage_per_rank=damage_bonus,
        guild_hall_levels={int(guild): level for guild, level in levels.items()},
    )


def training_request(payload, index, *, decoded=None):
    """Read the selected guild from a single ordinary training request.

    Args:
        payload: Protobuf body of the training request.
        decoded: Optional request model from the dispatcher.
        index: Configured attribute index.

    Returns:
        Requested guild ID or None if malformed or outside the author's rules.
    """
    args = unsigned_arguments(LEVEL_UP, payload, 3, decoded=decoded)
    if args and args[0] == index and args[2] == ADD_EXPERIENCE and 0 < args[1] <= MAX_BALANCE:
        return args[1]
    return None


def guild_addition_request(payload, index, *, decoded=None):
    """Parse one authored guild and its optional configured open index.

    Args:
        payload: Protobuf body of the guild-addition request.
        decoded: Optional request model from the dispatcher.
        index: The only configured training attribute index.

    Returns:
        Guild ID and whether its configured direction is open, or None if malformed.
    """
    values = single_values(SET_GUILD_ADDITION, payload, decoded=decoded)
    if not values or not 0 < values.get(1, 0) <= MAX_BALANCE or values.get(2, index) != index:
        return None
    return values[1], 2 in values


def save_guild_addition(database, role_id, guild_id, opened, profile):
    """Save the authored direction state for its current guild leader.

    Args:
        database: Connection in the caller's immediate transaction.
        role_id: Character requesting the change.
        guild_id: Guild ID from the request.
        opened: Whether the configured index is in the open list.
        profile: Validated authored training rules.

    Returns:
        True when the leader's guild-scoped state was saved, otherwise False.
    """
    guild = membership(database, role_id)
    if (
        guild is None
        or guild["id"] != guild_id
        or guild["leader_id"] != role_id
        or guild_id not in profile.guild_limits
    ):
        return False
    store.set_addition(database, guild_id, opened)
    return True


def guild_info_fields(index, hall_level, rank, *, opened=True):
    """Encode the authored hall and its indexed training state in guild info.

    Args:
        index: Configured attribute index.
        hall_level: Author's guild hall level shown to the client.
        rank: Personal rank in the configured attribute.
        opened: Whether this guild has the direction enabled.

    Returns:
        Training fields to append to the guild info packet.
    """
    return command_type(GUILD_INFO)(
        f26=hall_level,
        f28=[opened and slot == index for slot in range(ATTRIBUTE_COUNT)],
        f29=[rank if slot == index else 0 for slot in range(ATTRIBUTE_COUNT)],
        f30=[0] * ATTRIBUTE_COUNT,
    ).SerializeToString()


def advance_rank(database, role_id, guild_id, profile, *, starting_contribution, starting_silver):
    """Spend both shared balances and advance the personal rank in one write.

    Args:
        database: Connection in the caller's immediate transaction.
        role_id: Selected character buying the next rank.
        guild_id: Requested guild, which must match accepted membership.
        profile: Validated authored training rules.
        starting_contribution: Existing default when no Contribution is saved.
        starting_silver: Existing wallet default when no silver is saved.

    Returns:
        Encoded rank and balances after the change, or None when refused.

    Raises:
        IntegrityError: A validated write did not affect the required row.
    """
    guild = membership(database, role_id)
    cap = profile.guild_limits.get(guild_id)
    if guild is None or guild["id"] != guild_id or cap is None:
        return None
    if not guild_addition_is_open(database, guild_id):
        return None
    index = profile.attribute_index
    rank = personal_rank(database, role_id, index)
    if rank >= cap:
        return None
    cost_contribution, cost_silver = profile.rank_costs[rank]
    contribution = contribution_balance(database, role_id, starting_contribution) - cost_contribution
    silver = wallet_balance(database, role_id, SILVER_COIN, starting_silver) - cost_silver
    if contribution < 0 or silver < 0:
        return None

    save_craft_contribution(database, role_id, contribution)
    save_wallet_balance(database, role_id, SILVER_COIN, silver)
    store.save_rank(database, role_id, index, rank + 1)
    return command_type(TRAINING_RESULT)(f1=index, f2=rank + 1, f3=0, f4=contribution, f5=silver).SerializeToString()

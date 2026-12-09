"""Personal training ranks for an authored Global guild hall."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_craft import contribution_balance, save_craft_contribution
from global_inventory import positive_item_integer
from global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from global_wire import integer, scalar_fields
from local_guild import membership


REQUEST_GUILD_INFO = 11369
LEVEL_UP = 12639
TRAINING_RESULT = 10152
ADD_EXPERIENCE = 0
ATTRIBUTE_COUNT = 45
SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_guild_training (
        role_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        attribute_index INTEGER NOT NULL,
        rank INTEGER NOT NULL CHECK (rank > 0),
        PRIMARY KEY (role_id, attribute_index)
    )
"""


@dataclass(frozen=True)
class TrainingProfile:
    attribute_index: int
    guild_limits: dict[int, int]
    rank_costs: tuple[tuple[int, int], ...]
    basic_damage_per_rank: int = 0


def parse_training(raw):
    """Validate costs, caps and the optional basic damage bonus.

    Args:
        raw: Profile dictionary, or None when training is disabled.

    Returns:
        Validated profile or None.

    Raises:
        ValueError: The attribute, a cost, a guild cap, or the bonus is invalid.
    """
    if raw is None:
        return None
    if (not isinstance(raw, dict)
            or raw.keys() - {"basic_damage_per_rank"} != {"attribute_index", "guild_limits", "rank_costs"}):
        raise ValueError("Guild training requires an attribute index, guild limits, and rank costs")
    damage_bonus = raw.get("basic_damage_per_rank", 0)
    if "basic_damage_per_rank" in raw and not positive_item_integer(damage_bonus):
        raise ValueError("Guild training basic damage per rank must be a positive damage integer")
    index, limits, entries = raw["attribute_index"], raw["guild_limits"], raw["rank_costs"]
    if (type(index) is not int or not 0 <= index < ATTRIBUTE_COUNT or not isinstance(limits, dict) or not limits
            or not isinstance(entries, list) or not entries):
        raise ValueError("Invalid guild training attribute, limits, or costs")
    costs = []
    for entry in entries:
        if (not isinstance(entry, dict) or entry.keys() != {"contribution", "silver"}
                or not positive_item_integer(entry["contribution"]) or type(entry["silver"]) is not int
                or not 0 < entry["silver"] <= MAX_BALANCE):
            raise ValueError("Guild training needs positive Contribution and silver costs")
        costs.append((entry["contribution"], entry["silver"]))
    guild_limits = {}
    for guild, cap in limits.items():
        if (not isinstance(guild, str) or not guild.isascii() or not guild.isdecimal()
                or guild.startswith("0") or len(guild) > 19 or not 0 < int(guild) <= MAX_BALANCE
                or type(cap) is not int or not 1 <= cap <= len(costs)):
            raise ValueError("Invalid guild ID or training rank cap")
        guild_limits[int(guild)] = cap
    return TrainingProfile(index, guild_limits, tuple(costs), basic_damage_per_rank=damage_bonus)


def training_request(payload, index):
    """Read the selected guild from a single ordinary training request.

    Args:
        payload: Protobuf body of the training request.
        index: Configured attribute index.

    Returns:
        Requested guild ID or None if malformed or outside the author's rules.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == 3 and values.keys() == {1, 2, 3} and values[1] == index and values[3] == ADD_EXPERIENCE:
        return values[2] if 0 < values[2] <= MAX_BALANCE else None
    return None


def personal_rank(database, role_id, index):
    """Read the character's rank for the configured training attribute.

    Args:
        database: Open local world connection.
        role_id: Selected character.
        index: Configured attribute index.

    Returns:
        The saved rank or zero before the first purchase.
    """
    row = database.execute("""
        SELECT rank FROM global_guild_training WHERE role_id = ? AND attribute_index = ?
    """, (role_id, index)).fetchone()
    return row[0] if row is not None else 0


def guild_info_fields(index, cap, rank):
    """Encode the authored hall and its indexed training state in guild info.

    Args:
        index: Configured attribute index.
        cap: Author's hall level and corresponding maximum rank.
        rank: Personal rank in the configured attribute.

    Returns:
        Training fields to append to the guild info packet.
    """
    return integer(26, cap) + b"".join(
        integer(tag, value if slot == index else 0)
        for tag, value in ((28, 1), (29, rank), (30, 0))
        for slot in range(ATTRIBUTE_COUNT)
    )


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
    saved = database.execute("""
        INSERT INTO global_guild_training (role_id, attribute_index, rank) VALUES (?, ?, ?)
        ON CONFLICT (role_id, attribute_index) DO UPDATE SET rank = excluded.rank
    """, (role_id, index, rank + 1))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the validated guild training rank")
    return b"".join(integer(field, value) for field, value in enumerate((index, rank + 1, 0, contribution, silver), 1))

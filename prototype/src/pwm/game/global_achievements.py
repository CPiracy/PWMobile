"""Level thresholds and ordinary achievement records for authored profiles."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game import global_mail
from pwm.game.global_inventory import MAX_ITEM_INTEGER, add_items, can_allocate_bag_guids, positive_item_integer
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type

CLAIM_ACHIEVEMENT_RECORD_REWARD = 10346
CLAIM_ACHIEVEMENT_POINT_REWARD = 12191
SYNC_ACHIEVEMENT_INFO = 10511
UPDATE_ACHIEVEMENT_INFO = 11798
SYNC_ACHIEVEMENT_POINT_REWARDS = 12627
ACHIEVEMENT_POINTS_FIELD = 58
CLAIMS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_achievement_claims (
        character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
        record_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, record_id)
    )
"""
POINT_CLAIMS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_achievement_point_claims (
        character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
        reward_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, reward_id)
    )
"""


@dataclass(frozen=True)
class LevelRecord:
    """Define an authored level threshold and its optional item or silver reward."""

    record_id: int
    min_level: int
    reward: tuple[int, int] | None = None
    points: int = 0
    silver: int = 0


@dataclass(frozen=True)
class PointReward:
    """Define an authored bundle of items for a cumulative point threshold."""

    reward_id: int
    min_points: int
    items: tuple[tuple[int, int], ...]


def configured_id(value):
    """Read a canonical nonnegative integer key within the game's item ID range.

    Args:
        value: JSON object key to validate.
    Returns:
        The decoded ID.
    Raises:
        ValueError: The key is not a canonical, nonnegative integer in range.
    """
    if value == "0":
        return 0
    if (
        not isinstance(value, str)
        or not value.isascii()
        or not value.isdecimal()
        or value.startswith("0")
        or len(value) > 10
        or not positive_item_integer(int(value))
    ):
        raise ValueError("Invalid achievement ID")
    return int(value)


def parse_level_records(config):
    """Validate achievement IDs, threshold levels, points and optional rewards.

    Args:
        config: JSON mapping from decimal IDs to levels or reward-bearing records.
    Returns:
        Authored records sorted by record ID.
    Raises:
        ValueError: A record ID, level, or the mapping itself is invalid.
    """
    if not isinstance(config, dict):
        raise ValueError("Achievement level records must map IDs to minimum levels")
    records = []
    for key, definition in config.items():
        record_id = configured_id(key)
        level, reward, points, silver = definition, None, 0, 0
        if isinstance(definition, dict):
            fields = definition.keys() - {"points"}
            if fields not in ({"min_level"}, {"min_level", "silver"}, {"min_level", "item_id", "quantity"}):
                raise ValueError("Invalid achievement record fields")
            level, points = definition["min_level"], definition.get("points", 0)
            if "silver" in definition:
                silver = definition["silver"]
                if type(silver) is not int or not 1 <= silver <= MAX_BALANCE:
                    raise ValueError("Invalid achievement silver reward")
            if "item_id" in fields:
                reward = definition["item_id"], definition["quantity"]
        if (
            not positive_item_integer(level)
            or type(points) is not int
            or not 0 <= points <= MAX_ITEM_INTEGER
            or (reward is not None and not all(map(positive_item_integer, reward)))
        ):
            raise ValueError("Invalid achievement level or reward")
        records.append(LevelRecord(record_id, level, reward, points, silver))
    if sum(record.points for record in records) > MAX_ITEM_INTEGER:
        raise ValueError("Total achievement points exceed the client range")
    return tuple(sorted(records, key=lambda record: record.record_id))


def parse_point_rewards(config, records):
    """Validate opt-in rewards against the maximum points of the authored records.

    Args:
        config: JSON mapping from reward IDs to point thresholds and item grants.
        records: Configured level achievement records.
    Returns:
        The reward definitions keyed by reward ID.
    Raises:
        ValueError: A reward has invalid fields or its threshold is unreachable.
    """
    if not isinstance(config, dict):
        raise ValueError("Achievement point rewards must map IDs to reward definitions")
    maximum = sum(record.points for record in records)
    rewards = {}
    for key, definition in config.items():
        reward_id = configured_id(key)
        if not isinstance(definition, dict) or "min_points" not in definition:
            raise ValueError("Invalid achievement point reward fields")
        minimum = definition["min_points"]
        if definition.keys() == {"min_points", "item_id", "quantity"}:
            items = [{"item_id": definition["item_id"], "quantity": definition["quantity"]}]
        elif definition.keys() == {"min_points", "items"}:
            items = definition["items"]
        else:
            raise ValueError("Invalid achievement point reward fields")
        if (
            not positive_item_integer(minimum)
            or minimum > maximum
            or not isinstance(items, list)
            or not items
            or not all(
                isinstance(item, dict)
                and item.keys() == {"item_id", "quantity"}
                and all(map(positive_item_integer, item.values()))
                for item in items
            )
        ):
            raise ValueError("Invalid achievement point threshold or items")
        rewards[reward_id] = PointReward(
            reward_id,
            minimum,
            tuple((item["item_id"], item["quantity"]) for item in items),
        )
    return rewards


def earned_points(records, level, claimed):
    """Sum completed level records, keeping points for previously claimed records.

    Args:
        records: Authored level achievement records.
        level: Committed character level.
        claimed: IDs of completed records whose individual item was received.
    Returns:
        The achievement point balance displayed by the client.
    """
    return sum(record.points for record in records if level >= record.min_level or record.record_id in claimed)


def point_reward_snapshot(database, role_id):
    """Encode claimed point reward IDs in deterministic order.

    Args:
        database: Open connection for the character's committed claims.
        role_id: Selected character ID.
    Returns:
        The repeated reward ID field of the ordinary reward snapshot.
    """
    rows = database.execute(
        "SELECT reward_id FROM global_achievement_point_claims WHERE character_id = ? ORDER BY reward_id",
        (role_id,),
    )
    return command_type(SYNC_ACHIEVEMENT_POINT_REWARDS)(f1=[reward_id for (reward_id,) in rows]).SerializeToString()


def claim_point_reward(database, role_id, bag, reward, *, mail_time=None):
    """Grant a point reward and record the claim in the caller's write transaction.

    Roll back the transaction when the function returns None. A bundle can
    exhaust the backpack after its first items have been staged.

    Args:
        database: Connection holding the write transaction.
        role_id: Qualified character claiming the reward.
        bag: Backpack profile for the configured item.
        reward: Achievement point milestone selected by the character.
        mail_time: Delivery time in seconds, or None when the mailbox is disabled.

    Returns:
        Changed slots and staged letters, or None when the claim cannot commit.

    Raises:
        IntegrityError: A backpack, mailbox or claim write was refused.
    """
    key = role_id, reward.reward_id
    if (
        database.execute(
            """
        SELECT 1 FROM global_achievement_point_claims WHERE character_id = ? AND reward_id = ?
    """,
            key,
        ).fetchone()
        is not None
    ):
        return None
    slots = {}
    letters = []
    for item_id, quantity in reward.items:
        changed = add_items(database, role_id, bag, item_id, quantity)
        if changed is not None:
            slots.update(changed)
            continue
        item = bag.items[item_id]
        if mail_time is None or quantity > item.max_stack or not can_allocate_bag_guids(database, 1):
            return None
        letter = global_mail.Mail(
            global_mail.allocate_mail_guid(database),
            role_id,
            "Achievements",
            "Your reward is attached because your inventory was full.",
            mail_time,
            item_id=item_id,
            quantity=quantity,
            bound=item.bound,
        )
        global_mail.deliver(database, letter)
        letters.append(letter)
    if (
        database.execute(
            """
        INSERT INTO global_achievement_point_claims (character_id, reward_id) VALUES (?, ?)
    """,
            key,
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not save the achievement point reward claim")
    return slots, letters


def claimed_records(database, role_id):
    """Read the recorded achievement claims for a character.

    Args:
        database: Open game database connection.
        role_id: Selected character ID.
    Returns:
        Set of record IDs whose rewards the role received.
    """
    return {
        record_id
        for (record_id,) in database.execute(
            "SELECT record_id FROM global_achievement_claims WHERE character_id = ?",
            (role_id,),
        )
    }


def claim_record_reward(database, role_id, bag, record, *, starting_silver):
    """Save an unclaimed achievement reward in the caller's write transaction.

    A silver reward can be claimed independently of backpack configuration
    or capacity. Both alternatives record the claim in the same transaction.

    Args:
        database: Connection holding the write transaction.
        role_id: Qualified character claiming the reward.
        bag: Backpack profile if the record awards an item.
        record: Completed achievement with a configured reward.
        starting_silver: Balance for this role before its first wallet write.
    Returns:
        Changed backpack slots and optional new silver balance, or None when
        the reward is already claimed or would exceed an inventory limit.
    Raises:
        IntegrityError: The backpack, wallet, or claim marker was not written.
    """
    key = role_id, record.record_id
    if (
        database.execute(
            """
        SELECT 1 FROM global_achievement_claims WHERE character_id = ? AND record_id = ?
    """,
            key,
        ).fetchone()
        is not None
    ):
        return None
    slots, balance = (), None
    if record.silver:
        balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver) + record.silver
        if balance > MAX_BALANCE:
            return None
        save_wallet_balance(database, role_id, SILVER_COIN, balance)
    else:
        slots = add_items(database, role_id, bag, *record.reward)
        if slots is None:
            return None
    if (
        database.execute(
            """
        INSERT INTO global_achievement_claims (character_id, record_id) VALUES (?, ?)
    """,
            key,
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not save the achievement reward claim")
    return slots, balance


def level_snapshot(records, level, claimed):
    """Encode the current completion flags of the configured records.

    Args:
        records: Configured achievement records.
        level: Current committed role level.
        claimed: Record IDs whose rewards the role received.
    Returns:
        Matching arrays of record IDs, completion flags and claim flags.
    """
    packet = command_type(SYNC_ACHIEVEMENT_INFO)()
    for record in records:
        awarded = record.record_id in claimed
        packet.f1.append(record.record_id)
        packet.f2.append(int(level >= record.min_level or awarded))
        packet.f3.append(int(awarded))
    return packet.SerializeToString()


def record_update(record_id, *, claimed):
    """Encode the ordinary update for a completed achievement record.

    Args:
        record_id: Completed achievement ID.
        claimed: Whether the character received the configured reward.
    Returns:
        The ordinary achievement update payload.
    """
    return command_type(UPDATE_ACHIEVEMENT_INFO)(f1=record_id, f2=1, f3=int(claimed)).SerializeToString()


def level_updates(records, previous, current, claimed):
    """Encode the records completed by a committed change of level.

    Args:
        records: Configured achievement records.
        previous: Last level synchronized to this role's connection.
        current: New committed level.
        claimed: Record IDs whose rewards the role already received.
    Yields:
        The ordinary achievement update payload for each completed record.
    """
    for record in records:
        if previous < record.min_level <= current and record.record_id not in claimed:
            yield record_update(record.record_id, claimed=False)

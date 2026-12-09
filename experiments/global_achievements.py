"""Level thresholds and ordinary achievement records for authored profiles."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import add_items, positive_item_integer
from global_wire import integer

CLAIM_ACHIEVEMENT_RECORD_REWARD = 10346
SYNC_ACHIEVEMENT_INFO = 10511
UPDATE_ACHIEVEMENT_INFO = 11798
CLAIMS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_achievement_claims (
        character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
        record_id INTEGER NOT NULL,
        PRIMARY KEY (character_id, record_id)
    )
"""


@dataclass(frozen=True)
class LevelRecord:
    """Define an authored achievement threshold and its optional backpack reward."""

    record_id: int
    min_level: int
    reward: tuple[int, int] | None = None


def parse_level_records(config):
    """Validate achievement IDs, minimum levels and optional item rewards.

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
    for record_id, definition in config.items():
        if (not isinstance(record_id, str) or not record_id.isascii() or not record_id.isdecimal()
                or record_id.startswith("0") or len(record_id) > 10
                or not positive_item_integer(int(record_id))):
            raise ValueError("Invalid achievement record ID")
        level, reward = definition, None
        if isinstance(definition, dict) and definition.keys() == {"min_level", "item_id", "quantity"}:
            level = definition["min_level"]
            reward = definition["item_id"], definition["quantity"]
        if not positive_item_integer(level) or (reward is not None and not all(map(positive_item_integer, reward))):
            raise ValueError("Invalid achievement level or reward")
        records.append(LevelRecord(int(record_id), level, reward))
    return tuple(sorted(records, key=lambda record: record.record_id))


def claimed_records(database, role_id):
    """Read the recorded achievement claims for a character.

    Args:
        database: Open game database connection.
        role_id: Selected character ID.
    Returns:
        Set of record IDs whose rewards the role received.
    """
    return {record_id for record_id, in database.execute(
        "SELECT record_id FROM global_achievement_claims WHERE character_id = ?", (role_id,),
    )}


def claim_record_reward(database, role_id, bag, record):
    """Save an unclaimed reward inside the caller's write transaction.

    Args:
        database: Connection holding the write transaction.
        role_id: Qualified character claiming the reward.
        bag: Backpack profile for the configured item.
        record: Achievement with an item reward.
    Returns:
        Changed backpack slots, or None if already claimed or the grant cannot fit.
    Raises:
        IntegrityError: A backpack write or the claim marker was refused.
    """
    key = role_id, record.record_id
    if database.execute("""
        SELECT 1 FROM global_achievement_claims WHERE character_id = ? AND record_id = ?
    """, key).fetchone() is not None:
        return None
    slots = add_items(database, role_id, bag, *record.reward)
    if slots is None:
        return None
    if database.execute("""
        INSERT INTO global_achievement_claims (character_id, record_id) VALUES (?, ?)
    """, key).rowcount != 1:
        raise IntegrityError("Could not save the achievement reward claim")
    return slots


def level_snapshot(records, level, claimed):
    """Encode the current completion flags of the configured records.

    Args:
        records: Configured achievement records.
        level: Current committed role level.
        claimed: Record IDs whose rewards the role received.
    Returns:
        Matching arrays of record IDs, completion flags and claim flags.
    """
    return (b"".join(integer(1, record.record_id) for record in records)
            + b"".join(integer(2, level >= record.min_level or record.record_id in claimed) for record in records)
            + b"".join(integer(3, record.record_id in claimed) for record in records))


def record_update(record_id, *, claimed):
    """Encode the ordinary update for a completed achievement record.

    Args:
        record_id: Completed achievement ID.
        claimed: Whether the character received the configured reward.
    Returns:
        The ordinary achievement update payload.
    """
    return integer(1, record_id) + integer(2, 1) + integer(3, claimed)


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

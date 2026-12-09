"""Level thresholds and ordinary achievement records for authored profiles."""

from global_inventory import positive_item_integer
from global_wire import integer

SYNC_ACHIEVEMENT_INFO = 10511
UPDATE_ACHIEVEMENT_INFO = 11798


def parse_level_records(config):
    """Validate achievement IDs and their minimum levels.

    Args:
        config: JSON mapping from decimal achievement IDs to role levels.
    Returns:
        Pairs of record IDs and minimum levels sorted by record ID.
    Raises:
        ValueError: A record ID, level, or the mapping itself is invalid.
    """
    if not isinstance(config, dict):
        raise ValueError("Achievement level records must map IDs to minimum levels")
    records = []
    for record_id, level in config.items():
        if (not isinstance(record_id, str) or not record_id.isascii() or not record_id.isdecimal()
                or record_id.startswith("0") or len(record_id) > 10
                or not positive_item_integer(int(record_id)) or not positive_item_integer(level)):
            raise ValueError("Invalid achievement record ID or minimum level")
        records.append((int(record_id), level))
    return tuple(sorted(records))


def level_snapshot(records, level):
    """Encode the current completion flags of the configured records.

    Args:
        records: Pairs of achievement IDs and minimum levels.
        level: Current committed role level.
    Returns:
        Matching arrays of record IDs, completion flags and zero claim flags.
    """
    return (b"".join(integer(1, record_id) for record_id, _ in records)
            + b"".join(integer(2, level >= required) for _, required in records)
            + integer(3, 0) * len(records))


def level_updates(records, previous, current):
    """Encode the records completed by a committed change of level.

    Args:
        records: Pairs of achievement IDs and minimum levels.
        previous: Last level synchronized to this role's connection.
        current: New committed level.
    Yields:
        The ordinary achievement update payload for each completed record.
    """
    for record_id, required in records:
        if previous < required <= current:
            yield integer(1, record_id) + integer(2, 1) + integer(3, 0)

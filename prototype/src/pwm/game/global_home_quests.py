"""Match committed Homestead actions to active missions."""

from pwm.db import missions as store
from pwm.db.errors import IntegrityError

LEAVE_HOME = 10832


def credit(database, quests, role_id, operation, *, target=None, home_guid=None):
    """Update accepted objectives with an action from the authorized home transaction.

    A guest entry is counted once per home and per accepted daily attempt.
    The caller advances a real home operation before calling this function.
    """
    updates = []
    for quest in quests.get(operation, ()):
        rule = quest.home_objective
        key = quest.mission_id
        if (
            rule.target is not None
            and target != rule.target
            or store.mission_stage(database, role_id, key) != store.ACCEPTED
        ):
            continue
        if operation == "visit_guest":
            attempt = store.current_daily_attempt(database, role_id, key) if quest.repeat_daily else 0
            if home_guid is None or attempt is None:
                continue
            if not store.record_item_operation(database, role_id, "hvisit", f"{key}:{attempt}:{home_guid}"):
                continue
        result = store.credit_objective(database, role_id, key, 1, rule.count)
        if result is None:
            raise IntegrityError(f"Could not credit homestead objective for mission {key}")
        count, stage = result
        updates.append((key, count, stage == store.COMPLETED))
    return updates

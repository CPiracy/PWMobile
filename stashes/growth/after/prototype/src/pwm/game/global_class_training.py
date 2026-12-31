"""Apply the native class skill ladder without altering practice ranks."""

from pwm.db import combat, roles
from pwm.db import missions as mission_store
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type, single_values

UPGRADE_REQUEST = 11967
LEVEL_UPDATED = 10373
SKILL_ID_RADIX = 100
SILVER = 0


def by_profession(profile):
    """Index the reviewed classes by their real character profession."""
    groups = {}
    if profile is not None:
        for row in profile.skills:
            groups.setdefault(row.profession, {})[row.class_id] = row
    return groups


def requested_class(classes, payload, *, decoded=None):
    """Resolve the native class identifier or one of its known skill IDs."""
    request = single_values(UPGRADE_REQUEST, payload, decoded=decoded)
    if not request or request.keys() != {1, 2} or request[2] not in (0, 1) or request[1] <= 0:
        return None
    key = request[1]
    if key in classes:
        return classes[key]
    base = key // SKILL_ID_RADIX
    return next((row for row in classes.values() if base in row.variants), None)


def eligible(database, role_id, skill):
    """Keep classes locked by an unfulfilled native mission."""
    return (
        skill.prerequisite is None
        or mission_store.mission_stage(database, role_id, skill.prerequisite) == mission_store.TURNED_IN
    )


def ranks(database, role_id, classes):
    """Reuse a genuinely purchased practice rank for a matching native skill."""
    if not classes:
        return {}
    saved = combat.trained_class_skills(database, role_id)
    inherited = dict(combat.skill_ranks(database, role_id).all())
    return {
        key: max(saved.get(key, 0), *(inherited.get(base * SKILL_ID_RADIX + 1, 0) for base in skill.variants))
        for key, skill in classes.items()
    }


def ready(database, role_id, classes, threshold):
    """Require the target rank in every currently available trainable class."""
    available = [
        skill for skill in classes.values() if len(skill.ranks) >= threshold and eligible(database, role_id, skill)
    ]
    trained = ranks(database, role_id, classes)
    return bool(available) and all(trained[skill.class_id] >= threshold for skill in available)


def upgrade(database, role, classes, skill, default_silver):
    """Purchase the next real rank and atomically adjust both role balances."""
    role_id = role["id"]
    levels = ranks(database, role_id, classes)
    previous = levels[skill.class_id]
    if not eligible(database, role_id, skill) or previous >= len(skill.ranks):
        return None
    price = skill.ranks[previous]
    spirit = (role["skill_soul"] or 0) - price.spirit
    silver = wallet_balance(database, role_id, SILVER, default_silver) - price.silver
    if (
        role["level"] < price.minimum_level
        or silver < 0
        or spirit < 0
        or sum(level >= price.known_rank for level in levels.values()) < price.known_count
    ):
        return None
    if price.silver:
        save_wallet_balance(database, role_id, SILVER, silver)
    if price.spirit:
        roles.save_pill_balance(database, role_id, "skill_soul", spirit)
    combat.train_class_skill(database, role_id, skill.class_id, previous + 1)
    return silver, spirit


def known_levels(database, role_id, classes):
    """Return actual learned skill IDs and ranks for the native class panel."""
    trained = ranks(database, role_id, classes)
    return {
        base * SKILL_ID_RADIX + trained[key]: trained[key]
        for key, skill in classes.items()
        if trained.get(key, 0) > 0
        for base in skill.variants
    }


def active_ids_for(known, active):
    """Use a trained rank for an existing authored combat skill."""
    by_base = {skill // SKILL_ID_RADIX: skill for skill in known}
    return {by_base.get(skill // SKILL_ID_RADIX, skill): saved for skill, saved in active.items()}


def update_message(class_id):
    """Mark the native class for a LevelUp notification."""
    return command_type(LEVEL_UPDATED)(f1=[class_id])

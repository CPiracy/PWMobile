"""Credit character objectives from the existing action stores."""

from pwm.db import books, mission_periods, sworn_circles
from pwm.db import missions as store
from pwm.db.roles import level, mission_access_role
from pwm.game import global_class_training, global_eidolons


def met(game, database, role_id, rule):
    """Read the real training result, rather than an inventory preview."""
    if rule.kind == "master_book":
        return rule.target in game.sacred_books and books.rank(database, role_id, rule.target) is not None
    if rule.kind == "equip_book":
        return rule.target in game.sacred_books and books.first_slot(database, role_id) == rule.target
    if rule.kind == "promotion":
        return (level(database, role_id) or 0) >= rule.target
    if rule.kind == "ascension":
        return store.has_item_operation(database, role_id, "ascend", str(rule.item_id))
    if rule.kind == "class_skill_rank":
        role = mission_access_role(database, role_id)
        classes = game.class_training.get(role["profession"], {}) if role is not None else {}
        return global_class_training.ready(database, role_id, classes, rule.target)
    if rule.kind == "form_brotherhood":
        circle = sworn_circles.membership(database, role_id)
        return circle is not None and len(sworn_circles.members(database, circle["id"])) >= rule.target
    if rule.kind == "finish_trade_cycle":
        office = game.trade_office
        return office is not None and any(
            len(variant.steps) == rule.target
            and mission_periods.has_paid_step(
                database, role_id, office.cycle.statistics_id, variant.steps[-1].mission_id
            )
            for variant in office.cycle.variants
        )
    if rule.kind == "summon_companion":
        guid = global_eidolons.active_guid(database, role_id, game.eidolon_missions, roster=game.eidolon_roster)
        companion = game.eidolon_roster.get(guid)
        return companion is not None and companion.data_id == rule.target
    return False


def credit(game, database, role_id, quests):
    """Complete eligible active lessons in the caller's write transaction."""
    updates = []
    for quest in quests:
        key = quest.mission_id
        if store.mission_stage(database, role_id, key) != store.ACCEPTED:
            continue
        if met(game, database, role_id, quest.character_objective) and store.advance(
            database, role_id, key, store.ACCEPTED, store.COMPLETED
        ):
            updates.append((key, 1, True))
    return updates


def active_promotion(game, database, role):
    """Find a pending manual transition for this role and current level only."""
    return next(
        (
            quest
            for quest in game.growth_quests.get("promotion", ())
            if quest.character_objective.target == role["level"] + 1
            and store.mission_stage(database, role["id"], quest.mission_id) == store.ACCEPTED
        ),
        None,
    )

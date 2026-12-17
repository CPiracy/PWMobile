"""Persist scored practice targets and protect settled matches from reconfiguration."""

import json

from pwm.db import practice_battle as store
from pwm.db.practice_battle import MATCH_SCHEMA as MATCH_SCHEMA
from pwm.db.practice_battle import TARGET_SCHEMA as TARGET_SCHEMA
from pwm.db.practice_battle import UPGRADE_SCHEMA as UPGRADE_SCHEMA
from pwm.db.practice_battle import health as health
from pwm.db.practice_battle import remember as remember
from pwm.db.practice_battle import save_health as save_health
from pwm.db.roles import participants
from pwm.protocol.catalog import command_type

GUILD_LEAGUE_MEMBER = 12487


def prepare(database, scene, admission):
    """Check a configured match and import attributable legacy target HP once."""
    room = (scene.class_id, scene.instance)
    match = (*room, admission.battle.start_at)
    key = admission.battle_entry_key(scene)
    registered = store.registered_key(database, match)
    if registered is not None:
        return registered == key
    previous = store.previous_starts(database, room)
    if not store.begin_upgrade(database, room):
        return match[2] not in previous
    ordinary = store.old_targets(database, room, admission.battle.score_target)
    if match[2] not in previous and (previous or not ordinary):
        return True

    entries = {}
    for role, entry_key in store.scene_entries(database, scene.class_id):
        instance, start, roles, _, _ = json.loads(entry_key)
        if roles and isinstance(roles[0], list):
            roles = roles[0] + roles[1]
        if (instance, start) == match[1:] and role in roles:
            entries.setdefault(entry_key, set()).add(role)

    if len(entries) != 1:
        if match[2] in previous or len(entries) > 1:
            remember(database, match, "")
            return False
        return True

    original, entrants = next(iter(entries.items()))
    carried = [(role, hp) for role, hp in ordinary.items() if role in entrants]
    if carried or match[2] in previous:
        remember(database, match, original)
        store.import_health(database, match, admission.battle.score_target, carried)
        return original == key
    return True


def member_results(database, admission, players, scorers):
    """Build Guild League rows for the admitted participants in side order.

    An objective gives a point without counting as a player kill. The practice
    match has no player deaths, rune awards or MVP selection.

    Args:
        database: Connection holding the match settlement snapshot.
        admission: Assigned roles and their corresponding armies.
        players: Admitted role IDs, excluding observers.
        scorers: Roles that completed the objective.

    Returns:
        Encoded member rows to send before the result window opens.
    """
    profiles = participants(database, admission.role_ids)
    rows = []
    for role_id in admission.role_ids:
        if role_id not in players or role_id not in profiles:
            continue
        army = admission.battle.armies[admission.side_index(role_id)]
        role = profiles[role_id]
        rows.append(
            command_type(GUILD_LEAGUE_MEMBER)(
                f1=role_id,
                f2=0,
                f3=0,
                f4=int(role_id in scorers),
                f5=0,
                f6=role["profession"],
                f7=role["name"],
                f8=army.id,
                f9=False,
                f10=role["sex"],
            ).SerializeToString()
        )
    return rows

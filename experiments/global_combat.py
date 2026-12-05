"""Authored combat profiles for the local Global game server."""

from dataclasses import dataclass

from global_inventory import positive_item_integer
from global_wire import integer, real, scalar_fields


USE_SKILL = 12890
SYNC_SKILLS = 11754
SYNC_SKILL_BAR = 12914
USE_SKILL_RESULT = 10639
TARGET_HP = 10672
SHOW_DAMAGE = 10708
SKILL_FINISH = 10937
DELETE_OBJECT = 10528
TARGET_DAMAGE_FROM_PLAYER = 7
NORMAL_FINISH = 2
ATTACK_FIELDS = {1: 0, 2: 0} | dict.fromkeys(range(3, 13), 5)

COMBAT_TARGET_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_combat_targets (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        server_id INTEGER NOT NULL,
        hp INTEGER NOT NULL CHECK (hp BETWEEN 0 AND 2147483647),
        PRIMARY KEY (character_id, scene_class, scene_instance, server_id)
    )
"""

COMBAT_COOLDOWN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_combat_cooldowns (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        ready_at INTEGER NOT NULL
    )
"""


@dataclass(frozen=True)
class BasicAttack:
    skill_id: int
    followup_skill_ids: tuple[int, ...]
    min_level: int
    damage: int
    radius: float
    cooldown_ms: int


@dataclass(frozen=True)
class CombatTarget:
    hp: int
    requires_mission: int | None = None


def parse_combat(profile, scenes, missions):
    if profile is None:
        return {}, {}
    if (not isinstance(profile, dict) or profile.keys() != {"attacks", "targets"}
            or not all(isinstance(entries, list) and entries for entries in profile.values())):
        raise ValueError("A combat profile requires attack and target lists")
    attacks = {}
    for entry in profile["attacks"]:
        integer_fields = {"skill_id", "min_level", "damage", "cooldown_ms"}
        if (not isinstance(entry, dict)
                or entry.keys() - {"followup_skill_ids"} != integer_fields | {"profession", "radius"}
                or not all(positive_item_integer(entry[field]) for field in integer_fields)
                or not (entry["profession"] == 0 and type(entry["profession"]) is int
                        or positive_item_integer(entry["profession"]))
                or type(entry["radius"]) not in (int, float) or not 0 < entry["radius"] <= 1e7):
            raise ValueError("Invalid basic attack profile")
        followups = entry.get("followup_skill_ids", [])
        if (not isinstance(followups, list) or not all(map(positive_item_integer, followups))
                or len({entry["skill_id"], *followups}) != len(followups) + 1):
            raise ValueError("Invalid basic attack follow-up skills")
        profession = entry["profession"]
        if profession in attacks:
            raise ValueError("Duplicate basic attack profession")
        attacks[profession] = BasicAttack(entry["skill_id"], tuple(followups), entry["min_level"],
                                          entry["damage"], entry["radius"], entry["cooldown_ms"])

    targets = {}
    for entry in profile["targets"]:
        if (not isinstance(entry, dict)
                or entry.keys() - {"requires_mission"} != {"scene_class", "server_id", "hp"}
                or not all(positive_item_integer(entry[key]) for key in ("scene_class", "server_id", "hp"))):
            raise ValueError("Invalid combat target profile")
        scene_class, server_id = entry["scene_class"], entry["server_id"]
        scene = scenes.get(scene_class)
        if scene is None or all(npc.server_id != server_id for npc in scene.npcs):
            raise ValueError("Combat target is missing from its scene")
        mission_id = entry.get("requires_mission")
        if mission_id is not None and (not positive_item_integer(mission_id) or mission_id not in missions):
            raise ValueError("Combat target requires an unknown mission")
        key = (scene_class, server_id)
        if key in targets:
            raise ValueError("Duplicate combat target")
        targets[key] = CombatTarget(entry["hp"], mission_id)
    return attacks, targets


def attack_arguments(payload):
    try:
        fields = list(scalar_fields(payload, wire_types=ATTACK_FIELDS))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    skill_id, target_id = values.get(1), values.get(2)
    if len(fields) == len(values) and all(map(positive_item_integer, (skill_id, target_id))):
        return skill_id, target_id
    return None


def basic_skill_message(skill_id):
    return (integer(1, skill_id) + integer(2, 0) + integer(7, 1) + integer(8, 0)
            + integer(11, 1) + integer(12, 1) + integer(13, 1))


def skill_result_message(skill_id, role_id, target_id, direction, position):
    return (integer(1, skill_id) + integer(2, role_id) + integer(3, target_id)
            + b"".join(real(field, value) for field, value in enumerate((*direction, *position), 4))
            + integer(10, 0))


def load_target_health(database, role_id, scene):
    return dict(database.execute("""
        SELECT server_id, hp FROM global_combat_targets
        WHERE character_id = ? AND scene_class = ? AND scene_instance = ?
    """, (role_id, scene.class_id, scene.instance)).fetchall())


def apply_hit(database, role_id, scene, target_id, hp, attack, now):
    """Spend the role's attack cooldown and persist one hit in the caller's transaction."""
    ready = database.execute("""
        INSERT INTO global_combat_cooldowns (character_id, ready_at) VALUES (?, ?)
        ON CONFLICT (character_id) DO UPDATE SET ready_at = excluded.ready_at
        WHERE global_combat_cooldowns.ready_at <= ?
    """, (role_id, now + attack.cooldown_ms, now)).rowcount
    if not ready:
        return None
    damage = min(hp, attack.damage)
    remaining = hp - damage
    database.execute("""
        INSERT INTO global_combat_targets (character_id, scene_class, scene_instance, server_id, hp)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (character_id, scene_class, scene_instance, server_id) DO UPDATE SET hp = excluded.hp
    """, (role_id, scene.class_id, scene.instance, target_id, remaining))
    return remaining, damage

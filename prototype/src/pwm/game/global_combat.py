"""Authored combat profiles for the local Global game server."""

from dataclasses import dataclass
from graphlib import TopologicalSorter
from random import random, randrange
from sqlite3 import IntegrityError, ProgrammingError

from pwm.config.models import Loot
from pwm.db.transaction import has_transaction
from pwm.game.global_inventory import MAX_ITEM_INTEGER, consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_missions import COMPLETED, MAX_EXPERIENCE, mission_stage
from pwm.protocol.global_wire import integer, real, scalar_fields

USE_SKILL = 12890
BREAK_CURRENT_SKILL = 10177
ASSIGN_SKILL_BAR = 10579
PRACTICE_SKILL_UPGRADE = 11967
RESET_PRACTICE_SKILLS = 12384
SYNC_SKILLS = 11754
SYNC_SKILL_BAR = 12914
USE_SKILL_RESULT = 10639
TARGET_HP = 10672
SHOW_DAMAGE = 10708
SKILL_FINISH = 10937
DELETE_OBJECT = 10528
TARGET_DAMAGE_FROM_PLAYER = 7
BREAK_FINISH = 1
NORMAL_FINISH = 2
ATTACK_FIELDS = {1: 0, 2: 0} | dict.fromkeys(range(3, 13), 5)
NORMAL_SKILL_BAR_SLOTS = range(1, 14)
SKILL_BAR_SIZE = 28
NORMAL_SKILL_ID_RADIX = 100
EXTENDED_SKILL_ID_START = 1_000_000_000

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

SHARED_SPAWN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_shared_combat_spawns (
        scene_class INTEGER NOT NULL,
        scene_instance INTEGER NOT NULL,
        actor_id INTEGER NOT NULL,
        hp INTEGER NOT NULL CHECK (hp BETWEEN 0 AND max_hp),
        max_hp INTEGER NOT NULL CHECK (max_hp BETWEEN 1 AND 2147483647),
        generation INTEGER NOT NULL CHECK (typeof(generation) = 'integer' AND generation > 0),
        respawn_at_ms INTEGER CHECK ((hp = 0) = (respawn_at_ms IS NOT NULL)),
        corpse_until_ms INTEGER,
        PRIMARY KEY (scene_class, scene_instance, actor_id)
    )
"""

COMBAT_COOLDOWN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_combat_cooldowns (
        character_id INTEGER PRIMARY KEY REFERENCES global_roles (character_id) ON DELETE CASCADE,
        ready_at INTEGER NOT NULL
    )
"""

GROUPED_COMBAT_COOLDOWN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_combat_group_cooldowns (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        cooldown_id INTEGER NOT NULL CHECK (cooldown_id BETWEEN 1 AND 2147483647),
        ready_at INTEGER NOT NULL,
        PRIMARY KEY (character_id, cooldown_id)
    )
"""

SKILL_BAR_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_skill_bar (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 13),
        skill_id INTEGER NOT NULL CHECK (skill_id BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, slot),
        UNIQUE (character_id, skill_id)
    )
"""

PRACTICE_SKILL_RANK_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_skill_ranks (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        skill_id INTEGER NOT NULL CHECK (skill_id BETWEEN 1 AND 2147483647),
        rank INTEGER NOT NULL CHECK (rank = 2),
        PRIMARY KEY (character_id, skill_id)
    )
"""

PRACTICE_SKILL_LEARN_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_skill_learns (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        skill_id INTEGER NOT NULL CHECK (skill_id BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, skill_id)
    )
"""


@dataclass(frozen=True)
class AttackEffect:
    damage: int
    radius: float
    cooldown_ms: int
    area_radius: float = 0
    hits: int = 1
    mana_cost: int = 0
    cooldown_id: int | None = None
    cooldown_by_id: bool = False
    cast_ms: int = 0


@dataclass(frozen=True)
class PreparedAttack:
    """Keep the request and its validated animation until the cast finishes."""

    skill_id: int
    target_id: int
    effect: AttackEffect
    direction: tuple[float, float, float]
    position: tuple[float, float, float]
    visible_shared: dict[int, int] | None


@dataclass(frozen=True)
class BasicAttack:
    skill_id: int
    followup_skill_ids: tuple[int, ...]
    min_level: int
    effect: AttackEffect


@dataclass(frozen=True)
class PracticeSkillUpgrade:
    silver_cost: int
    effect: AttackEffect
    spirit_cost: int = 0
    rank_two_skill_id: int | None = None
    requires_learning: bool = False


@dataclass(frozen=True)
class PracticeCounterBuff:
    """Define the client effect and full duration of an authored counter buff."""

    id: int
    duration_ms: int


@dataclass(frozen=True)
class VictoryDrop:
    """Describe one stack of ground loot for defeating a shared target."""

    item_id: int
    quantity: int
    first_roll_only: bool = False


@dataclass(frozen=True)
class VictoryDropPool:
    """Describe independent weighted ground rewards for one defeat."""

    entries: tuple[tuple[int, VictoryDrop], ...]
    no_drop_weight: int
    rolls: int = 1
    count_weights: tuple[int, ...] = ()

    @classmethod
    def parse(cls, profile):
        """Load a weighted pool with an optional empty outcome and roll count.

        Args:
            profile: Authored dictionary describing the pool.

        Returns:
            The validated pool, with one roll when the count is omitted.

        Raises:
            ValueError: The pool definition, weights or roll count are invalid.
        """
        if (
            not isinstance(profile, dict)
            or profile.keys() - {"no_drop_weight", "rolls", "count_weights"} != {"entries"}
            or not isinstance(profile["entries"], list)
            or not profile["entries"]
        ):
            raise ValueError("A victory drop pool requires item entries")
        no_drop_weight = profile.get("no_drop_weight", 0)
        if type(no_drop_weight) is not int or not 0 <= no_drop_weight <= MAX_ITEM_INTEGER:
            raise ValueError("Invalid empty victory drop weight")
        rolls = profile.get("rolls", 1)
        if type(rolls) is not int or not 1 <= rolls <= 100:
            raise ValueError("A victory drop pool requires an integer roll count from 1 to 100")
        weights = profile.get("count_weights", [])
        if "count_weights" in profile and (
            "no_drop_weight" in profile
            or not isinstance(weights, list)
            or len(weights) != 4
            or any(type(w) is not int or not 0 <= w <= MAX_ITEM_INTEGER for w in weights)
            or not any(weights[1:])
        ):
            raise ValueError("Provide four stack count weights instead of no_drop_weight")
        entries = []
        for entry in profile["entries"]:
            if (
                not isinstance(entry, dict)
                or entry.keys() - {"first_roll_only"} != {"item_id", "quantity", "weight"}
                or type(entry.get("first_roll_only", False)) is not bool
                or not all(positive_item_integer(entry[k]) for k in ("item_id", "quantity", "weight"))
            ):
                raise ValueError("A victory drop pool entry requires a positive item, quantity and weight")
            entries.append(
                (entry["weight"], VictoryDrop(entry["item_id"], entry["quantity"], entry.get("first_roll_only", False)))
            )
        return cls(tuple(entries), no_drop_weight, rolls, tuple(weights))

    def draw(self):
        """Draw zero to three stacks per round, skipping ineligible rewards without rerolling."""
        total_weight = sum(weight for weight, _ in self.entries) + self.no_drop_weight
        for index in range(self.rolls):
            count = 1
            if self.count_weights:
                outcome = randrange(sum(self.count_weights))
                for count, weight in enumerate(self.count_weights):
                    if outcome < weight:
                        break
                    outcome -= weight
            for _ in range(count):
                roll = randrange(total_weight)
                for weight, drop in self.entries:
                    if roll < weight:
                        if not index or not drop.first_roll_only:
                            yield drop
                        break
                    roll -= weight


@dataclass(frozen=True)
class CombatTarget:
    hp: int
    requires_mission: int | None = None
    requires_defeated: tuple[int, ...] = ()
    experience: int = 0
    practice_counter_damage: int = 0
    shared_respawn_ms: int | None = None
    practice_counter_buff: PracticeCounterBuff | None = None
    shared_corpse_ms: int = 0
    victory_drop: VictoryDrop | None = None
    shared_respawn_ids: range | None = None
    victory_drop_pool: VictoryDropPool | None = None
    min_solo_drop_level: int = 0
    loot: Loot | None = None

    def victory_drop_options(self):
        """List the possible item rewards for validation at startup."""
        if self.loot is not None:
            totals = {}
            bonus = {}
            for row in self.loot.items:
                if self.loot.roll == "one" and row.chance is not None:
                    bonus[row.id] = max(bonus.get(row.id, 0), row.quantity)
                else:
                    totals[row.id] = totals.get(row.id, 0) + row.quantity
            return tuple(
                VictoryDrop(key, totals.get(key, 0) + bonus.get(key, 0)) for key in totals.keys() | bonus.keys()
            )
        if self.victory_drop_pool is not None:
            return tuple(drop for _, drop in self.victory_drop_pool.entries)
        return (self.victory_drop,) if self.victory_drop is not None else ()

    def draw_victory_drops(self):
        """Resolve this target's ground loot for one victory.

        Yields:
            Each ground reward as a separate stack, including repeated items.
        """
        if self.loot is not None:
            for _ in range(self.loot.rolls):
                for item_id, quantity in self.loot.draw(random).items():
                    yield VictoryDrop(item_id, quantity)
        elif self.victory_drop_pool is not None:
            yield from self.victory_drop_pool.draw()
        elif self.victory_drop is not None:
            yield self.victory_drop

    def wire_id(self, actor_id, generation):
        """Return the outward ID of one life without reusing IDs in this slot.

        Args:
            actor_id: Stable slot ID, also used to publish the first life.
            generation: Saved life number starting at one.

        Returns:
            Published object ID, or None when the configured range is exhausted.
        """
        if self.shared_respawn_ids is None or generation == 1:
            return actor_id
        index = generation - 2
        return self.shared_respawn_ids[index] if index < len(self.shared_respawn_ids) else None

    def available(self, health):
        return all(health.get(server_id) == 0 for server_id in self.requires_defeated)


@dataclass(frozen=True)
class SkillBar:
    known_skills: dict[int, int]
    editable_slots: frozenset[int]
    default_slots: dict[int, int]
    unlock_mission: int | None
    attack_skills: dict[int, AttackEffect]
    practice_upgrades: dict[int, PracticeSkillUpgrade]
    allow_slot_moves: bool = False
    allow_quick_config: bool = False
    reset_item_id: int | None = None

    @property
    def learning_skills(self):
        """Return canonical IDs that must be learned before use."""
        return {skill for skill, upgrade in self.practice_upgrades.items() if upgrade.requires_learning}

    def skill_id_at_rank(self, skill, rank):
        """Resolve the outward ID that represents a canonical skill and rank.

        Args:
            skill: Canonical configured skill ID.
            rank: Current level, including zero for an unlearned skill.

        Returns:
            The ID to send in the skill snapshot or use on the panel.
        """
        if rank == 0:
            return skill - 1
        if rank == 2 and skill in self.practice_upgrades:
            return self.practice_upgrades[skill].rank_two_skill_id or skill
        return skill

    def active_skill_ids(self, ranks):
        """Map the role's currently usable skill IDs to canonical IDs.

        Args:
            ranks: Saved practice ranks keyed by canonical skill ID.

        Returns:
            The outward-to-canonical mapping in the configured skill order.
        """
        return {
            self.skill_id_at_rank(skill, rank): skill
            for skill in self.known_skills
            if (rank := ranks.get(skill, 1)) != 0
        }

    def allows(self, slot, skill_id):
        return slot in self.editable_slots and skill_id in self.known_skills

    def unlocked(self, database, role_id):
        return self.unlock_mission is None or (mission_stage(database, role_id, self.unlock_mission) or 0) >= COMPLETED


def parse_attack_effect(row):
    """Validate authored damage, geometry, cooldown, MP cost and cast delay.

    A configured cooldown ID identifies the client's corresponding timer.
    When requested, the same ID selects an independent server deadline.

    Args:
        row: JSON object describing a single attack effect.

    Returns:
        The validated attack effect.

    Raises:
        ValueError: The object contains an invalid key or numeric value.
    """
    required = {"damage", "radius", "cooldown_ms"}
    optional = {"area_radius", "hits", "mana_cost", "cooldown_id", "cooldown_by_id", "cast_ms"}
    if (
        not isinstance(row, dict)
        or row.keys() - optional != required
        or not all(positive_item_integer(row[key]) for key in ("damage", "cooldown_ms"))
        or ("cooldown_id" in row and not positive_item_integer(row["cooldown_id"]))
        or ("cast_ms" in row and not positive_item_integer(row["cast_ms"]))
        or type(row.get("cooldown_by_id", False)) is not bool
        or (row.get("cooldown_by_id") and "cooldown_id" not in row)
        or type(row["radius"]) not in (int, float)
        or not 0 < row["radius"] <= 1e7
        or type(row.get("area_radius", 0)) not in (int, float)
        or not 0 <= row.get("area_radius", 0) <= 1e7
        or not positive_item_integer(row.get("hits", 1))
        or type(row.get("mana_cost", 0)) is not int
        or not 0 <= row.get("mana_cost", 0) <= MAX_ITEM_INTEGER
    ):
        raise ValueError("Invalid combat skill effect")
    return AttackEffect(**row)


def parse_combat(profile, scenes, missions, *, loot=None):
    """Build the attack, target, and skill bar definitions for a local profile.

    Check target dependencies before play so a missing scene, missing target,
    or circular prerequisite cannot make a configured encounter unreachable.
    Counter buffs are allowed on targets that deal authored counter damage.
    Personal victory drops require a shared target and a valid ground position.
    Opted-in respawn IDs reserve a disjoint interval below dynamic scene objects.

    Args:
        profile: Optional JSON combat settings.
        loot: Additional rewards keyed by NPC data ID.
        scenes: Available scenes keyed by class ID.
        missions: Available missions keyed by mission ID.

    Returns:
        The attack, target, and skill bar mappings.

    Raises:
        ValueError: A definition or reference is invalid.
    """
    loot = loot or {}
    unused = set(loot)
    if profile is None:
        if loot:
            raise ValueError("TOML loot requires a combat profile")
        return {}, {}, {}
    required = {"attacks", "targets"}
    if (
        not isinstance(profile, dict)
        or profile.keys() - {"skill_bar", "victory_drop_pools"} != required
        or not all(isinstance(profile[key], list) and profile[key] for key in required)
    ):
        raise ValueError("A combat profile requires attack and target lists")
    pool_catalog = profile.get("victory_drop_pools", {})
    if not isinstance(pool_catalog, dict):
        raise ValueError("Combat victory drop pools must be an ID map")
    victory_drop_pools = {}
    for key, definition in pool_catalog.items():
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or str(int(key)) != key
            or not positive_item_integer(int(key))
        ):
            raise ValueError("Invalid combat victory drop pool ID")
        victory_drop_pools[int(key)] = VictoryDropPool.parse(definition)
    attacks = {}
    for entry in profile["attacks"]:
        integer_fields = {"skill_id", "min_level", "damage", "cooldown_ms"}
        if (
            not isinstance(entry, dict)
            or entry.keys() - {"followup_skill_ids"} != integer_fields | {"profession", "radius"}
            or not all(positive_item_integer(entry[field]) for field in integer_fields)
            or not (
                entry["profession"] == 0
                and type(entry["profession"]) is int
                or positive_item_integer(entry["profession"])
            )
            or type(entry["radius"]) not in (int, float)
            or not 0 < entry["radius"] <= 1e7
        ):
            raise ValueError("Invalid basic attack profile")
        followups = entry.get("followup_skill_ids", [])
        if (
            not isinstance(followups, list)
            or not all(map(positive_item_integer, followups))
            or len({entry["skill_id"], *followups}) != len(followups) + 1
        ):
            raise ValueError("Invalid basic attack follow-up skills")
        profession = entry["profession"]
        if profession in attacks:
            raise ValueError("Duplicate basic attack profession")
        effect = parse_attack_effect({key: entry[key] for key in ("damage", "radius", "cooldown_ms")})
        attacks[profession] = BasicAttack(entry["skill_id"], tuple(followups), entry["min_level"], effect)

    targets = {}
    respawn_ranges = {}
    optional = {
        "requires_mission",
        "requires_defeated",
        "experience",
        "practice_counter_damage",
        "practice_counter_buff",
        "shared_respawn_ms",
        "shared_corpse_ms",
        "victory_drop",
        "shared_respawn_ids",
        "victory_drop_pool",
        "victory_drop_pool_id",
        "min_solo_drop_level",
    }
    for entry in profile["targets"]:
        if (
            not isinstance(entry, dict)
            or entry.keys() - optional != {"scene_class", "server_id", "hp"}
            or not all(positive_item_integer(entry[key]) for key in ("scene_class", "server_id", "hp"))
        ):
            raise ValueError("Invalid combat target profile")
        experience = entry.get("experience", 0)
        if type(experience) is not int or not 0 <= experience <= MAX_EXPERIENCE:
            raise ValueError("Invalid combat target experience")
        counter = entry.get("practice_counter_damage", 0)
        if type(counter) is not int or not 0 <= counter <= MAX_ITEM_INTEGER:
            raise ValueError("Invalid practice counter damage")
        buff = None
        if "practice_counter_buff" in entry:
            fields = entry["practice_counter_buff"]
            if (
                not counter
                or not isinstance(fields, dict)
                or fields.keys() != {"id", "duration_ms"}
                or not all(map(positive_item_integer, fields.values()))
            ):
                raise ValueError("A practice counter buff requires damage, an effect ID, and positive duration")
            buff = PracticeCounterBuff(**fields)
        scene_class, server_id = entry["scene_class"], entry["server_id"]
        scene = scenes.get(scene_class)
        npc = next((npc for npc in scene.npcs if npc.server_id == server_id), None) if scene is not None else None
        if npc is None:
            raise ValueError("Combat target is missing from its scene")
        mission_id = entry.get("requires_mission")
        if mission_id is not None and (not positive_item_integer(mission_id) or mission_id not in missions):
            raise ValueError("Combat target requires an unknown mission")
        key = (scene_class, server_id)
        if key in targets:
            raise ValueError("Duplicate combat target")
        predecessors = entry.get("requires_defeated", [])
        if (
            not isinstance(predecessors, list)
            or not all(map(positive_item_integer, predecessors))
            or len(predecessors) != len(set(predecessors))
        ):
            raise ValueError("Invalid combat target prerequisites")
        respawn_ms = entry.get("shared_respawn_ms")
        if "shared_respawn_ms" in entry and (
            not positive_item_integer(respawn_ms) or mission_id is not None or predecessors or counter
        ):
            raise ValueError("A shared respawn requires a positive delay and an independent combat target")
        corpse_ms = entry.get("shared_corpse_ms", 0)
        if "shared_corpse_ms" in entry and (respawn_ms is None or not positive_item_integer(corpse_ms)):
            raise ValueError("A shared corpse requires a positive lifetime and a shared respawn")
        respawn_ids = None
        if "shared_respawn_ids" in entry:
            bounds = entry["shared_respawn_ids"]
            if (
                respawn_ms is None
                or not isinstance(bounds, list)
                or len(bounds) != 2
                or not all(type(bound) is int for bound in bounds)
                or not (1 << 29) <= bounds[0] <= bounds[1] < (1 << 30)
            ):
                raise ValueError("Shared respawn IDs require a shared respawn and a range from 2**29 to 2**30 - 1")
            start, end = bounds
            respawn_ids = range(start, end + 1)
            ranges = respawn_ranges.setdefault(scene_class, [])
            if any(actor.server_id in respawn_ids for actor in scene.npcs) or any(
                start < reserved.stop and reserved.start <= end for reserved in ranges
            ):
                raise ValueError("Shared respawn IDs overlap another scene actor or range")
            ranges.append(respawn_ids)
        victory_drop = None
        victory_drop_pool = None
        drop_sources = entry.keys() & {"victory_drop", "victory_drop_pool", "victory_drop_pool_id"}
        reward = loot.get(npc.data_id)
        if reward is not None:
            unused.discard(npc.data_id)
            drop_sources.add("loot")
        minimum = entry.get("min_solo_drop_level", 0)
        if "min_solo_drop_level" in entry and (
            not positive_item_integer(minimum) or not drop_sources or scene.party_ground_loot
        ):
            raise ValueError("A solo reward level requires an individual drop and a positive threshold")
        if len(drop_sources) > 1:
            raise ValueError("A target can configure only one victory drop source")
        if drop_sources and (
            respawn_ms is None or not scene.accepts_saved_position(npc.position, scene.ground_profile)
        ):
            raise ValueError("A victory drop requires a shared target and a ground position")
        if "victory_drop" in entry:
            fields = entry["victory_drop"]
            if (
                not isinstance(fields, dict)
                or fields.keys() != {"item_id", "quantity"}
                or not all(map(positive_item_integer, fields.values()))
            ):
                raise ValueError("A victory drop requires a valid item and quantity")
            victory_drop = VictoryDrop(**fields)
        if "victory_drop_pool" in entry:
            victory_drop_pool = VictoryDropPool.parse(entry["victory_drop_pool"])
        if "victory_drop_pool_id" in entry:
            pool_id = entry["victory_drop_pool_id"]
            if not positive_item_integer(pool_id) or pool_id not in victory_drop_pools:
                raise ValueError("Combat target requires an unknown victory drop pool")
            victory_drop_pool = victory_drop_pools[pool_id]
        targets[key] = CombatTarget(
            entry["hp"],
            mission_id,
            tuple(predecessors),
            experience,
            counter,
            respawn_ms,
            buff,
            corpse_ms,
            victory_drop,
            respawn_ids,
            victory_drop_pool,
            minimum,
            reward,
        )
    if unused:
        raise ValueError(f"No combat targets for loot IDs: {sorted(unused)}")
    phases = {}
    for (scene_class, server_id), target in targets.items():
        predecessors = [(scene_class, predecessor) for predecessor in target.requires_defeated]
        if any(
            key not in targets
            or targets[key].requires_mission != target.requires_mission
            or targets[key].shared_respawn_ms is not None
            for key in predecessors
        ):
            raise ValueError("Combat target prerequisites must reference targets in its scene and mission")
        phases[(scene_class, server_id)] = predecessors
    TopologicalSorter(phases).prepare()
    return attacks, targets, parse_skill_bars(profile.get("skill_bar", []), attacks, missions)


def parse_skill_bars(entries, attacks, missions):
    """Validate visible and editable skill bar positions per profession.

    Moving a visible binding is an explicit choice for a local profile. Keep
    the basic attack and fixed positions outside that operation. A rank-two
    outward ID must be unique within its profession. Quick configuration is
    opt-in because it replaces saved assignments with the local profile's defaults.

    Args:
        entries: JSON skill bar definitions.
        attacks: Basic attacks keyed by profession.
        missions: Configured missions keyed by ID.

    Returns:
        The skill bar definitions keyed by profession.

    Raises:
        ValueError: A skill, position, or unlock rule is invalid.
    """
    if not isinstance(entries, list):
        raise ValueError("Skill bar profiles must be a list")
    bars = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() - {
            "default_slots",
            "unlock_mission",
            "attack_skills",
            "allow_slot_moves",
            "practice_upgrades",
            "allow_quick_config",
            "reset_item_id",
        } != {"profession", "known_skills", "editable_slots"}:
            raise ValueError("A skill bar profile requires a profession, known_skills and editable_slots")
        profession, skills, slots = (entry[key] for key in ("profession", "known_skills", "editable_slots"))
        allow_slot_moves = entry.get("allow_slot_moves", False)
        allow_quick_config = entry.get("allow_quick_config", False)
        if (
            type(profession) is not int
            or profession not in attacks
            or profession in bars
            or not isinstance(skills, list)
            or not skills
            or not all(map(positive_item_integer, skills))
            or len(set(skills)) != len(skills)
            or not isinstance(slots, list)
            or not slots
            or not all(type(slot) is int and slot in NORMAL_SKILL_BAR_SLOTS for slot in slots)
            or len(set(slots)) != len(slots)
            or type(allow_slot_moves) is not bool
            or type(allow_quick_config) is not bool
        ):
            raise ValueError("Invalid normal skill bar profile")
        attack = attacks[profession]
        if {attack.skill_id, *attack.followup_skill_ids}.intersection(skills):
            raise ValueError("Normal skill bar profiles require distinct non-basic skills")
        levels = {skill: skill % NORMAL_SKILL_ID_RADIX for skill in skills}
        if any(
            not NORMAL_SKILL_ID_RADIX <= skill < EXTENDED_SKILL_ID_START or not level for skill, level in levels.items()
        ):
            raise ValueError("Known skills must use the normal SkillExId encoding")
        defaults = entry.get("default_slots", {})
        valid_slots = {str(slot) for slot in range(1, SKILL_BAR_SIZE)}
        if (
            not isinstance(defaults, dict)
            or not defaults.keys() <= valid_slots
            or any(not positive_item_integer(skill) or skill not in levels for skill in defaults.values())
            or len(defaults.values()) != len(set(defaults.values()))
        ):
            raise ValueError("Invalid default skill bar slots")
        unlock = entry.get("unlock_mission")
        if unlock is not None and (not positive_item_integer(unlock) or unlock not in missions):
            raise ValueError("Skill bar unlock requires a configured mission")
        skills = entry.get("attack_skills", {})
        if not isinstance(skills, dict) or not skills.keys() <= {str(skill) for skill in levels}:
            raise ValueError("Attack effects require known combat skills")
        upgrades = entry.get("practice_upgrades", {})
        if not isinstance(upgrades, dict) or not upgrades.keys() <= skills.keys():
            raise ValueError("Practice upgrades require a configured attack effect")
        practice_upgrades = {}
        reserved_skill_ids = {attack.skill_id, *attack.followup_skill_ids, *levels}
        for skill, upgrade in upgrades.items():
            skill_id = int(skill)
            if (
                levels[skill_id] != 1
                or not isinstance(upgrade, dict)
                or upgrade.keys() - {"spirit_cost", "rank_two_skill_id", "requires_learning"}
                != {"silver_cost", "effect"}
                or not positive_item_integer(upgrade["silver_cost"])
            ):
                raise ValueError("A practice upgrade requires a rank-one skill and a positive silver cost")
            spirit_cost = upgrade.get("spirit_cost", 0)
            if type(spirit_cost) is not int or not 0 <= spirit_cost <= MAX_ITEM_INTEGER:
                raise ValueError("Practice upgrade Spirit cost must be a non-negative integer")
            requires_learning = upgrade.get("requires_learning", False)
            if type(requires_learning) is not bool:
                raise ValueError("A practice skill learning rule must be boolean")
            if requires_learning and skill_id - 1 in reserved_skill_ids:
                raise ValueError("An unlearned practice skill ID must be distinct")
            rank_two_id = upgrade.get("rank_two_skill_id")
            if "rank_two_skill_id" in upgrade:
                if (
                    not positive_item_integer(rank_two_id)
                    or not NORMAL_SKILL_ID_RADIX <= rank_two_id < EXTENDED_SKILL_ID_START
                    or rank_two_id % NORMAL_SKILL_ID_RADIX != 2
                    or rank_two_id in reserved_skill_ids
                ):
                    raise ValueError(
                        "A practice rank-two skill ID must be distinct and use the normal rank-two encoding"
                    )
                reserved_skill_ids.add(rank_two_id)
            practice_upgrades[skill_id] = PracticeSkillUpgrade(
                upgrade["silver_cost"],
                parse_attack_effect(upgrade["effect"]),
                spirit_cost,
                rank_two_id,
                requires_learning,
            )
        reset_item_id = entry.get("reset_item_id")
        if "reset_item_id" in entry and (not positive_item_integer(reset_item_id) or not practice_upgrades):
            raise ValueError("Skill reset requires an authored item and practice upgrades")
        bars[profession] = SkillBar(
            levels,
            frozenset(slots),
            {int(slot): skill for slot, skill in defaults.items()},
            unlock,
            {int(skill): parse_attack_effect(effect) for skill, effect in skills.items()},
            practice_upgrades,
            allow_slot_moves,
            allow_quick_config,
            reset_item_id,
        )
    return bars


def skill_bar_arguments(payload):
    """Decode a single assignment or a full-layout request.

    Quick Config uses the empty skill ID with the full-layout flag. The
    native client sends index -1 when the form selector is hidden and zero
    for form zero. Both restore the single layout in the local profile.

    Args:
        payload: Protobuf body of the panel request.

    Returns:
        The requested slot, skill ID and full-layout flag, or None if malformed.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) != len(values) or 1 not in values or 2 not in values:
        return None
    slot, skill, change_all = values[1], values[2], values.get(3, 0)
    if change_all == 0 or (change_all == 1 and skill == 2**64 - 1 and slot in (0, 2**64 - 1)):
        return slot, skill, bool(change_all)


def recovery_type(payload):
    """Read an ordinary practice revival with an absent or false impact flag.

    Args:
        payload: Encoded recovery request.

    Returns:
        The recovery type, or None for unsupported modes or invalid fields.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) and values.get(1) in (0, 2, 5) and values.get(2, 0) == 0:
        return values[1]


def practice_skill_upgrade_argument(payload):
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0}))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) == len(values) == 2 and values.get(2) == 0 and positive_item_integer(values.get(1)):
        return values[1]


def load_practice_skill_ranks(database, role_id, profile):
    """Read tracked ranks and include zero for skills awaiting their first rank.

    The separate first-rank table keeps the existing rank-two table compatible
    with databases created by prior servers.

    Args:
        database: Open game database connection.
        role_id: Character whose training progress is loaded.
        profile: Profession's combat skill configuration.

    Returns:
        Configured training ranks keyed by canonical skill ID.
    """
    if not profile.practice_upgrades:
        return {}
    learning = profile.learning_skills
    ranks = dict.fromkeys(learning, 0)
    if learning:
        ranks.update(
            (skill, 1)
            for (skill,) in database.execute(
                """
            SELECT skill_id FROM global_practice_skill_learns WHERE character_id = ?
        """,
                (role_id,),
            )
            if skill in learning
        )
    ranks.update(
        (skill, rank)
        for skill, rank in database.execute(
            """
        SELECT skill_id, rank FROM global_practice_skill_ranks WHERE character_id = ?
    """,
            (role_id,),
        )
        if skill in profile.practice_upgrades
    )
    return ranks


def save_practice_skill_learn(database, role_id, skill_id):
    """Save the first rank of a skill inside the training transaction.

    Args:
        database: Open game database transaction.
        role_id: Character receiving the first rank.
        skill_id: Canonical skill ID.

    Raises:
        IntegrityError: The first rank could not be saved.
    """
    saved = database.execute("INSERT INTO global_practice_skill_learns VALUES (?, ?)", (role_id, skill_id))
    if saved.rowcount != 1:
        raise IntegrityError("Could not save practice skill first rank")


def save_practice_skill_rank(database, role_id, skill_id):
    saved = database.execute(
        """
        INSERT INTO global_practice_skill_ranks (character_id, skill_id, rank) VALUES (?, ?, 2)
    """,
        (role_id, skill_id),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save practice skill rank")


def reset_practice_skill_ranks(database, role_id, profile):
    """Spend one configured item and return bought ranks to the first rank.

    The saved first rank keeps learned skills active independently of their
    rank-two rows. Preserve it for an older rank acquired before the profile
    required explicit learning. Panel bindings already store the canonical ID.

    Args:
        database: Connection in the write transaction checking the role's reset eligibility.
        role_id: Current role owning the skills and the consumable.
        profile: Profession's active reset and skill rules.

    Returns:
        Updated backpack slots or None when no reset can be performed.

    Raises:
        IntegrityError: A validated item or skill update was not saved.
    """
    upgraded = {skill for skill, rank in load_practice_skill_ranks(database, role_id, profile).items() if rank == 2}
    if not upgraded:
        return None
    for slot, stack in load_bag(database, role_id).items():
        if stack.item_id == profile.reset_item_id:
            break
    else:
        return None
    slots = consume_item_stack(database, role_id, slot, stack, 1)
    if learning := profile.learning_skills & upgraded:
        learned = {
            skill
            for (skill,) in database.execute(
                """
            SELECT skill_id FROM global_practice_skill_learns WHERE character_id = ?
        """,
                (role_id,),
            )
        }
        for skill in sorted(learning - learned):
            save_practice_skill_learn(database, role_id, skill)
    deleted = database.executemany(
        """
        DELETE FROM global_practice_skill_ranks WHERE character_id = ? AND skill_id = ?
    """,
        ((role_id, skill) for skill in sorted(upgraded)),
    )
    if deleted.rowcount != len(upgraded):
        raise IntegrityError("Could not reset the validated practice skill ranks")
    return slots


def skill_bar_slots(database, role_id, profile, basic_skill, available_skills):
    """Load panel bindings for skills the character can currently use.

    Args:
        database: Open game database connection.
        role_id: Character whose panel is loaded.
        profile: Profession's combat skill configuration.
        basic_skill: Basic attack ID, or -1 if unavailable.
        available_skills: Canonical IDs of the character's usable skills.

    Returns:
        Panel position IDs in canonical form.
    """
    slots = [-1] * SKILL_BAR_SIZE
    slots[0] = basic_skill
    available = set(available_skills)
    for slot, skill_id in profile.default_slots.items():
        if skill_id in available:
            slots[slot] = skill_id
    for slot, skill_id in database.execute(
        "SELECT slot, skill_id FROM global_skill_bar WHERE character_id = ?",
        (role_id,),
    ):
        if skill_id in available and profile.allows(slot, skill_id):
            if skill_id in slots:
                slots[slots.index(skill_id)] = -1
            slots[slot] = skill_id
    return slots


def skill_bar_message(slots, active_ids):
    """Encode panel positions using the role's active skill IDs.

    Args:
        slots: Panel positions containing canonical skill IDs or empty markers.
        active_ids: The role's outward-to-canonical skill ID mapping.

    Returns:
        The encoded panel payload, including unchanged basic and empty positions.
    """
    outward_ids = {canonical: active for active, canonical in active_ids.items()}
    return b"".join(integer(1, outward_ids.get(skill, skill)) for skill in slots)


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


def target_free_skill_id(payload, *, allow_selected_target=False):
    """Read a self-directed action from a native cast.

    Some self-directed skills keep the selected actor in the outgoing cast.
    Accept that field only for callers whose action ignores the actor.

    Args:
        payload: Encoded skill request with its native coordinate fields.
        allow_selected_target: Whether a positive selected actor may be present.

    Returns:
        The positive skill ID, or None if the cast lacks the native fields.
    """
    try:
        fields = list(scalar_fields(payload, wire_types=ATTACK_FIELDS))
    except (IndexError, ValueError):
        return None
    values = dict(fields)
    if len(fields) != len(values):
        return None
    if allow_selected_target and 2 in values and not positive_item_integer(values.pop(2)):
        return None
    if values.keys() == ATTACK_FIELDS.keys() - {2} and positive_item_integer(values[1]):
        return values[1]
    return None


BALL_SKILLS = {911901: "shoot_ball", 912001: "protect_ball", 912101: "snatch_ball"}


def ball_skill_action(payload):
    """Match a target-free cast to its authored round action.

    Args:
        payload: Encoded skill request with its native coordinate fields.

    Returns:
        The authored round action, or None for any other skill request.
    """
    return BALL_SKILLS.get(target_free_skill_id(payload))


def known_skill_message(skill_id, index, level=1):
    return (
        integer(1, skill_id)
        + integer(2, index)
        + integer(7, level)
        + integer(8, 0)
        + integer(11, level)
        + integer(12, 1)
        + integer(13, 1)
    )


def skill_result_message(skill_id, role_id, target_id, direction, position):
    return (
        integer(1, skill_id)
        + integer(2, role_id)
        + integer(3, target_id)
        + b"".join(real(field, value) for field, value in enumerate((*direction, *position), 4))
        + integer(10, 0)
    )


def load_target_health(database, role_id, scene):
    return dict(
        database.execute(
            """
        SELECT server_id, hp FROM global_combat_targets
        WHERE character_id = ? AND scene_class = ? AND scene_instance = ?
    """,
            (role_id, scene.class_id, scene.instance),
        ).fetchall()
    )


def attack_is_ready(database, role_id, effect, now):
    """Read the cooldown deadlines that would gate the attack.

    Both legacy and current group deadlines apply to an opted-in skill.

    Args:
        database: SQLite connection used to validate the attack.
        role_id: Attacking character.
        effect: Authored attack effect.
        now: Millisecond clock for the role's attack cooldown.

    Returns:
        Whether the active deadlines allow the attack.
    """
    group = effect.cooldown_id if effect.cooldown_by_id else None
    return (
        database.execute(
            """
        SELECT 1 FROM global_combat_cooldowns WHERE character_id = ? AND ready_at > ?
        UNION ALL
        SELECT 1 FROM global_combat_group_cooldowns WHERE character_id = ? AND cooldown_id = ? AND ready_at > ?
        LIMIT 1
    """,
            (role_id, now, role_id, group, now),
        ).fetchone()
        is None
    )


def apply_attack(database, role_id, scene, targets, effect, now, *, shared=None, shared_now=None, practice_target=None):
    """Spend a cooldown and persist attacks as one transaction.

    Group hits to a shared actor before saving its generation. Private hits
    retain the role's existing rows and can coexist with shared hits.

    Args:
        database: SQLite connection in the caller's transaction.
        role_id: Attacking character.
        scene: Active scene and instance for the hit actors.
        targets: Eligible actors and their health before the attack.
        effect: Authored damage, hits and cooldown.
        now: Millisecond clock for the role's attack cooldown.
        shared: Optional maximum health, generation, corpse lifetime and revive delay by shared actor ID.
        shared_now: Optional wall clock in milliseconds for shared respawns.
        practice_target: Target ID whose HP the match caller persists separately.

    Returns:
        Impacts containing each actor, remaining HP and damage.

    Raises:
        IntegrityError: A private or shared hit could not save its expected result.
    """
    ready_at = now + effect.cooldown_ms
    if effect.cooldown_by_id:
        cooldown = database.execute(
            """
            INSERT INTO global_combat_group_cooldowns (character_id, cooldown_id, ready_at)
            SELECT ?, ?, ? WHERE NOT EXISTS (
                SELECT 1 FROM global_combat_cooldowns WHERE character_id = ? AND ready_at > ?
            )
            ON CONFLICT (character_id, cooldown_id) DO UPDATE SET ready_at = excluded.ready_at
            WHERE global_combat_group_cooldowns.ready_at <= ?
        """,
            (role_id, effect.cooldown_id, ready_at, role_id, now, now),
        )
    else:
        cooldown = database.execute(
            """
            INSERT INTO global_combat_cooldowns (character_id, ready_at) VALUES (?, ?)
            ON CONFLICT (character_id) DO UPDATE SET ready_at = excluded.ready_at
            WHERE global_combat_cooldowns.ready_at <= ?
        """,
            (role_id, ready_at, now),
        )
    if not cooldown.rowcount:
        return ()
    impacts = []
    for _ in range(effect.hits):
        survivors = []
        for npc, hp in targets:
            damage = min(hp, effect.damage)
            remaining = hp - damage
            impacts.append((npc, remaining, damage))
            if remaining:
                survivors.append((npc, remaining))
        if not survivors:
            break
        targets = survivors
    shared = shared or {}
    private = [(npc, hp) for npc, hp, _ in impacts if npc.server_id not in shared and npc.server_id != practice_target]
    saved = database.executemany(
        """
        INSERT INTO global_combat_targets (character_id, scene_class, scene_instance, server_id, hp)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (character_id, scene_class, scene_instance, server_id) DO UPDATE SET hp = excluded.hp
    """,
        ((role_id, scene.class_id, scene.instance, npc.server_id, hp) for npc, hp in private),
    )
    if saved.rowcount != len(private):
        raise IntegrityError("Could not save all combat impacts")
    shared_impacts = {}
    for npc, remaining, damage in impacts:
        if npc.server_id in shared:
            total, _ = shared_impacts.get(npc.server_id, (0, remaining))
            shared_impacts[npc.server_id] = (total + damage, remaining)
    for actor_id, (damage, remaining) in shared_impacts.items():
        max_hp, generation, corpse_ms, delay = shared[actor_id]
        state = damage_shared_spawn(
            database,
            (scene.class_id, scene.instance, actor_id),
            max_hp=max_hp,
            expected_generation=generation,
            damage=damage,
            now_ms=shared_now,
            respawn_ms=delay,
            corpse_ms=corpse_ms,
        )
        if state is None or state.hp != remaining:
            raise IntegrityError("Could not save shared combat impact")
    return impacts


@dataclass(frozen=True)
class SharedSpawn:
    hp: int
    generation: int
    respawn_at_ms: int | None
    max_hp: int
    corpse_until_ms: int | None = None

    @property
    def visible(self):
        """Return whether the live target or its corpse is present in the scene."""
        return self.hp > 0 or self.corpse_until_ms is not None


def _validate_shared_ids(*ids):
    if not all(type(value) is int and 0 < value <= 0xFFFFFFFF for value in ids):
        raise ValueError("Shared spawn identifiers must be positive DWORDs")


def _validate_shared_time(now_ms):
    if type(now_ms) is not int or not 0 <= now_ms < 2**63:
        raise ValueError("Shared spawn time must be a nonnegative millisecond timestamp")


def _require_shared_transaction(database):
    if not has_transaction(database):
        raise ProgrammingError("Shared spawn writes require the caller's transaction")


def initialize_shared_spawns(database):
    """Create the shared spawn table or add corpse deadlines to an existing save.

    Pending respawns in old saves already lost their corpse and keep their
    original respawn deadline.

    Args:
        database: SQLite connection in the server's startup transaction.
    """
    database.execute(SHARED_SPAWN_SCHEMA)
    if "corpse_until_ms" not in {
        column[1] for column in database.execute("PRAGMA table_info(global_shared_combat_spawns)")
    }:
        database.execute("ALTER TABLE global_shared_combat_spawns ADD COLUMN corpse_until_ms INTEGER")


def load_shared_spawns(database, scene_class, scene_instance):
    """Return the saved room snapshot, including defeated targets awaiting respawn.

    Args:
        database: SQLite connection to the world state.
        scene_class: Configured scene class.
        scene_instance: Room instance of the scene class.

    Returns:
        Current shared spawn state keyed by actor ID.
    """
    _validate_shared_ids(scene_class, scene_instance)
    rows = database.execute(
        """
        SELECT actor_id, hp, generation, respawn_at_ms, max_hp, corpse_until_ms
        FROM global_shared_combat_spawns
        WHERE scene_class = ? AND scene_instance = ?
    """,
        (scene_class, scene_instance),
    )
    return {actor: SharedSpawn(*state) for actor, *state in rows}


def shared_defeat_count(spawns):
    """Count distinct targets defeated at least once, including respawned ones.

    Args:
        spawns: Current states of the eligible targets in one shared room.

    Returns:
        Number of targets with no health or a later generation.
    """
    return sum(state.hp == 0 or state.generation > 1 for state in spawns)


def damage_shared_spawn(database, key, *, max_hp, expected_generation, damage, now_ms, respawn_ms, corpse_ms=0):
    """Apply one hit and set the corpse and respawn deadlines on a killing blow.

    An unsaved target starts at max_hp in generation 1. The accepted hit that
    returns zero HP is the only winner for that generation. The respawn
    delay starts when the corpse's lifetime ends.

    Args:
        database: SQLite connection in the caller's write transaction.
        key: Scene class, instance and shared actor ID.
        max_hp: Health of an unsaved target.
        expected_generation: Life published to the attacker.
        damage: Total damage for this hit.
        now_ms: Wall clock timestamp in milliseconds.
        respawn_ms: Delay in milliseconds from removal to return.
        corpse_ms: Duration in milliseconds the corpse remains visible.

    Returns:
        Updated spawn state, or None for a stale life or defeated target.

    Raises:
        ValueError: Parameters are invalid or the deadline exceeds SQLite's range.
        IntegrityError: The accepted hit could not be saved.
    """
    _require_shared_transaction(database)
    if not isinstance(key, tuple) or len(key) != 3:
        raise ValueError("A shared spawn key requires scene class, scene instance, and actor ID")
    _validate_shared_ids(*key)
    _validate_shared_time(now_ms)
    if not positive_item_integer(max_hp) or not positive_item_integer(damage):
        raise ValueError("Shared spawn health and damage must be positive integers")
    if type(expected_generation) is not int or not 0 < expected_generation < 2**63:
        raise ValueError("Shared spawn generation must be a positive integer")
    if (
        type(respawn_ms) is not int
        or respawn_ms <= 0
        or type(corpse_ms) is not int
        or corpse_ms < 0
        or now_ms + corpse_ms + respawn_ms >= 2**63
    ):
        raise ValueError("Shared spawn delay must be positive and its deadline must fit in SQLite")
    row = database.execute(
        """
        SELECT hp, generation, max_hp FROM global_shared_combat_spawns
        WHERE scene_class = ? AND scene_instance = ? AND actor_id = ?
    """,
        key,
    ).fetchone()
    hp, generation, max_hp = row if row is not None else (max_hp, 1, max_hp)
    if hp == 0 or generation != expected_generation:
        return None
    remaining = max(0, hp - damage)
    deadline = None if remaining else now_ms + corpse_ms + respawn_ms
    corpse_until = now_ms + corpse_ms if not remaining and corpse_ms else None
    saved = database.execute(
        """
        INSERT INTO global_shared_combat_spawns
            (scene_class, scene_instance, actor_id, hp, max_hp, generation, respawn_at_ms, corpse_until_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (scene_class, scene_instance, actor_id) DO UPDATE SET
            hp = excluded.hp, respawn_at_ms = excluded.respawn_at_ms, corpse_until_ms = excluded.corpse_until_ms
    """,
        (*key, remaining, max_hp, generation, deadline, corpse_until),
    )
    if saved.rowcount != 1:
        raise IntegrityError("Could not save the shared spawn impact")
    return SharedSpawn(remaining, generation, deadline, max_hp, corpse_until)


def shared_spawn_rooms_due(database, now_ms):
    """List rooms with due corpse removals or respawns.

    Args:
        database: SQLite connection to the world state.
        now_ms: Wall clock timestamp in milliseconds.

    Returns:
        Scene class and instance pairs with a due transition.
    """
    _validate_shared_time(now_ms)
    rows = database.execute(
        """
        SELECT DISTINCT scene_class, scene_instance FROM global_shared_combat_spawns
        WHERE corpse_until_ms <= ? OR respawn_at_ms <= ? ORDER BY scene_class, scene_instance
    """,
        (now_ms, now_ms),
    )
    return tuple((scene_class, scene_instance) for scene_class, scene_instance in rows)


def remove_due_shared_corpses(database, scene_class, scene_instance, now_ms):
    """Hide expired corpses in one room within the caller's write transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        scene_class: Configured scene class.
        scene_instance: Room instance of the scene class.
        now_ms: Wall clock timestamp in milliseconds.

    Returns:
        Number of corpses removed from the room.
    """
    _require_shared_transaction(database)
    _validate_shared_ids(scene_class, scene_instance)
    _validate_shared_time(now_ms)
    return database.execute(
        """
        UPDATE global_shared_combat_spawns SET corpse_until_ms = NULL
        WHERE scene_class = ? AND scene_instance = ? AND corpse_until_ms <= ?
    """,
        (scene_class, scene_instance, now_ms),
    ).rowcount


def restore_due_shared_spawns(database, scene_class, scene_instance, now_ms):
    """Restore due lives in one room within the caller's write transaction.

    Args:
        database: SQLite connection in the caller's write transaction.
        scene_class: Configured scene class.
        scene_instance: Room instance of the scene class.
        now_ms: Wall clock timestamp in milliseconds.

    Returns:
        Restored spawn state keyed by actor ID.

    Raises:
        IntegrityError: One or more due targets could not be restored.
    """
    _require_shared_transaction(database)
    _validate_shared_ids(scene_class, scene_instance)
    _validate_shared_time(now_ms)
    scope = (scene_class, scene_instance, now_ms)
    count = database.execute(
        """
        SELECT COUNT(*) FROM global_shared_combat_spawns
        WHERE scene_class = ? AND scene_instance = ? AND respawn_at_ms <= ?
    """,
        scope,
    ).fetchone()[0]
    if not count:
        return {}
    rows = database.execute(
        """
        UPDATE global_shared_combat_spawns
        SET hp = max_hp, generation = generation + 1, respawn_at_ms = NULL, corpse_until_ms = NULL
        WHERE scene_class = ? AND scene_instance = ? AND respawn_at_ms <= ?
        RETURNING actor_id, hp, generation, max_hp
    """,
        scope,
    ).fetchall()
    if len(rows) != count:
        raise IntegrityError("Could not restore all due shared spawns in the room")
    return {actor: SharedSpawn(hp, generation, None, max_hp) for actor, hp, generation, max_hp in rows}

"""Authored combat profiles for the local Global game server."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from graphlib import TopologicalSorter
from random import random, randrange

from pwm.config.models import Loot
from pwm.db import combat
from pwm.db.combat import COMBAT_COOLDOWN_SCHEMA as COMBAT_COOLDOWN_SCHEMA
from pwm.db.combat import COMBAT_TARGET_SCHEMA as COMBAT_TARGET_SCHEMA
from pwm.db.combat import GROUPED_COMBAT_COOLDOWN_SCHEMA as GROUPED_COMBAT_COOLDOWN_SCHEMA
from pwm.db.combat import PRACTICE_SKILL_LEARN_SCHEMA as PRACTICE_SKILL_LEARN_SCHEMA
from pwm.db.combat import PRACTICE_SKILL_RANK_SCHEMA as PRACTICE_SKILL_RANK_SCHEMA
from pwm.db.combat import SHARED_SPAWN_SCHEMA as SHARED_SPAWN_SCHEMA
from pwm.db.combat import SKILL_BAR_SCHEMA as SKILL_BAR_SCHEMA
from pwm.db.combat import initialize_shared_spawns as initialize_shared_spawns
from pwm.db.combat import load_target_health as load_target_health
from pwm.db.combat import save_practice_skill_learn as save_practice_skill_learn
from pwm.db.combat import save_practice_skill_rank as save_practice_skill_rank
from pwm.db.errors import IntegrityError, ProgrammingError
from pwm.db.transaction import has_transaction
from pwm.game.global_inventory import MAX_ITEM_INTEGER, consume_item_stack, load_bag, positive_item_integer
from pwm.game.global_missions import COMPLETED, MAX_EXPERIENCE, has_prerequisite_route, mission_stage
from pwm.protocol.catalog import command_type, single_values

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
ATTACK_FIELDS = set(range(1, 13))
PRACTICE_RECOVERY_REQUEST = 12399
NORMAL_SKILL_BAR_SLOTS = range(1, 14)
SKILL_BAR_SIZE = 28
NORMAL_SKILL_ID_RADIX = 100
EXTENDED_SKILL_ID_START = 1_000_000_000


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
class PowerCombo:
    """Require two charging hits and an empowered finisher on a personal target."""

    damage_bonus: int
    mana_cost: int

    def strike(self, attack, skill_id, effect, phase, hp):
        """Resolve the third hit as an empowered attack.

        Args:
            attack: The role's ordinary basic skill and native follow-ups.
            skill_id: The actual incoming skill request.
            effect: The effect with the role's existing training adjustments.
            phase: Number of already committed charging hits.
            hp: Positive remaining health of the personal opponent.

        Returns:
            The adjusted effect and next phase, or None for an invalid strike.
        """
        if (
            phase not in (0, 1, 2)
            or skill_id not in (attack.skill_id, *attack.followup_skill_ids)
            or effect.hits != 1
            or effect.area_radius
            or effect.cast_ms
        ):
            return None
        if len(attack.followup_skill_ids) == 2:
            expected = (attack.skill_id, *attack.followup_skill_ids)
            if skill_id == attack.skill_id:
                phase = 0
            elif skill_id != expected[phase]:
                return None
        elif skill_id != attack.skill_id:
            return None
        if phase == 2:
            return replace(
                effect,
                damage=min(MAX_ITEM_INTEGER, effect.damage + self.damage_bonus),
                mana_cost=effect.mana_cost + self.mana_cost,
            ), 0
        return replace(effect, damage=min(effect.damage, hp - 1)), phase + 1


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
    power_combo: PowerCombo | None = None
    experience_levels: tuple[int, int] | None = None

    def experience_for(self, level):
        """Return the configured pool when a role is eligible to earn it.

        Args:
            level: Saved ordinary level of a potential recipient.

        Returns:
            The full experience pool, or zero outside the inclusive bounds.
        """
        if self.experience_levels is None:
            return self.experience
        minimum, maximum = self.experience_levels
        return self.experience if minimum <= level <= maximum else 0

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
        "experience_levels",
        "practice_counter_damage",
        "practice_counter_buff",
        "shared_respawn_ms",
        "shared_corpse_ms",
        "victory_drop",
        "shared_respawn_ids",
        "victory_drop_pool",
        "victory_drop_pool_id",
        "min_solo_drop_level",
        "power_combo",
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
        levels = entry.get("experience_levels")
        if "experience_levels" in entry and (
            not experience
            or not isinstance(levels, list)
            or len(levels) != 2
            or not all(map(positive_item_integer, levels))
            or levels[0] > levels[1]
        ):
            raise ValueError("Combat experience levels require positive experience and ordered bounds")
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
        combo = None
        if "power_combo" in entry:
            fields = entry["power_combo"]
            quest = missions.get(mission_id)
            objective = quest.loot if quest is not None else None
            if (
                not isinstance(fields, dict)
                or fields.keys() != {"damage_bonus", "mana_cost"}
                or not all(map(positive_item_integer, fields.values()))
                or objective is None
                or not objective.personal_targets
                or objective.count != 1
                or npc.data_id != objective.npc_data_id
                or scene_class != quest.scene_class
                or quest.copy_scene is not None
                or predecessors
                or respawn_ms is not None
            ):
                raise ValueError("An empowered combo requires a single public personal victory and positive costs")
            combo = PowerCombo(**fields)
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
            combo,
            tuple(levels) if levels is not None else None,
        )
    if unused:
        raise ValueError(f"No combat targets for loot IDs: {sorted(unused)}")
    phases = {}
    quest_targets = Counter(target.requires_mission for target in targets.values())
    for (scene_class, server_id), target in targets.items():
        if target.power_combo is not None and quest_targets[target.requires_mission] != 1:
            raise ValueError("An empowered combo must have exactly one combat target")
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


def requires_predecessor(missions, mission_id, predecessor):
    """Check whether every prerequisite route includes one specified mission.

    Search for a root without crossing the specified predecessor. The graph
    has already been validated, so one such route makes the gate optional.

    Args:
        missions: Validated missions indexed by ID.
        mission_id: Mission whose prerequisite routes are checked.
        predecessor: Mission whose mandatory status is being tested.

    Returns:
        Whether the specified mission must be turned in before this mission.
    """
    if mission_id == predecessor:
        return False
    pending = [mission_id]
    seen = {predecessor}
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        prerequisites = missions[current].prerequisites
        if not prerequisites:
            return False
        pending.extend(prerequisites)
    return True


def copy_victory_gaps(quest, destination, targets, *, scripted_quest=None):
    """Check that the battle can be won and exited on the configured route.

    Within each phase, defeat every available wave before moving to the
    next event. Hidden enemies cannot satisfy later prerequisites.

    Args:
        quest: Mission requiring defeats in a copy scene.
        destination: Registered battle scene.
        targets: Parsed combat targets indexed by scene and instance ID.
        scripted_quest: Mission owning the destination's scripted phases, if any.

    Returns:
        Diagnostics for an incorrect exit or inaccessible mission-bound enemies.
    """
    prefix = f"--game-combat: mission {quest.mission_id} in scene {destination.class_id}"
    gaps = []
    if scripted_quest is not None and scripted_quest.mission_id != quest.mission_id:
        gaps.append(f"{prefix} shares scripted copy with mission {scripted_quest.mission_id}")
    if destination.exit_to != quest.copy_source_scene_class:
        gaps.append(f"{prefix} must return to scene {quest.copy_source_scene_class}")
    copy = quest.copy_scene
    for enemy in copy.defeat_targets:
        target = targets.get((destination.class_id, enemy))
        if quest.paired_mission_id is not None:
            if target is None or target.shared_respawn_ms is None or target.requires_mission is not None:
                gaps.append(f"{prefix} requires shared couple target {enemy}")
            continue
        independent_floor_target = (
            target is not None
            and (destination.heavenfall_start or destination.abyssal_stages)
            and target.requires_mission is None
            and target.shared_respawn_ms is None
            and scripted_quest is None
            and not copy.events
        )
        if target is None or (target.requires_mission != quest.mission_id and not independent_floor_target):
            gaps.append(f"{prefix} requires mission-bound target {enemy}")
    if copy.events and not gaps:
        health = {}
        for phase in range(len(copy.events) + 1):
            visible = {
                enemy: target
                for enemy in copy.visible_npc_ids(phase)
                if (target := targets.get((destination.class_id, enemy))) is not None
            }
            while defeated := {
                enemy for enemy, target in visible.items() if enemy not in health and target.available(health)
            }:
                health.update(dict.fromkeys(defeated, 0))
        for enemy in copy.defeat_targets:
            if enemy not in health:
                gaps.append(f"{prefix} has unreachable target {enemy} in the scripted battle")
    return gaps


def mission_loot_gaps(missions, scenes, targets, *, fixed_instance_scenes=()):
    """Report unreachable loot sources and proved shortages of one-time defeats.

    Shared targets supply matching daily field objectives. A target gated by a mission
    completed on acceptance, a mandatory predecessor or a dependent mission
    cannot be defeated while the loot objective is active. Independent or
    alternative gates may be compatible. In fixed instances, each compatible
    private target adds at most one defeat, even across a restart.
    Counting all compatible gates gives an upper bound on the available credit.

    Args:
        missions: Validated missions in prerequisite order.
        scenes: Configured scenes indexed by class ID.
        targets: Parsed combat targets indexed by scene and instance ID.
        fixed_instance_scenes: Ordinary maps without another instance or reset route.

    Returns:
        Strict acceptance diagnostics for objectives without enough possible sources.
    """
    sources = defaultdict(Counter)
    populations = set()
    for scene in scenes.values():
        for actor in scene.npcs:
            target = targets.get((scene.class_id, actor.server_id))
            if target is None:
                continue
            if target.shared_respawn_ms is None:
                sources[scene.class_id, actor.data_id][target.requires_mission] += 1
            else:
                populations.add((scene.class_id, actor.data_id))

    order = {key: index for index, key in enumerate(missions)}
    gaps = []
    for mission in missions.values():
        if mission.loot is None or mission.shared_defeat_source in populations:
            continue
        gates = sources[mission.scene_class, mission.loot.npc_data_id]
        direct = gates[None] + gates[mission.mission_id]
        fixed_instance = mission.scene_class in fixed_instance_scenes
        if direct and (not fixed_instance or direct * mission.loot.per_defeat >= mission.loot.count):
            continue
        candidates = [
            missions[key]
            for key in gates
            if key is not None and key != mission.mission_id and not missions[key].complete_on_accept
        ]
        prefix = (
            f"--game-combat: mission {mission.mission_id} has no possible private defeat source "
            f"for loot NPC {mission.loot.npc_data_id} in scene {mission.scene_class}"
        )
        if mission.start_professions:
            availability = {
                job: direct
                + sum(
                    gates[gate.mission_id]
                    for gate in candidates
                    if has_prerequisite_route(gate, missions, order, profession=job, active_starter=mission.mission_id)
                )
                for job in sorted(mission.start_professions)
            }
            missing = [str(job) for job, defeats in availability.items() if not defeats]
            if missing:
                gaps.append(f"{prefix} for professions " + ", ".join(missing))
        else:
            defeats = direct + sum(
                gates[gate.mission_id]
                for gate in candidates
                if not requires_predecessor(missions, mission.mission_id, gate.mission_id)
                and not requires_predecessor(missions, gate.mission_id, mission.mission_id)
            )
            availability = {None: defeats}
            if not defeats:
                gaps.append(prefix)
        if fixed_instance:
            for job, defeats in availability.items():
                units = defeats * mission.loot.per_defeat
                if 0 < units < mission.loot.count:
                    label = f" for profession {job}" if job is not None else ""
                    gaps.append(
                        f"--game-combat: mission {mission.mission_id} can supply at most {units} of {mission.loot.count} "
                        f"loot units from private defeats in scene {mission.scene_class}{label}"
                    )
    return gaps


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


def skill_bar_arguments(payload, *, decoded=None):
    """Decode a single assignment or a full-layout request.

    Quick Config uses the empty skill ID with the full-layout flag. The
    native client sends index -1 when the form selector is hidden and zero
    for form zero. Both restore the single layout in the local profile.

    Args:
        payload: Protobuf body of the panel request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested slot, skill ID and full-layout flag, or None if malformed.
    """
    values = single_values(ASSIGN_SKILL_BAR, payload, decoded=decoded)
    if not values or not {1, 2} <= values.keys() <= {1, 2, 3}:
        return None
    slot, skill, change_all = values[1], values[2], values.get(3, 0)
    if (not change_all and skill >= 0 and slot >= 0) or (change_all and skill == -1 and slot in (0, -1)):
        return slot, skill, bool(change_all)


def recovery_type(payload, *, decoded=None):
    """Read an ordinary practice revival with an absent or false impact flag.

    Args:
        payload: Encoded recovery request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The recovery type, or None for unsupported modes or invalid fields.
    """
    values = single_values(PRACTICE_RECOVERY_REQUEST, payload, decoded=decoded)
    if values and values.keys() <= {1, 2} and values.get(1) in (0, 2, 5) and not values.get(2):
        return values[1]


def practice_skill_upgrade_argument(payload, *, decoded=None):
    """Validate a skill upgrade with an explicit zero mode.

    Args:
        payload: Unmasked Protobuf payload.
        decoded: Model supplied by the dispatcher.

    Returns:
        A positive skill ID, or None for an unsupported request.
    """
    values = single_values(PRACTICE_SKILL_UPGRADE, payload, decoded=decoded)
    if values and values.keys() == {1, 2} and values[2] == 0 and positive_item_integer(values[1]):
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
        ranks.update((skill, 1) for skill in combat.learned_skills(database, role_id) if skill in learning)
    ranks.update(
        (skill, rank) for skill, rank in combat.skill_ranks(database, role_id) if skill in profile.practice_upgrades
    )
    return ranks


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
        learned = combat.learned_skills(database, role_id)
        for skill in sorted(learning - learned):
            save_practice_skill_learn(database, role_id, skill)
    combat.reset_skill_ranks(database, role_id, upgraded)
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
    for slot, skill_id in combat.skill_slots(database, role_id):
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
    return command_type(SYNC_SKILL_BAR)(f1=[outward_ids.get(skill, skill) for skill in slots]).SerializeToString()


def attack_arguments(values):
    """Read the required identifiers from a targeted cast.

    Args:
        values: Decoded arguments keyed by Protobuf tag.

    Returns:
        The skill and target IDs, or None for missing, invalid or unexpected fields.
    """
    if not values or not values.keys() <= ATTACK_FIELDS:
        return None
    skill_id, target_id = values.get(1), values.get(2)
    if all(map(positive_item_integer, (skill_id, target_id))):
        return skill_id, target_id
    return None


def target_free_skill_id(values, *, allow_selected_target=False):
    """Read a self-directed action from a native cast.

    Some self-directed skills keep the selected actor in the outgoing cast.
    Accept that field only for callers whose action ignores the actor.

    Args:
        values: Validated skill request with its native coordinate fields.
        allow_selected_target: Whether a positive selected actor may be present.

    Returns:
        The positive skill ID, or None if the cast lacks the native fields.
    """
    if not values:
        return None
    if allow_selected_target and 2 in values:
        if not positive_item_integer(values[2]):
            return None
        values = {tag: value for tag, value in values.items() if tag != 2}
    if values.keys() == ATTACK_FIELDS - {2} and positive_item_integer(values[1]):
        return values[1]
    return None


BALL_SKILLS = {911901: "shoot_ball", 912001: "protect_ball", 912101: "snatch_ball"}


def ball_skill_action(values):
    """Match a target-free cast to its authored round action.

    Args:
        values: Validated skill request with its native coordinate fields.

    Returns:
        The authored round action, or None for any other skill request.
    """
    return BALL_SKILLS.get(target_free_skill_id(values))


def known_skill_message(skill_id, index, level=1):
    """Describe a learned skill at one position in the skill list.

    Args:
        skill_id: Skill selected by the character.
        index: Skill list position.
        level: Current skill level.

    Returns:
        Encoded skill update for the owner.
    """
    return command_type(SYNC_SKILLS)(
        f1=[skill_id], f2=[index], f7=[level], f8=[0], f11=[level], f12=[True], f13=[True]
    ).SerializeToString()


def skill_result_message(skill_id, role_id, target_id, direction, position, *, server_started=False):
    """Describe a targeted skill animation at the caster's location.

    Args:
        skill_id: Skill selected by the character.
        role_id: ID of the affected character.
        target_id: Identifier of the target in this scene.
        direction: Facing direction at the start of the cast.
        position: Caster coordinates when the animation began.
        server_started: Ask the client to begin preparation without a local cast.

    Returns:
        Serialized cast result for the player and nearby observers.
    """
    dx, dy, dz = direction
    x, y, z = position
    return command_type(USE_SKILL_RESULT)(
        f1=skill_id, f2=role_id, f3=target_id, f4=dx, f5=dy, f6=dz, f7=x, f8=y, f9=z, f10=server_started
    ).SerializeToString()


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
    return not combat.cooling_down(database, role_id, group, now)


def apply_attack(
    database,
    role_id,
    scene,
    targets,
    effect,
    now,
    *,
    shared=None,
    shared_now=None,
    practice_target=None,
    persistent_ids=(),
    leave_alive=None,
):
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
        persistent_ids: Personal open targets whose health is independent of the public line.
        leave_alive: Optional shared actor awaiting the other participant's first hit.

    Returns:
        Impacts containing each actor, remaining HP and damage.

    Raises:
        IntegrityError: A private or shared hit could not save its expected result.
    """
    ready_at = now + effect.cooldown_ms
    group = effect.cooldown_id if effect.cooldown_by_id else None
    if not combat.reserve_cooldown(database, role_id, group, now, ready_at):
        return ()
    impacts = []
    for _ in range(effect.hits):
        survivors = []
        for npc, hp in targets:
            minimum = int(npc.server_id == leave_alive)
            damage = min(hp - minimum, effect.damage)
            if damage > 0:
                remaining = hp - damage
                impacts.append((npc, remaining, damage))
                if remaining > minimum:
                    survivors.append((npc, remaining))
        if not survivors:
            break
        targets = survivors
    shared = shared or {}
    private = [(npc, hp) for npc, hp, _ in impacts if npc.server_id not in shared and npc.server_id != practice_target]
    combat.save_private_impacts(database, role_id, scene, private, persistent_ids=persistent_ids)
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
    """Require the shared spawn update and its reward to use the same transaction.

    Args:
        database: Transaction owned by the calling operation.

    Raises:
        ProgrammingError: The caller has no open database transaction.
    """
    if not has_transaction(database):
        raise ProgrammingError("Shared spawn writes require the caller's transaction")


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
    rows = combat.room_spawns(database, scene_class, scene_instance)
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
    row = combat.current_spawn(database, key)
    hp, generation, max_hp = row if row is not None else (max_hp, 1, max_hp)
    if hp == 0 or generation != expected_generation:
        return None
    remaining = max(0, hp - damage)
    deadline = None if remaining else now_ms + corpse_ms + respawn_ms
    corpse_until = now_ms + corpse_ms if not remaining and corpse_ms else None
    combat.save_impact(database, key, remaining, max_hp, generation, deadline, corpse_until)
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
    rows = combat.rooms_due(database, now_ms)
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
    return combat.remove_corpses(database, scene_class, scene_instance, now_ms)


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
    rows = combat.restore_spawns(database, scene_class, scene_instance, now_ms)
    return {actor: SharedSpawn(hp, generation, None, max_hp) for actor, hp, generation, max_hp in rows}

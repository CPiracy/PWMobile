"""Authored combat targets, skill effects and legacy loot pools."""

from typing import Annotated

from pydantic import Field

from pwm.config.base import Model
from pwm.config.profile_fields import Balance, Count, Distance, Id, IdKey, ItemAmount, NullMarker


class Attack(Model):
    """Basic attack for a character profession."""

    skill_id: Id
    min_level: Id
    profession: Count
    damage: Id
    cooldown_ms: Id
    radius: Distance
    followup_skill_ids: list[Id] | None = None


class Effect(Model):
    """Skill effect before or after a practice upgrade."""

    damage: Id
    cooldown_ms: Id
    radius: Distance
    area_radius: int | float | None = None
    hits: Id | None = None
    mana_cost: Count | None = None
    cooldown_id: Id | None = None
    cooldown_by_id: bool | None = None
    cast_ms: Id | None = None


class Upgrade(Model):
    """Practice debit and skill effect for the higher rank."""

    silver_cost: Id
    effect: Effect
    spirit_cost: Count | None = None
    rank_two_skill_id: Id | None = None
    requires_learning: bool | None = None


class SkillBar(Model):
    """Known abilities and permitted slot changes for one profession."""

    profession: Count
    known_skills: list[Id]
    editable_slots: list[Count]
    default_slots: dict[IdKey, Id] | None = None
    unlock_mission: Id | NullMarker | None = None
    attack_skills: dict[IdKey, Effect] | None = None
    practice_upgrades: dict[IdKey, Upgrade] | None = None
    allow_slot_moves: bool | None = None
    allow_quick_config: bool | None = None
    reset_item_id: Id | None = None


class PoolEntry(ItemAmount):
    """One weighted item stack."""

    weight: Id
    first_roll_only: bool | None = None


class Pool(Model):
    """Authored reusable drop pool before any world loot is resolved."""

    entries: list[PoolEntry]
    no_drop_weight: Count | None = None
    rolls: Id | None = None
    count_weights: Annotated[list[Count], Field(min_length=4, max_length=4)] | None = None


class CounterBuff(Model):
    """Timed status applied by a practice counterattack."""

    id: Id
    duration_ms: Id


class PowerCombo(Model):
    """Extra damage and mana spent by a personal challenge finisher."""

    damage_bonus: Id
    mana_cost: Id


class Target(Model):
    """NPC combat state, prerequisites and optional drop source."""

    scene_class: Id
    server_id: Id
    hp: Id
    experience: Balance | None = None
    experience_levels: Annotated[list[Id], Field(min_length=2, max_length=2)] | None = None
    requires_mission: Id | NullMarker | None = None
    requires_defeated: list[Id] | None = None
    practice_counter_damage: Count | None = None
    practice_counter_buff: CounterBuff | None = None
    shared_respawn_ms: Id | None = None
    shared_corpse_ms: Id | None = None
    shared_respawn_ids: Annotated[list[Id], Field(min_length=2, max_length=2)] | None = None
    victory_drop: ItemAmount | None = None
    victory_drop_pool: Pool | None = None
    victory_drop_pool_id: Id | None = None
    min_solo_drop_level: Id | None = None
    power_combo: PowerCombo | None = None


class Combat(Model):
    """Combat rules for one or more professions and scene actors."""

    attacks: Annotated[list[Attack], Field(min_length=1)]
    targets: Annotated[list[Target], Field(min_length=1)]
    skill_bar: list[SkillBar] | None = None
    victory_drop_pools: dict[IdKey, Pool] | None = None

"""Timed survival and defence rules for role-bound mission copies."""

from dataclasses import dataclass
from math import ceil, floor
from typing import Annotated, Literal

from pydantic import Field, model_validator

from pwm.config.base import Model
from pwm.config.profile_fields import Id
from pwm.db import combat, missions
from pwm.db import roles as role_store
from pwm.db.errors import IntegrityError


@dataclass(frozen=True)
class Pulse:
    """Authoritative health and outcome after processing complete intervals."""

    index: int
    role_hp: int
    ward_hp: int
    outcome: Literal["won", "lost"] | None = None


class Encounter(Model):
    """Apply configured attack pulses until the required room objective is resolved."""

    goal: Literal["hold", "eliminate", "bout"]
    seconds: Annotated[int, Field(ge=1, le=3600)]
    pulse_seconds: Id
    damage: Id
    protected_actor: Id | None = None
    protected_hp: Id | None = None
    auto_report: bool = False
    opponent_name: Annotated[str, Field(min_length=1, max_length=32)] | None = None
    opponent_profession: Id | None = None

    @model_validator(mode="after")
    def aligned_pressure(self):
        """Require complete ward settings and a whole number of attack intervals."""
        if self.seconds % self.pulse_seconds:
            raise ValueError("Timed encounters require complete attack intervals")
        if (self.protected_actor is None) != (self.protected_hp is None) or (
            self.goal == "eliminate" and self.protected_actor is None
        ):
            raise ValueError("A protected actor requires both its identity and initial health")
        if self.goal == "bout":
            if self.protected_actor is not None or not self.opponent_name or self.opponent_profession is None:
                raise ValueError("A bout requires a named opponent rather than a ward")
        elif self.opponent_name is not None or self.opponent_profession is not None:
            raise ValueError("An opponent identity is only valid for a bout")
        return self

    def advance(self, deadline, now, previous_index, role_hp, ward_hp, enemy_hp, *, pending=False):
        """Process elapsed intervals with the enemies alive before this event.

        Args:
            deadline: Active attempt's saved clock boundary in seconds.
            now: Verified clock for the active attempt.
            previous_index: Last applied attack interval.
            role_hp: Persisted health of the present character.
            ward_hp: Current ward health or zero if the role is the target.
            enemy_hp: Confirmed health of enemies eligible for pressure.
            pending: Later opponents still required for elimination.

        Returns:
            Updated attack interval, both health values and terminal outcome.
        """
        elapsed = min(now, deadline) - (deadline - self.seconds)
        index = max(previous_index, floor(elapsed / self.pulse_seconds))
        attackers = sum(hp > 0 for hp in enemy_hp)
        damage = attackers * (index - previous_index) * self.damage
        if self.protected_actor is None:
            role_hp = max(0, role_hp - damage)
        else:
            ward_hp = max(0, ward_hp - damage)
        outcome = None
        if not role_hp or self.protected_actor is not None and not ward_hp:
            outcome = "lost"
        elif self.goal in ("eliminate", "bout") and not attackers and not pending:
            outcome = "won"
        elif now >= deadline:
            outcome = "won" if self.goal == "hold" else "lost"
        return Pulse(index, role_hp, ward_hp, outcome)


@dataclass
class ActiveTrial:
    """Track one acknowledged attempt and its next due pulse on a connection."""

    mission_id: int
    deadline: int
    next_pulse: int


@dataclass(frozen=True)
class InterruptedTrial:
    """Return a role that disconnected from a continuous encounter."""

    quest_id: int
    role: dict


@dataclass(frozen=True)
class TrialUpdate:
    """Result of a committed pulse, including any reward and scene return."""

    pulse: Pulse
    role: dict
    role_changed: bool
    ward_changed: bool
    completed: bool
    payout: tuple | None = None
    return_to: int | None = None


def start(game, account_id, role_id, scene, now):
    """Start a new continuous attempt only in the player's actual accepted room."""
    candidates = game.mission_trials.get(scene.class_id, ())
    if not candidates:
        return None
    with game.world.transaction(write=True) as database:
        role = role_store.owned_role(database, account_id, role_id)
        if (
            not role
            or not role["hp"]
            or (role["scene_class"], role["scene_instance"]) != (scene.class_id, scene.instance)
        ):
            return None
        stages = missions.access_stages(database, role_id, candidates)
        active = [key for key, stage in stages.items() if stage == missions.ACCEPTED]
        if len(active) != 1:
            return None
        mission_id = active[0]
        quest = game.missions[mission_id]
        if not quest.prerequisite_met(database, role_id) or not quest.copy_scene.admits(database, role):
            return None
        rule = quest.copy_scene.encounter
        if missions.copy_deadline(database, role_id, mission_id) is not None:
            missions.reset_attempt(database, role_id, mission_id)
            returned = game.save_copy_position(
                database,
                account_id,
                role,
                game.scenes[quest.copy_source_scene_class],
                position=quest.copy_scene.return_position,
            )
            return InterruptedTrial(mission_id, returned)
        combat.reset_private_targets(database, role_id, scene)
        beginning = ceil(now)
        deadline = missions.start_attempt(database, role_id, mission_id, beginning + rule.seconds)
    return ActiveTrial(mission_id, deadline, beginning + rule.pulse_seconds)


def attack_open(database, role_id, encounter, quest, now):
    """Protect the outcome at the exact clock boundary of a periodic attack."""
    deadline = missions.copy_deadline(database, role_id, quest.mission_id)
    pulse = missions.current_copy_event(database, role_id, quest.mission_id)
    if deadline is None or pulse is None or now >= deadline:
        return False
    due = (now - (deadline - encounter.seconds)) // encounter.pulse_seconds
    return pulse >= due


def advance(game, account_id, role_id, scene, trial, now):
    """Apply damage and any completion, payment or return in one transaction."""
    quest = game.missions[trial.mission_id]
    copy, mission_id = quest.copy_scene, quest.mission_id
    rule = copy.encounter
    with game.world.transaction(write=True) as database:
        role = role_store.owned_role(database, account_id, role_id)
        previous = missions.current_copy_event(database, role_id, mission_id)
        if (
            not role
            or (role["scene_class"], role["scene_instance"]) != (scene.class_id, scene.instance)
            or previous is None
            or missions.copy_deadline(database, role_id, mission_id) != trial.deadline
        ):
            return None
        health = game.target_health(database, role_id, scene)
        ward_hp = health.get(rule.protected_actor, rule.protected_hp or 0)
        active_hp = []
        pending = False
        engaged = False
        for actor in copy.defeat_targets:
            target = game.combat_targets[(scene.class_id, actor)]
            if target.available(health):
                hp = health.get(actor, target.hp)
                active_hp.append(hp)
                engaged |= hp < target.hp
            else:
                pending = True
        pulse = rule.advance(trial.deadline, now, previous, role["hp"], ward_hp, active_hp, pending=pending)
        if pulse.index != previous:
            missions.save_event(database, role_id, mission_id, pulse.index)
        role_changed, ward_changed = pulse.role_hp != role["hp"], pulse.ward_hp != ward_hp
        if role_changed:
            role_store.save_stats(database, role_id, hp=pulse.role_hp, mp=role["mp"])
            role = dict(role, hp=pulse.role_hp)
        if ward_changed:
            ward = game.mission_ward_actors[(scene.class_id, rule.protected_actor)][1]
            combat.save_private_impacts(database, role_id, scene, [(ward, pulse.ward_hp)])
        payout, return_to = None, None
        completed = pulse.outcome == "won" or (pulse.outcome == "lost" and rule.goal == "bout" and engaged)
        if completed:
            if not quest.advance(database, role_id, missions.ACCEPTED, missions.COMPLETED):
                raise IntegrityError("Could not complete the encounter")
            if rule.auto_report:
                payout = game.change_mission(account_id, role_id, quest, commit=True, database=database)
                if payout is None:
                    raise IntegrityError("Could not settle the automatic encounter report")
                role = payout[0]
        elif pulse.outcome == "lost":
            missions.reset_attempt(database, role_id, mission_id)
        follow_up = payout[3] if payout else None
        if pulse.outcome and not (follow_up and follow_up.mission_id in game.mission_trials[scene.class_id]):
            return_to = quest.copy_source_scene_class
            role = game.save_copy_position(
                database, account_id, role, game.scenes[return_to], position=copy.return_position
            )
        return TrialUpdate(pulse, role, role_changed, ward_changed, completed, payout, return_to)

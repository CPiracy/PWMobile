"""Persist combat impacts, attack timers and character skills."""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, delete, func, insert, literal, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.errors import IntegrityError
from pwm.db.query import add_column, change_one, create_table, execute, execute_many, run_ddl, table_columns, upsert
from pwm.db.roles import Role


class SharedSpawn(Base):
    """One row per stable actor identity, reused across generations."""

    __tablename__ = "global_shared_combat_spawns"
    __table_args__ = (CheckConstraint("typeof(generation) = 'integer'").ddl_if(dialect="sqlite"),)

    scene_class: Mapped[int] = mapped_column(primary_key=True)
    scene_instance: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(primary_key=True)
    hp: Mapped[int] = mapped_column(CheckConstraint("hp BETWEEN 0 AND max_hp"))
    max_hp: Mapped[int] = mapped_column(CheckConstraint("max_hp BETWEEN 1 AND 2147483647"))
    generation: Mapped[int] = mapped_column(CheckConstraint("generation > 0"))
    respawn_at_ms: Mapped[int | None] = mapped_column(CheckConstraint("(hp = 0) = (respawn_at_ms IS NOT NULL)"))
    corpse_until_ms: Mapped[int | None]


SHARED_SPAWN_SCHEMA = create_table(SharedSpawn)


def initialize_shared_spawns(database):
    """Keep pending respawns in old worlds without adding a corpse duration."""
    run_ddl(database, SHARED_SPAWN_SCHEMA)
    if "corpse_until_ms" not in table_columns(database, SharedSpawn.__tablename__):
        add_column(database, SharedSpawn.corpse_until_ms)


def room_spawns(database, scene_class, scene_instance):
    """Read every active and pending actor in the given instance."""
    actor = SharedSpawn
    rows = select(actor.actor_id, actor.hp, actor.generation, actor.respawn_at_ms, actor.max_hp, actor.corpse_until_ms)
    return execute(database, rows.where(actor.scene_class == scene_class, actor.scene_instance == scene_instance))


def current_spawn(database, key):
    """Get health and generation for one hit within the current transaction."""
    scene, instance, actor_id = key
    actor = SharedSpawn
    row = select(actor.hp, actor.generation, actor.max_hp).where(
        actor.scene_class == scene, actor.scene_instance == instance, actor.actor_id == actor_id
    )
    return execute(database, row).fetchone()


def save_impact(database, key, hp, max_hp, generation, respawn_at_ms, corpse_until_ms):
    """Save only health and deadlines on subsequent hits."""
    scene, instance, actor_id = key
    changes = dict(hp=hp, respawn_at_ms=respawn_at_ms, corpse_until_ms=corpse_until_ms)
    row = upsert(database, SharedSpawn).values(
        scene_class=scene, scene_instance=instance, actor_id=actor_id, max_hp=max_hp, generation=generation, **changes
    )
    statement = row.on_conflict_do_update(index_elements=["scene_class", "scene_instance", "actor_id"], set_=changes)
    change_one(database, statement, "Could not save the shared spawn impact")


def rooms_due(database, now_ms):
    """List rooms with a pending transition in stable room order."""
    actor = SharedSpawn
    rooms = (
        select(actor.scene_class, actor.scene_instance)
        .distinct()
        .where(or_(actor.corpse_until_ms <= now_ms, actor.respawn_at_ms <= now_ms))
    )
    return execute(database, rooms.order_by(actor.scene_class, actor.scene_instance))


def remove_corpses(database, scene_class, scene_instance, now_ms):
    """Clear only elapsed corpse timers in the requested room."""
    actor = SharedSpawn
    statement = (
        update(actor.__table__)
        .where(
            actor.scene_class == scene_class, actor.scene_instance == scene_instance, actor.corpse_until_ms <= now_ms
        )
        .values(corpse_until_ms=None)
    )
    return execute(database, statement).rowcount


def restore_spawns(database, scene_class, scene_instance, now_ms):
    """Recover every actor that is due, or abort if a write was skipped."""
    actor = SharedSpawn
    due = (actor.scene_class == scene_class, actor.scene_instance == scene_instance, actor.respawn_at_ms <= now_ms)
    count = execute(database, select(func.count()).select_from(actor).where(*due)).fetchone()[0]
    if not count:
        return []
    statement = (
        update(actor.__table__)
        .where(*due)
        .values(hp=actor.max_hp, generation=actor.generation + 1, respawn_at_ms=None, corpse_until_ms=None)
        .returning(actor.actor_id, actor.hp, actor.generation, actor.max_hp)
    )
    rows = execute(database, statement).fetchall()
    if len(rows) != count:
        raise IntegrityError("Could not restore all due shared spawns in the room")
    return rows


class PrivateTarget(Base):
    """Remaining health of a private scene actor for a role."""

    __tablename__ = "global_combat_targets"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    scene_class: Mapped[int] = mapped_column(primary_key=True)
    scene_instance: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int] = mapped_column(primary_key=True)
    hp: Mapped[int] = mapped_column(CheckConstraint("hp BETWEEN 0 AND 2147483647"))


class Cooldown(Base):
    """Legacy deadline shared by all of one role's attacks."""

    __tablename__ = "global_combat_cooldowns"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    ready_at: Mapped[int]


class GroupCooldown(Base):
    """Deadline shared by attacks assigned to the same group."""

    __tablename__ = "global_combat_group_cooldowns"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    cooldown_id: Mapped[int] = mapped_column(CheckConstraint("cooldown_id BETWEEN 1 AND 2147483647"), primary_key=True)
    ready_at: Mapped[int]


class SkillSlot(Base):
    """One skill at one editable position in the role's skill bar."""

    __tablename__ = "global_skill_bar"
    __table_args__ = (UniqueConstraint("character_id", "skill_id"),)

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    slot: Mapped[int] = mapped_column(CheckConstraint("slot BETWEEN 1 AND 13"), primary_key=True)
    skill_id: Mapped[int] = mapped_column(CheckConstraint("skill_id BETWEEN 1 AND 2147483647"))


class SkillRank(Base):
    """Second rank purchased by a character."""

    __tablename__ = "global_practice_skill_ranks"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    skill_id: Mapped[int] = mapped_column(CheckConstraint("skill_id BETWEEN 1 AND 2147483647"), primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank = 2"))


class TrainedClassSkill(Base):
    """Persist the class rank separately from opt-in practice alterations."""

    __tablename__ = "global_trained_class_skills"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    class_id: Mapped[int] = mapped_column(CheckConstraint("class_id BETWEEN 1 AND 2147483647"), primary_key=True)
    rank: Mapped[int] = mapped_column(CheckConstraint("rank BETWEEN 1 AND 99"))


class LearnedSkill(Base):
    """First rank retained after a reset."""

    __tablename__ = "global_practice_skill_learns"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    skill_id: Mapped[int] = mapped_column(CheckConstraint("skill_id BETWEEN 1 AND 2147483647"), primary_key=True)


COMBAT_TARGET_SCHEMA = create_table(PrivateTarget)
COMBAT_COOLDOWN_SCHEMA = create_table(Cooldown)
GROUPED_COMBAT_COOLDOWN_SCHEMA = create_table(GroupCooldown)
SKILL_BAR_SCHEMA = create_table(SkillSlot)
PRACTICE_SKILL_RANK_SCHEMA = create_table(SkillRank)
PRACTICE_SKILL_LEARN_SCHEMA = create_table(LearnedSkill)


def trained_class_skills(database, role_id):
    """Read durable class ranks owned by a character."""
    return dict(
        execute(
            database,
            select(TrainedClassSkill.class_id, TrainedClassSkill.rank).where(TrainedClassSkill.character_id == role_id),
        ).all()
    )


def train_class_skill(database, role_id, class_id, rank):
    """Record an earned rank in the caller's currency transaction."""
    row = upsert(database, TrainedClassSkill.__table__).values(character_id=role_id, class_id=class_id, rank=rank)
    change_one(
        database,
        row.on_conflict_do_update(
            index_elements=[TrainedClassSkill.character_id, TrainedClassSkill.class_id],
            set_={"rank": rank},
            where=TrainedClassSkill.rank < rank,
        ),
        "Could not save an increased class rank",
    )


def learned_skills(database, role_id):
    """Read the skill IDs that survive rank resets."""
    return {
        skill
        for (skill,) in execute(database, select(LearnedSkill.skill_id).where(LearnedSkill.character_id == role_id))
    }


def skill_ranks(database, role_id):
    """Return all purchased ranks for a role."""
    return execute(database, select(SkillRank.skill_id, SkillRank.rank).where(SkillRank.character_id == role_id))


def save_practice_skill_learn(database, role_id, skill_id):
    """Save a required first-rank row in the training transaction."""
    row = insert(LearnedSkill.__table__).values(character_id=role_id, skill_id=skill_id)
    change_one(database, row, "Could not save practice skill first rank")


def save_practice_skill_rank(database, role_id, skill_id):
    """Save a required second-rank row in the training transaction."""
    row = insert(SkillRank.__table__).values(character_id=role_id, skill_id=skill_id, rank=2)
    change_one(database, row, "Could not save practice skill rank")


def reset_skill_ranks(database, role_id, upgraded):
    """Remove only validated ranks, rejecting any incomplete deletion."""
    removal = delete(SkillRank.__table__).where(SkillRank.character_id == role_id, SkillRank.skill_id.in_(upgraded))
    if execute(database, removal).rowcount != len(upgraded):
        raise IntegrityError("Could not reset the validated practice skill ranks")


def skill_slots(database, role_id):
    """Return skill overrides in slot order."""
    return execute(
        database,
        select(SkillSlot.slot, SkillSlot.skill_id).where(SkillSlot.character_id == role_id).order_by(SkillSlot.slot),
    )


def reset_bar(database, role_id):
    """Remove all custom assignments for one role."""
    execute(database, delete(SkillSlot.__table__).where(SkillSlot.character_id == role_id))


def assign_skill(database, role_id, slot, skill_id):
    """Move a skill and clear its previous slot in the caller's transaction."""
    removal = delete(SkillSlot.__table__).where(
        SkillSlot.character_id == role_id, or_(SkillSlot.slot == slot, SkillSlot.skill_id == skill_id)
    )
    execute(database, removal)
    row = insert(SkillSlot.__table__).values(character_id=role_id, slot=slot, skill_id=skill_id)
    change_one(database, row, "Could not save the skill bar assignment")


def load_target_health(database, role_id, scene, *, persistent_ids=()):
    """Read private health, including personal open targets shared across public lines.

    Args:
        database: Transaction containing the character's damage records.
        role_id: Owner of the personal target state.
        scene: Current scene and instance.
        persistent_ids: Open targets whose saved health follows this role across lines.

    Returns:
        Remaining health by actor ID.
    """
    actor = PrivateTarget
    scoped = select(actor.server_id, actor.hp).where(actor.character_id == role_id, actor.scene_class == scene.class_id)
    rows = scoped.where(actor.scene_instance == scene.instance)
    if not persistent_ids:
        return dict(execute(database, rows).fetchall())
    regular = rows.where(actor.server_id.not_in(persistent_ids))
    persistent = scoped.where(actor.scene_instance == 0, actor.server_id.in_(persistent_ids))
    return dict(execute(database, regular.union_all(persistent)).fetchall())


def reset_personal_targets(database, role_id, scene_class, actor_ids, *, instance=0):
    """Reset one newly accepted quest's prior private target health.

    Args:
        database: Write transaction accepting the quest.
        role_id: Character starting the objective.
        scene_class: Scene containing the objective.
        actor_ids: Private actor IDs of this specific quest.
        instance: Role-owned copy instance, or zero for personal open targets.

    Raises:
        IntegrityError: A prior health record could not be removed.
    """
    actor = PrivateTarget
    selected = (
        actor.character_id == role_id,
        actor.scene_class == scene_class,
        actor.scene_instance == instance,
        actor.server_id.in_(actor_ids),
    )
    execute(database, delete(actor.__table__).where(*selected))
    if execute(database, select(actor.server_id).where(*selected).limit(1)).fetchone() is not None:
        raise IntegrityError("Could not reset the personal objective's targets")


def reset_private_targets(database, role_id, scene):
    """Clear the last attempt's damage in the caller's admission transaction.

    Missing private rows cause the scene to use each target's configured HP.

    Args:
        database: Transaction reserving a new attempt.
        role_id: Character entering the room.
        scene: Destination map and instance.

    Raises:
        IntegrityError: A partial reset left private damage in the room.
    """
    actor = PrivateTarget
    removal = delete(actor.__table__).where(
        actor.character_id == role_id, actor.scene_class == scene.class_id, actor.scene_instance == scene.instance
    )
    execute(database, removal)
    if load_target_health(database, role_id, scene):
        raise IntegrityError("Could not reset all private targets")


def _legacy_deadline(role_id, now):
    """Match a live character-wide cooldown left by an older world.

    Args:
        role_id: ID of the affected character.
        now: Current world time in seconds.

    Returns:
        A selection of the character ID while its cooldown is active.
    """
    return select(Cooldown.character_id).where(Cooldown.character_id == role_id, Cooldown.ready_at > now)


def cooling_down(database, role_id, group, now):
    """Include the legacy global timer when checking an opted-in skill group."""
    query = _legacy_deadline(role_id, now)
    if group is not None:
        query = query.union_all(
            select(GroupCooldown.character_id).where(
                GroupCooldown.character_id == role_id, GroupCooldown.cooldown_id == group, GroupCooldown.ready_at > now
            )
        )
    return execute(database, query.limit(1)).fetchone() is not None


def reserve_cooldown(database, role_id, group, now, ready_at):
    """Reserve a deadline only if the previous timer has expired."""
    if group is None:
        model = Cooldown
        row = upsert(database, model.__table__).values(character_id=role_id, ready_at=ready_at)
    else:
        model = GroupCooldown
        gates = select(literal(role_id), literal(group), literal(ready_at)).where(
            ~_legacy_deadline(role_id, now).exists()
        )
        row = upsert(database, model.__table__).from_select(["character_id", "cooldown_id", "ready_at"], gates)
    statement = row.on_conflict_do_update(
        index_elements=list(model.__table__.primary_key),
        set_={"ready_at": row.excluded.ready_at},
        where=model.ready_at <= now,
    )
    return execute(database, statement).rowcount == 1


def save_private_impacts(database, role_id, scene, private, *, persistent_ids=()):
    """Write consecutive impacts, with open targets independent of the public line.

    Args:
        database: Transaction applying the attack.
        role_id: Owner of the damage records.
        scene: Current scene and instance.
        private: Actor and health pairs for the consecutive impacts.
        persistent_ids: Open targets whose health follows a character across lines.

    Raises:
        IntegrityError: A required health update was skipped.
    """
    actor = PrivateTarget.__table__
    row = upsert(database, actor)
    statement = row.on_conflict_do_update(index_elements=list(actor.primary_key), set_={"hp": row.excluded.hp})
    values = [
        dict(
            character_id=role_id,
            scene_class=scene.class_id,
            scene_instance=0 if npc.server_id in persistent_ids else scene.instance,
            server_id=npc.server_id,
            hp=hp,
        )
        for npc, hp in private
    ]
    if execute_many(database, statement, values) != len(values):
        raise IntegrityError("Could not save all combat impacts")

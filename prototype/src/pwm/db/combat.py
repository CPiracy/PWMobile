"""Store the authoritative life and respawn state of each shared actor."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, func, or_, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute


class SharedSpawn(Base):
    """One row per stable actor identity, reused across generations."""

    __tablename__ = "global_shared_combat_spawns"

    scene_class: Mapped[int] = mapped_column(primary_key=True)
    scene_instance: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(primary_key=True)
    hp: Mapped[int] = mapped_column(CheckConstraint("hp BETWEEN 0 AND max_hp"))
    max_hp: Mapped[int] = mapped_column(CheckConstraint("max_hp BETWEEN 1 AND 2147483647"))
    generation: Mapped[int] = mapped_column(CheckConstraint("typeof(generation) = 'integer' AND generation > 0"))
    respawn_at_ms: Mapped[int | None] = mapped_column(CheckConstraint("(hp = 0) = (respawn_at_ms IS NOT NULL)"))
    corpse_until_ms: Mapped[int | None]


SHARED_SPAWN_SCHEMA = create_table(SharedSpawn)


def initialize_shared_spawns(database):
    """Keep pending respawns in old worlds without adding a corpse duration."""
    database.execute(SHARED_SPAWN_SCHEMA)
    if "corpse_until_ms" not in {
        column[1] for column in database.execute("PRAGMA table_info(global_shared_combat_spawns)")
    }:
        database.execute("ALTER TABLE global_shared_combat_spawns ADD COLUMN corpse_until_ms INTEGER")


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
    row = insert(SharedSpawn).values(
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

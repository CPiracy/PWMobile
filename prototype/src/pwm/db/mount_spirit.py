"""Persist the deployed mount spirit and its quest-bound passive slot."""

from sqlalchemy import ForeignKey, delete, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Deployment(Base):
    """One active spirit per character."""

    __tablename__ = "global_mount_spirit_fight"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    mission_id: Mapped[int]


class Passive(Base):
    """Book skill retained when the spirit leaves combat."""

    __tablename__ = "global_mount_spirit_skills"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)
    skill_id: Mapped[int]


SCHEMA = create_table(Deployment)
SKILL_SCHEMA = create_table(Passive)


def is_deployed(database, role_id, mission_id):
    """Check deployment against the current mission reward."""
    query = select(Deployment.character_id).filter_by(character_id=role_id, mission_id=mission_id)
    return execute(database, query).fetchone() is not None


def deploy(database, role_id, mission_id):
    """Save a newly chosen spirit for this character."""
    row = insert(Deployment).values(character_id=role_id, mission_id=mission_id)
    statement = row.on_conflict_do_update(
        index_elements=[Deployment.character_id], set_={"mission_id": row.excluded.mission_id}
    )
    change_one(database, statement, "Mount Spirit deployment was not saved")


def recall(database, role_id):
    """Clear the current deployment, including a stale choice after a profile change."""
    execute(database, delete(Deployment.__table__).where(Deployment.character_id == role_id))


def passive_skill(database, role_id, mission_id):
    """Read the passive slot for this character and quest reward."""
    query = select(Passive.skill_id).filter_by(character_id=role_id, mission_id=mission_id)
    row = execute(database, query).fetchone()
    return row[0] if row else None


def set_passive(database, role_id, mission_id, old, skill):
    """Insert a first passive or replace only the exact skill paid for."""
    if old is None:
        statement = insert(Passive).values(character_id=role_id, mission_id=mission_id, skill_id=skill)
    else:
        statement = (
            update(Passive.__table__)
            .where(Passive.character_id == role_id, Passive.mission_id == mission_id, Passive.skill_id == old)
            .values(skill_id=skill)
        )
    change_one(database, statement, "Mount Spirit skill was not saved")

"""Persist the selected companion and learned traits for each quest reward."""

from sqlalchemy import ForeignKey, Text, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Selection(Base):
    """Keep the original quest beside the unsigned companion ID."""

    __tablename__ = "global_eidolon_selection"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    guid: Mapped[str] = mapped_column(Text)
    mission_id: Mapped[int]


class Skill(Base):
    """One learned trait per companion, quest and skill."""

    __tablename__ = "global_eidolon_skills"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    guid: Mapped[str] = mapped_column(Text, primary_key=True)
    mission_id: Mapped[int] = mapped_column(primary_key=True)
    skill_id: Mapped[int] = mapped_column(primary_key=True)
    learn_type: Mapped[int]


SCHEMA = create_table(Selection)
SKILL_SCHEMA = create_table(Skill)


def selection(database, role_id):
    """Read the recorded companion choice before checking current quest ownership."""
    query = select(Selection.guid, Selection.mission_id).where(Selection.character_id == role_id)
    return execute(database, query).fetchone()


def choose(database, role_id, guid, mission_id):
    """Replace the selected companion with the newly earned choice."""
    row = insert(Selection).values(character_id=role_id, guid=str(guid), mission_id=mission_id)
    statement = row.on_conflict_do_update(
        index_elements=[Selection.character_id],
        set_={"guid": row.excluded.guid, "mission_id": row.excluded.mission_id},
    )
    change_one(database, statement, "Eidolon selection was not saved")


def skills(database, role_id, guid, mission_id):
    """Read learned traits in stable packet order for the specified companion."""
    query = (
        select(Skill.skill_id)
        .filter_by(character_id=role_id, guid=str(guid), mission_id=mission_id)
        .order_by(Skill.skill_id)
    )
    return [skill for (skill,) in execute(database, query)]


def learn(database, role_id, guid, mission_id, skill, kind):
    """Persist a trait atomically with the book debit."""
    row = insert(Skill).values(
        character_id=role_id, guid=str(guid), mission_id=mission_id, skill_id=skill, learn_type=kind
    )
    change_one(database, row, "Eidolon skill was not saved")

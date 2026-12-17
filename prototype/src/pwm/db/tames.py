"""Map practice pets and the skill books consumed by the tutorial campaign."""

from sqlite3 import IntegrityError

from sqlalchemy import CheckConstraint, ForeignKey, Text, case, exists, func, literal, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.inventory import BagStack
from pwm.db.query import change_one, create_table, execute, named, run_ddl, table_columns, table_exists
from pwm.db.roles import Role, Stats
from pwm.db.transaction import savepoint


class Tame(Base):
    """One owned practice pet per role and pet type."""

    __tablename__ = "global_practice_tames"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    data_id: Mapped[int] = mapped_column(CheckConstraint("data_id BETWEEN 1 AND 2147483647"), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    hunger: Mapped[int] = mapped_column(CheckConstraint("hunger BETWEEN 0 AND 2147483647"), server_default="0")
    battle_selected: Mapped[int] = mapped_column(CheckConstraint("battle_selected IN (0, 1)"), server_default="0")
    skill_id: Mapped[str | None] = mapped_column(Text)
    skill_slot: Mapped[str | None] = mapped_column(Text)
    pet_guid: Mapped[int] = mapped_column(unique=True)


SCHEMA = create_table(Tame)


def initialize(database):
    """Preserve the original role-based identity while upgrading single-companion saves.

    Args:
        database: Current write session or connection holding the startup transaction.
    """
    run_ddl(database, SCHEMA)
    columns = table_columns(database, Tame.__tablename__)
    if "hunger" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_practice_tames ADD COLUMN
            hunger INTEGER NOT NULL DEFAULT 0 CHECK (hunger BETWEEN 0 AND 2147483647)
        """,
        )
    if "battle_selected" not in columns:
        run_ddl(
            database,
            """
            ALTER TABLE global_practice_tames ADD COLUMN
            battle_selected INTEGER NOT NULL DEFAULT 0 CHECK (battle_selected IN (0, 1))
        """,
        )
    if "skill_id" not in columns:
        run_ddl(database, "ALTER TABLE global_practice_tames ADD COLUMN skill_id TEXT")
    if "skill_slot" not in columns:
        run_ddl(database, "ALTER TABLE global_practice_tames ADD COLUMN skill_slot TEXT")
    if "pet_guid" not in columns:
        with savepoint(database):
            run_ddl(database, "ALTER TABLE global_practice_tames RENAME TO single_tames")
            run_ddl(database, SCHEMA)
            run_ddl(
                database,
                """
                INSERT INTO global_practice_tames
                    (character_id, data_id, name, hunger, battle_selected, skill_id, skill_slot, pet_guid)
                SELECT character_id, data_id, name, hunger, battle_selected, skill_id, skill_slot, character_id
                FROM single_tames
            """,
            )
            run_ddl(database, "DROP TABLE single_tames")


def roster(database, account_id, role_id):
    """List only this account's companions in stable GUID order."""
    query = (
        select(Tame.data_id, Tame.name, Tame.hunger, Tame.battle_selected, Tame.pet_guid)
        .join(Character, Character.id == Tame.character_id)
        .where(Character.id == role_id, Character.account_id == account_id)
        .order_by(Tame.pet_guid)
    )
    return named(database, query).fetchall()


def select_pet(database, role_id, guid, expected_count):
    """Change the entire roster together, using zero for recall."""
    statement = update(Tame).where(Tame.character_id == role_id).values(battle_selected=(Tame.pet_guid == guid))
    if execute(database, statement).rowcount != expected_count:
        raise IntegrityError("Incomplete pet selection")


def feed(database, role_id, pet_guid, hunger):
    """Update one owned pet within the transaction that consumes food."""
    statement = update(Tame).where(Tame.character_id == role_id, Tame.pet_guid == pet_guid).values(hunger=hunger)
    change_one(database, statement, "Could not save pet satiety")


def grant(database, account_id, role_id, data_id, name):
    """Give each species once and keep the original first pet's character GUID."""
    has_pet = exists().where(Tame.character_id == Character.id)
    guid = case((has_pet, (role_id << 32) | data_id), else_=Character.id)
    candidate = (
        select(Character.id, literal(data_id), literal(name), guid)
        .join(Role, Role.character_id == Character.id)
        .outerjoin(Stats, Stats.character_id == Character.id)
        .where(
            Character.id == role_id,
            Character.account_id == account_id,
            Role.profession == 1,
            func.coalesce(Stats.hp, 1) > 0,
        )
    )
    statement = (
        insert(Tame)
        .from_select([Tame.character_id, Tame.data_id, Tame.name, Tame.pet_guid], candidate)
        .on_conflict_do_nothing(index_elements=[Tame.character_id, Tame.data_id])
    )
    return execute(database, statement).rowcount == 1


def available(database):
    """Campaign-only profiles need neither native pet nor inventory tables."""
    return table_exists(database, Tame.__tablename__) and table_exists(database, BagStack.__tablename__)


def skill_book(database, role, item):
    """Return the first eligible stack in slot order."""
    query = (
        select(BagStack.slot, BagStack.item_id, BagStack.guid, BagStack.bound, BagStack.quantity)
        .where(BagStack.character_id == role, BagStack.item_id == item)
        .order_by(BagStack.slot)
        .limit(1)
    )
    return execute(database, query).fetchone()


def teach(database, role, pet, skill, slot):
    """Record a skill only if the selected pet has an empty skill slot."""
    statement = (
        update(Tame)
        .where(Tame.character_id == role, Tame.data_id == pet, Tame.skill_id.is_(None), Tame.skill_slot.is_(None))
        .values(skill_id=skill, skill_slot=slot)
    )
    change_one(database, statement, "Could not save the practice pet skill")


def skill_view(database, role, data_id):
    """Allow reading older pets before the GUID and battle selection migration."""
    columns = table_columns(database, Tame.__tablename__)
    if not {"skill_id", "skill_slot"} <= columns:
        return None
    query = select(Tame.data_id, Tame.name, Tame.skill_id, Tame.skill_slot).where(Tame.character_id == role)
    if data_id is not None:
        query = query.where(Tame.data_id == data_id)
    if "pet_guid" in columns:
        query = query.order_by(Tame.battle_selected.desc(), Tame.pet_guid)
    return named(database, query.limit(1)).fetchone()

"""Persist personal homes and their optional unique plot assignments."""

from sqlalchemy import CheckConstraint, ForeignKey, UniqueConstraint, func, literal, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import create_table, execute
from pwm.db.roles import Role


class Home(Base):
    """Stable home identifier allocated once per character."""

    __tablename__ = "global_personal_homes"
    __table_args__ = {"sqlite_autoincrement": True}

    home_guid: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), unique=True)


class Settlement(Base):
    """Placement of a home on the regional map."""

    __tablename__ = "global_home_settlements"
    __table_args__ = (UniqueConstraint("region", "plot"),)

    home_guid: Mapped[int] = mapped_column(ForeignKey(Home.home_guid, ondelete="CASCADE"), primary_key=True)
    region: Mapped[int] = mapped_column(CheckConstraint("region >= 0"))
    plot: Mapped[int] = mapped_column(CheckConstraint("plot >= 0"))


PERSONAL_HOME_SCHEMA = create_table(Home)
HOME_SETTLEMENT_SCHEMA = create_table(Settlement)


def personal_home(database, role_id):
    """Return a character's assigned home identifier, if any."""
    row = execute(database, select(Home.home_guid).filter_by(character_id=role_id)).fetchone()
    return row[0] if row is not None else None


def personal_home_owner(database, home_guid):
    """Look up a home owner within the database's signed identifier range."""
    if home_guid > 2**63 - 1:
        return None
    row = execute(database, select(Home.character_id).filter_by(home_guid=home_guid)).fetchone()
    return row[0] if row is not None else None


def assign(database, role_id):
    """Allocate the home only if a concurrent grant has not already done so."""
    row = insert(Home.__table__).values(character_id=role_id)
    execute(database, row.on_conflict_do_nothing(index_elements=[Home.character_id]))


def free_home_settlement(database, home_guid):
    """Check that the home has no existing plot."""
    query = select(Settlement.home_guid).filter_by(home_guid=home_guid)
    return execute(database, query).fetchone() is None


def settle(database, role_id, region, plot):
    """Claim a free plot for the character's existing home in a single statement."""
    home = select(Home.home_guid, literal(region), literal(plot)).where(Home.character_id == role_id)
    row = insert(Settlement.__table__).from_select(["home_guid", "region", "plot"], home)
    return execute(database, row.on_conflict_do_nothing()).rowcount == 1


def counts(database):
    """Return settlement counts for populated regions."""
    query = select(Settlement.region, func.count()).group_by(Settlement.region)
    return dict(execute(database, query).fetchall())


def occupied(database, region):
    """List plot, home, profession and sex in map order."""
    query = (
        select(Settlement.plot, Settlement.home_guid, Role.profession, Role.sex)
        .select_from(Settlement)
        .join(Home)
        .join(Role)
        .where(Settlement.region == region)
        .order_by(Settlement.plot)
    )
    return execute(database, query)

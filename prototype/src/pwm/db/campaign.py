"""Persist the tutorial campaign, action receipts and shared parcel claims."""

from sqlalchemy import ForeignKey, Text, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import change_one, create_table, execute, named, run_ddl
from pwm.db.schema import migration


class CampaignState(Base):
    """Versioned JSON payload for a single character."""

    __tablename__ = "campaign_state"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    state: Mapped[str] = mapped_column(Text)


class Guide(Base):
    """First encounter recorded by the account schema."""

    __tablename__ = "met_guide"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)


class ParcelClaim(Base):
    """One public parcel per account and one owner per parcel."""

    __tablename__ = "campaign_public_parcel_claims"

    parcel_id: Mapped[str] = mapped_column(Text, primary_key=True)
    account_id: Mapped[str] = mapped_column(Text, unique=True)


class Request(Base):
    """Saved action and response for an idempotent retry."""

    __tablename__ = "campaign_requests"

    character_id: Mapped[int] = mapped_column(ForeignKey(Character.id), primary_key=True)
    request_id: Mapped[str] = mapped_column(Text, primary_key=True)
    command: Mapped[str] = mapped_column(Text)
    response: Mapped[str] = mapped_column(Text)


def initialize(database):
    """Create campaign storage after the game layer validates authored content."""
    with migration(database):
        for model in (CampaignState, ParcelClaim, Request):
            run_ddl(database, create_table(model))


def load(database, role):
    """Read both the state and the guide flag, including characters without saved progress."""
    state = select(CampaignState.state).where(CampaignState.character_id == role).scalar_subquery()
    guided = select(Guide.character_id).where(Guide.character_id == role).exists()
    return execute(database, select(state, guided)).fetchone()


def save(database, role, state, guided):
    """Save the campaign and record a guide encounter on the same connection."""
    statement = insert(CampaignState).values(character_id=role, state=state)
    statement = statement.on_conflict_do_update(
        index_elements=[CampaignState.character_id], set_={"state": statement.excluded.state}
    )
    change_one(database, statement, "Could not save campaign state")
    if guided:
        execute(database, insert(Guide).values(character_id=role).on_conflict_do_nothing())


def party_states(database, roles):
    """Load saved follow selections for the old party roster."""
    query = select(CampaignState.character_id, CampaignState.state).where(CampaignState.character_id.in_(roles))
    return named(database, query).fetchall()


def clear_follow(database, character_id, state):
    """Replace a saved state only if the existing row is still present."""
    statement = update(CampaignState).where(CampaignState.character_id == character_id).values(state=state)
    change_one(database, statement, "Could not clear the removed party member's follow selection")


def receipt(database, role, key):
    """Load the original request and response for one character."""
    query = select(Request.command, Request.response).where(Request.character_id == role, Request.request_id == key)
    return named(database, query).fetchone()


def save_receipt(database, character_id, request_id, command, response):
    """Persist the response together with the effects of the command."""
    statement = insert(Request).values(
        character_id=character_id, request_id=request_id, command=command, response=response
    )
    change_one(database, statement, "Could not save campaign action receipt")


def owns_parcel(database, account_id, parcel_id):
    """Check that the requested parcel belongs to this account."""
    query = select(ParcelClaim.parcel_id).where(
        ParcelClaim.parcel_id == parcel_id, ParcelClaim.account_id == account_id
    )
    return execute(database, query).fetchone() is not None


def claim_parcel(database, account_id, parcel_id):
    """Preserve any previous assignment on either unique key."""
    statement = insert(ParcelClaim).values(parcel_id=parcel_id, account_id=account_id)
    execute(database, statement.on_conflict_do_nothing())

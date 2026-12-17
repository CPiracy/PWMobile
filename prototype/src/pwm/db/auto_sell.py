"""Persist the two ordered auto-sale destinations for each role."""

import json

from sqlalchemy import CheckConstraint, ForeignKey, Text, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import change_one, create_table, execute
from pwm.db.roles import Role


class Preference(Base):
    """Store the enabled switch independently of the ordered selection."""

    __tablename__ = "global_auto_sell"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    shop: Mapped[int] = mapped_column(CheckConstraint("shop IN (0, 1)"), primary_key=True)
    enabled: Mapped[int] = mapped_column(CheckConstraint("enabled IN (0, 1)"), server_default="0")
    item_ids: Mapped[str] = mapped_column(Text, server_default="[]")


SCHEMA = create_table(Preference)


def selections(database, role_id):
    """Load each configured destination with its own switch and ordered item IDs."""
    query = (
        select(Preference.shop, Preference.enabled, Preference.item_ids)
        .where(Preference.character_id == role_id)
        .order_by(Preference.shop)
    )
    return {shop: (enabled, json.loads(ids)) for shop, enabled, ids in execute(database, query)}


def save_switch(database, role_id, shop, enabled):
    """Toggle a destination without dropping the existing selection."""
    row = insert(Preference).values(character_id=role_id, shop=shop, enabled=int(enabled))
    statement = row.on_conflict_do_update(
        index_elements=[Preference.character_id, Preference.shop], set_={"enabled": row.excluded.enabled}
    )
    change_one(database, statement, "Auto-sale settings were not saved")


def remove_moved(database, role_id, shop, remaining):
    """Require the preceding destination to release the transferred items."""
    statement = (
        update(Preference.__table__)
        .where(Preference.character_id == role_id, Preference.shop == shop)
        .values(item_ids=json.dumps(remaining))
    )
    change_one(database, statement, "Previous auto-sale destination was not cleared")


def save_selection(database, role_id, shop, values):
    """Replace a complete ordered selection without changing its switch."""
    row = insert(Preference).values(character_id=role_id, shop=shop, item_ids=json.dumps(values))
    statement = row.on_conflict_do_update(
        index_elements=[Preference.character_id, Preference.shop], set_={"item_ids": row.excluded.item_ids}
    )
    change_one(database, statement, "Auto-sale settings were not saved")

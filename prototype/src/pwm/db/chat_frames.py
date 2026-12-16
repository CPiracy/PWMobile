"""Persist temporary chat frames on the role owner's transaction."""

from sqlalchemy import CheckConstraint, ForeignKey, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.query import create_table, execute
from pwm.db.roles import Role

DEFAULT_STYLE = 1
UNLOCKED_STYLE = 3


class ChatFrame(Base):
    """Current style and its activation deadline for a character."""

    __tablename__ = "global_chat_frames"

    character_id: Mapped[int] = mapped_column(ForeignKey(Role.character_id, ondelete="CASCADE"), primary_key=True)
    expires_at: Mapped[int] = mapped_column(CheckConstraint("expires_at > 0"))
    style: Mapped[int] = mapped_column(CheckConstraint(f"style IN ({DEFAULT_STYLE}, {UNLOCKED_STYLE})"))


CHAT_FRAME_SCHEMA = create_table(ChatFrame)


def entitlement(database, role_id):
    """Read the selected style and deadline together."""
    query = select(ChatFrame.style, ChatFrame.expires_at).where(ChatFrame.character_id == role_id)
    return execute(database, query).fetchone()


def grant(database, role_id, expires, now):
    """Grant only once, even if another transaction extended the frame first."""
    statement = insert(ChatFrame).values(character_id=role_id, expires_at=expires, style=DEFAULT_STYLE)
    statement = statement.on_conflict_do_update(
        index_elements=[ChatFrame.character_id],
        set_={"expires_at": statement.excluded.expires_at, "style": statement.excluded.style},
        where=ChatFrame.expires_at <= now,
    )
    return execute(database, statement).rowcount == 1


def set_style(database, role_id, style):
    """Change the style without extending the deadline."""
    statement = update(ChatFrame).where(ChatFrame.character_id == role_id).values(style=style)
    return execute(database, statement).rowcount == 1

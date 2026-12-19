"""Persist role relationships, private blocks and replayable message receipts."""

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    case,
    delete,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base, Character
from pwm.db.query import (
    add_column,
    create_index,
    create_table,
    execute,
    insert_key,
    named,
    run_ddl,
    table_columns,
)
from pwm.db.roles import Role, Stats
from pwm.db.schema import migration


class Friendship(Base):
    """Single invitation or accepted friendship for a sorted pair of characters."""

    __tablename__ = "local_friendships"
    __table_args__ = (
        CheckConstraint("first_id < second_id"),
        CheckConstraint("sender_id IN (first_id, second_id)"),
        CheckConstraint("accepted IN (0, 1)"),
    )

    first_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    second_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    sender_id: Mapped[int]
    accepted: Mapped[int] = mapped_column(server_default="0")


class ChatBlock(Base):
    """Directed block that hides messages from one sender."""

    __tablename__ = "local_chat_blocks"
    __table_args__ = (CheckConstraint("recipient_id <> sender_id"),)

    recipient_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"), primary_key=True)


class FriendMessage(Base):
    """One message per sender and retry key."""

    __tablename__ = "local_friend_messages"
    __table_args__ = (UniqueConstraint("sender_id", "request_id"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    recipient_id: Mapped[int] = mapped_column(ForeignKey(Character.id, ondelete="CASCADE"))
    request_id: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    audio: Mapped[str | None] = mapped_column(Text)


_SCHEMA = (
    create_table(Friendship),
    create_index(Index("local_friendships_by_second", Friendship.second_id)),
    create_table(ChatBlock),
    create_index(Index("local_chat_blocks_by_sender", ChatBlock.sender_id)),
    create_table(FriendMessage),
    create_index(Index("friend_inbox_by_role", FriendMessage.recipient_id, FriendMessage.id)),
)


def initialize(database):
    """Create the friendship, private chat block, and inbox tables.

    Args:
        database: World session or standalone SQLite connection.
    """
    with migration(database):
        for statement in _SCHEMA:
            run_ddl(database, statement)
        if "audio" not in table_columns(database, FriendMessage.__tablename__):
            add_column(database, FriendMessage.audio)


def _other(character_id):
    """Resolve the opposite side of a friendship in a projection.

    Args:
        character_id: ID of the local character.

    Returns:
        Column expression for the other character ID.
    """
    return case((Friendship.first_id == character_id, Friendship.second_id), else_=Friendship.first_id)


def _links(character_id):
    """Match a friendship from either participant's perspective.

    Args:
        character_id: ID of the local character.

    Returns:
        Predicate for a friendship containing this character.
    """
    return or_(Friendship.first_id == character_id, Friendship.second_id == character_id)


def relationships(database, character_id):
    """Load incoming, outgoing and accepted links with the other character's name."""
    query = (
        select(Character.id, Character.name, Friendship.sender_id, Friendship.accepted)
        .join(Friendship, Character.id == _other(character_id))
        .where(_links(character_id))
        .order_by(Character.id)
    )
    return named(database, query)


def blocked_characters(database, role_id):
    """Find all senders blocked by a character, including those without a native role."""
    query = (
        select(Character.id, Character.name)
        .join(ChatBlock, ChatBlock.sender_id == Character.id)
        .where(ChatBlock.recipient_id == role_id)
        .order_by(Character.id)
    )
    return named(database, query)


_ROLE_DETAILS = (
    select(
        Character.id,
        Character.name,
        Role.sex,
        Role.profession,
        case((Role.character_id.is_not(None), func.coalesce(Stats.level, 1))).label("level"),
    )
    .select_from(Character)
    .outerjoin(Role, Role.character_id == Character.id)
    .outerjoin(Stats, Stats.character_id == Character.id)
    .order_by(Character.id)
)


def confirmed_roles(database, role_id):
    """Include optional Global attributes for confirmed friends."""
    query = _ROLE_DETAILS.join(Friendship, Character.id == _other(role_id)).where(
        _links(role_id), Friendship.accepted == 1
    )
    return named(database, query).fetchall()


def blocked_roles(database, role_id, target_id):
    """Return all blocked roles or one requested entry for a client update."""
    query = _ROLE_DETAILS.join(ChatBlock, ChatBlock.sender_id == Character.id).where(ChatBlock.recipient_id == role_id)
    if target_id is not None:
        query = query.where(Character.id == target_id)
    return named(database, query)


def blocked_chat_sender_ids(database, recipient_id):
    """Return authors hidden by this recipient."""
    query = select(ChatBlock.sender_id).where(ChatBlock.recipient_id == recipient_id)
    return {row[0] for row in execute(database, query)}


def blocked_chat_recipient_ids(database, sender_id):
    """Return recipients who have hidden this sender."""
    query = select(ChatBlock.recipient_id).where(ChatBlock.sender_id == sender_id)
    return {row[0] for row in execute(database, query)}


def _block(recipient, sender):
    """Select the directed chat restriction for an incoming message.

    Args:
        recipient: Character receiving messages.
        sender: Character sending messages.

    Returns:
        Predicate matching the recipient and sender in that order.
    """
    return (ChatBlock.recipient_id == recipient) & (ChatBlock.sender_id == sender)


def blocks_private_chat(database, recipient_id, sender_id):
    """Check the directed block at the time of delivery."""
    query = select(ChatBlock.sender_id).where(_block(recipient_id, sender_id))
    return execute(database, query).fetchone() is not None


def set_block(database, recipient_id, sender_id, blocked):
    """Apply a private block idempotently."""
    if blocked:
        statement = insert(ChatBlock).values(recipient_id=recipient_id, sender_id=sender_id)
        statement = statement.on_conflict_do_nothing(index_elements=[ChatBlock.recipient_id, ChatBlock.sender_id])
    else:
        statement = delete(ChatBlock).where(_block(recipient_id, sender_id))
    execute(database, statement)


def inbox(database, character_id):
    """Read the newest 64 visible messages before restoring chronological order."""
    hidden = select(ChatBlock.sender_id).where(_block(FriendMessage.recipient_id, FriendMessage.sender_id)).exists()
    query = (
        select(FriendMessage.id, FriendMessage.sender_id, Character.name, FriendMessage.text, FriendMessage.audio)
        .join(Character, Character.id == FriendMessage.sender_id)
        .where(FriendMessage.recipient_id == character_id, ~hidden)
        .order_by(FriendMessage.id.desc())
        .limit(64)
    )
    return named(database, query).fetchall()


def receipt(database, sender_id, request_id):
    """Read an existing message even when delivery rules have since changed."""
    query = select(FriendMessage.id, FriendMessage.recipient_id, FriendMessage.text, FriendMessage.audio).where(
        FriendMessage.sender_id == sender_id, FriendMessage.request_id == request_id
    )
    return named(database, query).fetchone()


def save_message(database, sender_id, recipient_id, request_id, text, audio):
    """Store the message and return its generated receipt ID."""
    statement = insert(FriendMessage).values(
        sender_id=sender_id, recipient_id=recipient_id, request_id=request_id, text=text, audio=audio
    )
    return insert_key(database, statement, "Could not save friend message")


def _pair(first, second):
    """Match a canonical friendship key.

    Args:
        first: First character ID in this pair.
        second: Second character ID in this pair.

    Returns:
        Predicate for the two stored IDs.
    """
    return (Friendship.first_id == first) & (Friendship.second_id == second)


def confirmed(database, first, second):
    """Check whether the sorted pair has an accepted friendship."""
    query = select(Friendship.sender_id).where(_pair(first, second), Friendship.accepted == 1)
    return execute(database, query).fetchone() is not None


def invite(database, first, second, sender):
    """Reserve a pair only if neither side already created it."""
    statement = insert(Friendship).values(first_id=first, second_id=second, sender_id=sender)
    statement = statement.on_conflict_do_nothing(index_elements=[Friendship.first_id, Friendship.second_id])
    return execute(database, statement).rowcount == 1


def respond(database, first, second, sender, *, accept):
    """Accept or decline only the pending invitation sent by the other role."""
    statement = update(Friendship).values(accepted=1) if accept else delete(Friendship)
    statement = statement.where(_pair(first, second), Friendship.sender_id == sender, Friendship.accepted == 0)
    return execute(database, statement).rowcount == 1


def remove(database, first, second, *, confirmed_only):
    """Remove an invitation or relationship according to the caller's policy."""
    statement = delete(Friendship).where(_pair(first, second))
    if confirmed_only:
        statement = statement.where(Friendship.accepted == 1)
    return execute(database, statement).rowcount == 1

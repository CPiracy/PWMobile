"""Persist independent sign-ins in the local world's SQLite transaction."""

from typing import NamedTuple

from sqlalchemy import ForeignKey, delete, select
from sqlalchemy.orm import Mapped, mapped_column

from pwm.db.accounts import Base
from pwm.db.schema import ensure_tables


class Device(Base):
    """One sign-in, with only the digests of its current grants on disk."""

    __tablename__ = "client_devices"

    id: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("registered_accounts.id", ondelete="CASCADE"))
    access: Mapped[bytes] = mapped_column(unique=True)
    access_until: Mapped[int]
    refresh: Mapped[bytes | None] = mapped_column(unique=True)
    refresh_until: Mapped[int | None]


class Spent(Base):
    """Recognize reuse until the previous refresh grant's own expiry."""

    __tablename__ = "client_spent_refresh"

    digest: Mapped[bytes] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("client_devices.id", ondelete="CASCADE"))
    expires: Mapped[int]


class Identity(NamedTuple):
    """Account and device authorized by an unexpired access grant."""

    device: str
    account: str
    expires: int


class Rotation(NamedTuple):
    """Sign-in whose current grant was rotated or revoked after reuse."""

    device: str
    account: str
    accepted: bool


def initialize(db):
    """Enable saved sign-ins only in worlds using the dedicated client API.

    Args:
        db: World session inside the startup transaction.
    """
    ensure_tables(db, Device, Spent)


def start(db, account, device, access, access_until, refresh, refresh_until):
    """Persist grants for a new sign-in without changing any other device.

    Args:
        db: Active write transaction.
        account: Authenticated registered account.
        device: Random internal sign-in identifier.
        access: Digest of the access token.
        access_until: Exclusive access expiry in Unix seconds.
        refresh: Digest of the refresh token or None for a transient login.
        refresh_until: Exclusive refresh expiry in Unix seconds or None.
    """
    db.add(
        Device(
            id=device,
            account_id=account,
            access=access,
            access_until=access_until,
            refresh=refresh,
            refresh_until=refresh_until,
        )
    )


def identify(db, access, now):
    """Resolve the current access grant without extending it.

    Args:
        db: Active world transaction.
        access: Digest of the supplied access token.
        now: Current Unix time in seconds.

    Returns:
        The authorized identity and expiry or None.
    """
    row = db.execute(
        select(Device.id, Device.account_id, Device.access_until).where(
            Device.access == access,
            Device.access_until > now,
        )
    ).one_or_none()
    return Identity(*row) if row else None


def revoke(db, access, now):
    """Delete one active sign-in and its refresh history.

    Args:
        db: Active write transaction.
        access: Digest of the supplied access token.
        now: Current Unix time in seconds.

    Returns:
        The sign-in and owner identifiers if authorization succeeded.
    """
    identity = identify(db, access, now)
    if identity is None:
        return None
    db.execute(delete(Device).where(Device.id == identity.device))
    return identity.device, identity.account


def renew(db, previous, access, access_until, refresh, refresh_until, now):
    """Rotate a single remembered login under the world's write lock.

    A recycled digest can only revoke its own sign-in. Its refusal is a
    committed state change, so the caller must not raise inside the transaction.

    Args:
        db: Transaction with the writer reserved before the lookup.
        previous: Digest of the refresh token presented by the client.
        access: Digest of the replacement access token.
        access_until: Exclusive new access expiry in Unix seconds.
        refresh: Digest of the replacement refresh token.
        refresh_until: Exclusive new refresh expiry in Unix seconds.
        now: Current Unix time in seconds.

    Returns:
        The rotation decision or None for an unknown or expired grant.
    """
    device = db.scalar(select(Device).where(Device.refresh == previous, Device.refresh_until > now))
    if device is None:
        reused = db.scalar(select(Device).join(Spent).where(Spent.digest == previous, Spent.expires > now))
        if reused is None:
            return None
        db.delete(reused)
        return Rotation(reused.id, reused.account_id, False)
    db.add(Spent(digest=previous, device_id=device.id, expires=device.refresh_until))
    device.access = access
    device.access_until = access_until
    device.refresh = refresh
    device.refresh_until = refresh_until
    return Rotation(device.id, device.account_id, True)


def prune(db, now):
    """Remove obsolete grants while keeping any sign-in that can still renew.

    Args:
        db: Active write transaction.
        now: Current Unix time in seconds.
    """
    db.execute(delete(Spent).where(Spent.expires <= now))
    db.execute(
        delete(Device).where(Device.access_until <= now, Device.refresh_until.is_(None) | (Device.refresh_until <= now))
    )

"""Exercise legacy mapped column upgrades on both supported SQLite entry points."""

import sqlite3
from contextlib import closing

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pwm.db.auction import initialize_bids
from pwm.db.ground_items import Drop
from pwm.db.market import DealRecord
from pwm.db.query import add_column, execute, run_ddl


@pytest.fixture(params=["offline", "world"])
def database(request):
    """Use a standalone connection or a world session over fresh SQLite storage.

    Args:
        request: Parametrized selection of the SQLite entry point.

    Yields:
        A connection or session with an exclusive in-memory database.
    """
    if request.param == "offline":
        with closing(sqlite3.connect(":memory:")) as connection:
            yield connection
    else:
        engine = create_engine("sqlite://")
        try:
            with Session(engine) as session:
                yield session
        finally:
            engine.dispose()


def test_legacy_auction_terms(database):
    """Retain pending lots and enforce the added limits on future updates."""
    for statement in (
        "CREATE TABLE lab_auction_bid_lots (id INTEGER PRIMARY KEY)",
        "INSERT INTO lab_auction_bid_lots VALUES (1)",
        "CREATE TABLE lab_auction_bid_deliveries (lot_id INTEGER PRIMARY KEY)",
        "INSERT INTO lab_auction_bid_deliveries VALUES (1)",
        "CREATE TABLE lab_auction_event_shares (lot_id INTEGER PRIMARY KEY)",
        "INSERT INTO lab_auction_event_shares VALUES (1)",
    ):
        run_ddl(database, statement)

    initialize_bids(database)
    initialize_bids(database)
    assert tuple(execute(database, text("SELECT guild_id, opens_at FROM lab_auction_bid_lots")).fetchone()) == (
        None,
        0,
    )
    assert tuple(
        execute(database, text("SELECT sack_guid, commission_bps FROM lab_auction_bid_deliveries")).fetchone()
    ) == (
        None,
        1000,
    )
    assert execute(database, text("SELECT payout FROM lab_auction_event_shares")).fetchone()[0] is None
    for statement in (
        "UPDATE lab_auction_bid_lots SET guild_id=0",
        "UPDATE lab_auction_bid_deliveries SET commission_bps=10001",
        "UPDATE lab_auction_event_shares SET payout=-1",
    ):
        with pytest.raises((sqlite3.IntegrityError, IntegrityError)):
            run_ddl(database, statement)


def test_legacy_column_with_relationship_and_default(database):
    """Keep the cascade and legacy-only default when upgrading populated tables."""
    for statement in (
        "PRAGMA foreign_keys=ON",
        "CREATE TABLE parties (id INTEGER PRIMARY KEY)",
        "CREATE TABLE global_ground_drops (obj_id INTEGER PRIMARY KEY)",
        "INSERT INTO global_ground_drops VALUES (1)",
        "CREATE TABLE global_market_deals (id INTEGER PRIMARY KEY)",
        "INSERT INTO global_market_deals VALUES (1)",
    ):
        run_ddl(database, statement)

    add_column(database, Drop.party_id)
    add_column(database, DealRecord.approval_due, legacy_default=text("0"))
    assert execute(database, text("SELECT party_id FROM global_ground_drops")).fetchone()[0] is None
    assert execute(database, text("SELECT approval_due FROM global_market_deals")).fetchone()[0] == 0
    assert DealRecord.__table__.c.approval_due.server_default is None

    with pytest.raises((sqlite3.IntegrityError, IntegrityError)):
        run_ddl(database, "UPDATE global_ground_drops SET party_id=5")
    run_ddl(database, "INSERT INTO parties VALUES (5)")
    run_ddl(database, "UPDATE global_ground_drops SET party_id=5")
    run_ddl(database, "DELETE FROM parties WHERE id=5")
    assert execute(database, text("SELECT obj_id FROM global_ground_drops")).fetchone() is None

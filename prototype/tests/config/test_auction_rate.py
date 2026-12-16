"""Preserve guild auction terms from the first reward through retries."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import test_local_auction_bid as fixture
from sqlalchemy import create_engine
from typer.testing import CliRunner

from pwm import cli
from pwm.config.documents import ConfigFiles
from pwm.db import auction
from pwm.db.transaction import transaction
from pwm.game import local_auction_bid as bids
from pwm.game.global_game import GlobalGameServer


@pytest.fixture
def game():
    """Build the existing synthetic auction database and a configured winner.

    Yields:
        Sample database, game and initial reward arguments.
    """
    harness = fixture.LocalAuctionBidTest()
    harness.setUp()
    try:
        harness.prepare_storage()
        harness.database.execute("ALTER TABLE characters ADD COLUMN name TEXT")
        settings = ConfigFiles.load([]).model
        server = SimpleNamespace(world=SimpleNamespace(settings=settings), bag=harness.bag)
        admission = SimpleNamespace(
            auction_reward={"item_id": 820702, "guild_duration": 110, "exclusive": False, "world_duration": 600},
            guild_ids=(9, 10),
            sides=((1, 2), (3,)),
            battle=SimpleNamespace(armies=(11, 12)),
        )
        yield harness.database, server, (admission, (147, 1, 90), 11, {1, 2, 3}, 90)
    finally:
        harness.doCleanups()


@pytest.mark.parametrize(
    ("rate", "bid", "fee"),
    [(None, 100, 10), (0, 100, 0), (1, 100, 100), (0.125, 100, 13), (0.125, 4, 1), (0.0001, 99, 0)],
)
def test_preserve_first_terms(game, tmp_path, rate, bid, fee):
    """Settle using the original rate even across restart, retry and configuration changes.

    Args:
        game: Active synthetic guild event.
        tmp_path: Isolated TOML directory.
        rate: Initial commission or the historical default.
        bid: Winning bid.
        fee: Expected charge rounded to whole credits.
    """
    db, server, award = game
    path = tmp_path / "market.toml"
    path.write_text("" if rate is None else f"[economy]\nauction_commission={rate}\n")
    server.world.settings = ConfigFiles.load([path]).model
    with db:
        db.execute("BEGIN IMMEDIATE")
        GlobalGameServer.settle_guild_reward(server, db, *award)
    lot = db.execute("SELECT lot_id FROM lab_auction_event_rewards").fetchone()[0]
    server.world.settings.economy.auction_commission = 0.53
    with db:
        db.execute("BEGIN IMMEDIATE")
        GlobalGameServer.settle_guild_reward(server, db, *award)
    bids.place_bid(db, lot, 3, bid, lambda: 14400, initial=0, bag=server.bag)
    with closing(sqlite3.connect(":memory:")) as reopened:
        db.backup(reopened)
        reopened.row_factory = sqlite3.Row
        bids.initialize(reopened)
        kwargs = dict(initial=0, viewer_id=3, bag=server.bag)
        assert bids.close_bid_lot(reopened, lot, lambda: 15000, **kwargs)
        before = tuple(reopened.iterdump())
        assert not bids.close_bid_lot(reopened, lot, lambda: 15001, **kwargs)
        assert before == tuple(reopened.iterdump())
        shares = [bids.sale_history(reopened, role)[0] for role in (1, 2)]
        assert [row["fee"] for row in shares] == [fee, fee]
        assert sum(row["payout"] for row in shares) == bid - fee


def test_old_deliveries_receive_historical_rate():
    """Initialize an older schema twice and preserve its item plus original ten percent."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            "CREATE TABLE lab_auction_bid_deliveries (lot_id INTEGER PRIMARY KEY, item_id INTEGER, recipient_id INTEGER, price INTEGER)"
        )
        db.execute("INSERT INTO lab_auction_bid_deliveries VALUES (7, 42, NULL, NULL)")
        bids.initialize(db)
        bids.initialize(db)
        assert db.execute("SELECT item_id, commission_bps FROM lab_auction_bid_deliveries").fetchall() == [(42, 1000)]


def test_session_and_sqlite_share_the_same_delivery():
    """Read the frozen charge through the ORM and retain the transaction boundary."""
    engine = create_engine("sqlite://")
    try:
        with transaction(engine, write=True) as db:
            auction.initialize_bids(db)
            db.add(auction.BidLot(id=7, owner_id=3, expires_at=200))
            db.flush()
            auction.hold_delivery(db, 7, 42, commission_bps=531)
            assert auction.settlement_lot(db, 7, 100, None) is None
            assert auction.settlement_lot(db, 7, 200, None)[-1] == 531
        with transaction(engine) as db:
            assert db.get(auction.BidDelivery, 7).commission_bps == 531
    finally:
        engine.dispose()


def test_runtime_cli_accepts_commission(tmp_path, monkeypatch):
    """Enable the auction setting in the runtime path.

    Args:
        tmp_path: Temporary startup document.
        monkeypatch: Capture the launch configuration.
    """
    path = tmp_path / "market.toml"
    path.write_text("[economy]\nauction_commission = 0.0001")
    start = Mock()
    monkeypatch.setattr(cli, "start_world", start)
    result = CliRunner().invoke(cli.app, ["--config", str(path), "--database", "lab.db"])
    assert result.exit_code == 0, result.output
    assert start.call_args.kwargs["settings"].economy.auction_basis_points == 1


@pytest.mark.parametrize("rate", ["0.00001", "0.124999", "true", "-0.1", "1.1"])
def test_rate_precision(tmp_path, rate):
    """Reject invalid or unrepresentable fractions before opening the world.

    Args:
        tmp_path: Test directory.
        rate: Invalid TOML literal.
    """
    path = tmp_path / "fee.toml"
    path.write_text(f"[economy]\nauction_commission={rate}\n")
    with pytest.raises(ValueError, match=r"fee.toml.*economy.auction_commission"):
        ConfigFiles.load([path])

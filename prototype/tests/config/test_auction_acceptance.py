"""Report optional auction paths without treating test auctions as mounted features."""

import json

import pytest
from trade_examples import TRADE

from pwm.api.local_world import LocalWorldServer
from pwm.config.acceptance import acceptance_gaps
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.local_auction_bid import MAX_BID_CREDITS

SCENE = Scene(11, (0, 0, 0))
BAG = BagProfile(4, {9: BagItem(99, False)})


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, ("missing", False, 0, "disabled", "disabled", False)),
        ({"auction": TRADE["auction"]}, ("configured", False, 1, "disabled", "disabled", False)),
        (
            {"auction": TRADE["auction"] | {"buyout_starting_balance": 0}},
            ("configured", True, 1, "disabled", "disabled", False),
        ),
        (
            {"test_bid_credits": 0},
            ("missing", False, 0, "test_only", "disabled", False),
        ),
        (
            {"test_bid_credits": 0, "test_guild_auction": True, "test_guild_auction_membership_24h": True},
            ("missing", False, 0, "test_only", "test_only", True),
        ),
    ],
)
def test_optional_auction_reports_distinct_paths(settings, expected, capsys):
    """Distinguish a missing ordinary catalogue, buyout and test-only bidding."""
    gaps = acceptance_gaps(SCENE, {"bag": BAG, **settings})
    assert not any("auction" in gap.lower() or "bid" in gap.lower() for gap in gaps)
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (status,) = [event for event in events if event["event"] == "acceptance_auction"]
    fields = (
        "world_state",
        "world_buyout_enabled",
        "item_count",
        "world_bid_state",
        "guild_state",
        "guild_membership_24h",
    )
    assert tuple(status[field] for field in fields) == expected


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        ({"test_bid_credits": True}, "Invalid starting credits"),
        ({"test_bid_credits": -1}, "Invalid starting credits"),
        ({"test_bid_credits": MAX_BID_CREDITS + 1}, "Invalid starting credits"),
        ({"test_guild_auction": True}, "requires a local bidding profile"),
        ({"test_guild_auction_membership_24h": True}, "requires the test Guild Auction"),
    ],
)
def test_preflight_rejects_the_same_invalid_bid_settings_as_runtime(tmp_path, settings, error):
    """Require the same constraints at validation and listener startup."""
    with pytest.raises(ValueError, match=error):
        acceptance_gaps(SCENE, {"bag": BAG, **settings})
    with LocalWorldServer(tmp_path / "world.sqlite3", port=0, allow_registration=True) as web:
        with pytest.raises(ValueError, match=error):
            GlobalGameServer(web, 0, SCENE, bag=BAG, send_mask=b"synthetic", **settings)

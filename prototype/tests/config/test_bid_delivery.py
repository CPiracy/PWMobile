"""Auction settlement delivers a sold sack once while preserving its original ID."""

from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import load_bag
from pwm.game.global_mail import claim, inbox


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail"])
def test_winning_bid_mail(tmp_path, policy):
    """Retry a failed letter without losing escrow or changing the winning bid."""
    path = tmp_path / "policy.toml"
    path.write_text(f'economy.delivery.auction = "{policy}"')
    settings = ConfigFiles.load([path]).model
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    bag = {
        "slots": 1,
        "container": {"item_id": 36224, "slots": 2, "native_sack_slot": True},
        "items": {"36224": {"max_stack": 1, "bound": False}, "6600": {"max_stack": 10, "bound": True}},
    }
    now = 10000

    def configured(world, *args, **kwargs):
        """Use an authored world clock in both listing and delivery."""
        world.settings = settings
        world.clock = lambda: now
        return GlobalGameServer(world, *args, test_bid_credits=100, **kwargs)

    with harness.serve(bag=bag, game_factory=configured) as (web, game), closing(web.connect()) as db:
        seller, buyer = harness.ticket(web, fixture.TEST_KEY)[0], harness.ticket(web, fixture.OTHER_KEY)[0]
        first = game.create_role("local", "ParcelMaker", {2: 0, 3: 1}, [])["id"]
        second = game.create_role("second", "ParcelCollector", {2: 0, 3: 1}, [])["id"]

        def action(role, name, **fields):
            """Send a single operation through the test bid API."""
            endpoint = f"/characters/{role}/auction/test-bids"
            return fixture.request(
                web.server_port, "POST", endpoint, seller if role == first else buyer, {"action": name, **fields}
            )

        assert game.grant_item("local", first, 36224, 1)
        if policy == "bag_or_mail":
            assert game.grant_item("second", second, 6600, 1)
        sack = load_bag(db, first)[0]
        lot = action(first, "create", expires_at=10050, item_guid=sack.guid)[1]["lot_id"]
        assert action(second, "bid", lot_id=lot, amount=40)[0] == 200
        now = 10050
        db.execute("""CREATE TRIGGER reject_letter BEFORE INSERT ON global_mail BEGIN SELECT RAISE(IGNORE); END""")
        assert action(first, "close", lot_id=lot) == (503, {"error": "storage_unavailable"})
        assert action(first, "balance") == (200, {"available": 100})
        db.execute("DROP TRIGGER reject_letter")
        assert action(second, "read", lot_id=lot)[0] == 200
        assert action(first, "balance") == (200, {"available": 140})
        assert action(second, "balance") == (200, {"available": 60})
        settings.economy.delivery["auction"] = "bag"
        assert not action(first, "close", lot_id=lot)[1]["closed"]
        (letter,) = inbox(db, second, now)
        with db:
            db.execute("DELETE FROM global_bag WHERE character_id=?", (second,))
            assert claim(db, second, letter.guid, now, game.bag, {})
        assert load_bag(db, second)[0] == sack
        assert not load_bag(db, first)

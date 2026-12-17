"""Confirm test checkout bonuses and their delivery share one transaction."""

from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_mail import MAIL_UPDATE
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail"])
def test_weekly_delivery(tmp_path, policy):
    """Retry a rejected week claim and mail the bonus only once."""
    config = tmp_path / "policy.toml"
    config.write_text(f'economy.delivery.reward = "{policy}"')
    settings = ConfigFiles.load([config]).model
    catalog = {
        "products": {"test-pack": 20},
        "weekly_bonus": {"tab_id": 9, "total_charge": 20, "week_charge": 20, "item_id": 101, "quantity": 2},
    }

    def configured(world, *args, **kwargs):
        """Start the local server with the configured reward policy."""
        world.settings = settings
        return GlobalGameServer(world, *args, test_recharges=catalog, **kwargs)

    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    bag = {"slots": 1, "items": {"101": {"max_stack": 5, "bound": True}, "102": {"max_stack": 1, "bound": False}}}
    with harness.serve(game_factory=configured, bag=bag) as (web, game):
        web.clock = lambda: 1_767_571_210
        token, ticket = harness.ticket(web, fixture.TEST_KEY)
        with harness.connect(game, ticket) as client, closing(web.connect()) as db:
            harness.take(client, 10003)
            role = harness.create(client, "WeekDelivery")
            harness.read_scene(client, role, config={587: 0, 1082: 1, 2147: 1})
            client.send(10276, integer(1, 1))
            harness.take(client, 11606)
            if policy == "bag_or_mail":
                assert game.grant_item("local", role, 102, 1)
            for request in [{"action": "start", "product": "test-pack"}, {"action": "confirm"}]:
                status, _ = fixture.request(
                    web.server_port,
                    "POST",
                    f"/characters/{role}/wallet/test-recharges",
                    token,
                    request | {"order_id": "example"},
                )
                assert status == 200
            db.execute("""CREATE TRIGGER skip_weekly_reward BEFORE INSERT ON lab_test_recharge_weekly_claims
                        BEGIN SELECT RAISE(IGNORE); END""")
            client.send(12869, integer(1, 9))
            client.send(1)
            while (packet := client.receive()) != (2, b""):
                assert packet is not None
                assert packet[0] != MAIL_UPDATE
            assert not db.execute("SELECT item_id FROM global_mail").fetchall()
            db.execute("DROP TRIGGER skip_weekly_reward")
            client.send(12869, integer(1, 9))
            harness.take(client, MAIL_UPDATE)
            assert harness.take(client, 11476) == {1: 9, 2: 20}
            client.send(12869, integer(1, 9))
            assert harness.take(client, 11476) == {1: 9, 2: 20}
            rows = db.execute("SELECT role_id,item_id,quantity,bound FROM global_mail")
            assert list(map(tuple, rows)) == [(role, 101, 2, 1)]
            assert db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0] == (policy == "bag_or_mail")

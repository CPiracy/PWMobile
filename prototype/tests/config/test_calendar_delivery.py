"""Keep calendar and welcome gifts independent when the world uses mail."""

from contextlib import closing

import test_global_game as fixture
import test_global_practice as practice

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_mail import MAIL_UPDATE
from pwm.protocol.global_wire import integer


def test_calendar_rewards(tmp_path):
    """Claim each reward twice over TCP and check the two distinct receipt stores."""
    path = tmp_path / "calendar.toml"
    path.write_text('economy.delivery.reward = "mail"')
    settings = ConfigFiles.load([path]).model
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    bag = {"slots": 2, "items": {"807": {"max_stack": 10, "bound": False}}}
    gift = {"rewards": [{"items": [{"item_id": 807, "quantity": 3}]}]}

    def configured(world, *args, **kwargs):
        """Apply the loaded configuration before creating the game listener."""
        world.settings = settings
        return GlobalGameServer(world, *args, daily_sign_in=True, new_server_gift=gift, **kwargs)

    def responses(client):
        """Collect all command IDs before the next heartbeat."""
        return [message for message, _ in practice.GlobalPracticeTest.replies(harness, client)]

    with (
        harness.serve(bag=bag, game_factory=configured, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as db,
    ):
        harness.take(client, 10003)
        harness.create(client, "GiftOwner")
        responses(client)
        client.send(10276, integer(1, 1))
        responses(client)
        for command in (11934, 10031):
            client.send(command, integer(1, 1))
            assert responses(client).count(MAIL_UPDATE) == 1
            client.send(command, integer(1, 1))
            assert MAIL_UPDATE not in responses(client)
        rows = db.execute("SELECT item_id, quantity, bound FROM global_mail ORDER BY quantity")
        assert list(map(tuple, rows)) == [(807, 1, 1), (807, 3, 1)]
        assert not db.execute("SELECT * FROM global_bag").fetchall()

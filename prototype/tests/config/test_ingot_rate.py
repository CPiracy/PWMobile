"""Verify the world-level Gold Ingot rate at the game protocol boundary."""

from functools import partial

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import blob, integer, scalar_fields


@pytest.mark.parametrize(("config", "rate"), [("", 6000), ("silver_per_ingot=4321", 4321)])
def test_shared_ingot_rate(tmp_path, config, rate):
    """Apply one rate to conversion and listing fees over a single game connection.

    Args:
        tmp_path: Isolated world database and TOML folder.
        config: Economy overrides supplied by the world owner.
        rate: Expected silver credited for one Gold Ingot.
    """
    path = tmp_path / "rates.toml"
    path.write_text(f"[economy]\n{config}", encoding="utf-8")
    settings = ConfigFiles.load([path]).model
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"

    def configured_game(world, *args, **kwargs):
        """Apply the loaded configuration before the game reads the world.

        Args:
            world: Local HTTP server.
            *args: Game listener arguments.
            **kwargs: Riverside Market fixture.

        Returns:
            A configured game server.
        """
        world.settings = settings
        return GlobalGameServer(
            world, *args, currency_exchange={"rate": 10, "fee": 0, "allow_gold_ingots": True}, **kwargs
        )

    harness.serve = partial(harness.serve, game_factory=configured_game)
    with (
        harness.market_world() as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        harness.take(client, 10003)
        role = harness.create(client, "SilverOre")
        harness.read_scene(client, role, config={228: 1, 229: 1, 587: 0, 2147: 1})
        client.send(10276, integer(1, 1))
        for code in (10870, 11606, 12432, 12599):
            harness.take(client, code)

        client.send(12878, integer(1, 2) + integer(2, 0) + integer(3, 1) + integer(4, 9))
        assert harness.take(client, 12432) == {1: role, 10: 200000 + rate, 12: 299}
        assert harness.take(client, 11952) == {1: 1, 2: 9}

        assert game.grant_item("local", role, 2301, 2)
        source = dict(scalar_fields(harness.take(client, 10408)[3]))[2]
        client.send(10974, blob(1, b"Copper Shop"))
        harness.take(client, 12599)
        harness.take(client, 10870)
        client.send(10223, integer(1, source) + integer(2, 100) + integer(3, 2))
        harness.take(client, 10408)
        assert harness.take(client, 12432) == {1: role, 10: 200000 + rate - 20 * rate}


@pytest.mark.parametrize("rate,expected", [(0.0, 0), (0.03, 3), (0.29, 29)])
def test_commission_completes_market_profile(tmp_path, rate, expected):
    """Use whole percentage points without truncating binary floats."""
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "market.db"
    path = tmp_path / "tax.toml"
    path.write_text(f"economy.stall_commission={rate}")
    settings = ConfigFiles.load([path]).model

    def factory(world, *args, **kwargs):
        world.settings = settings
        kwargs["market"].pop("deal_tax")
        return GlobalGameServer(world, *args, **kwargs)

    harness.serve = partial(harness.serve, game_factory=factory)
    with harness.market_world() as (_, game):
        assert game.market.catalog.deal_tax == expected

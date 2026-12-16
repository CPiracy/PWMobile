"""Exercise reset policy isolation across live TCP worlds."""

from contextlib import ExitStack
from functools import partial

import pytest
import test_global_game as fixture
from typer.testing import CliRunner

from pwm import cli
from pwm.config.models import Game
from pwm.game import global_world_time as world
from pwm.game import lab_test_recharges
from pwm.game.global_common_limit_shop import monday_utc_start
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_starplate import week_started_at
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize("channel", ["private_energy", "world_energy"])
def test_paid_channel_without_balance(tmp_path, channel):
    """Reject unsupported charges before any database or listener opens.

    Args:
        tmp_path: Temporary settings directory.
        channel: Channel cost to configure.
    """
    path = tmp_path / "chat.toml"
    path.write_text(f"[game]\n{channel}=1")
    result = CliRunner().invoke(cli.app, ["--config", str(path)])
    assert result.exit_code == 2
    assert channel in result.output


def test_per_world_weekdays():
    """Reset quotas on Saturday while preserving date keys and fixed calendars."""
    saturday = 2 * world.DAY_SECONDS
    expected = saturday + 3 * 3600 + 17 * 60
    with world.calendar(Game(day_start="03:17", week_start=6)):
        assert world.next_world_reset(expected - 1) == expected
        assert world.world_day(expected - 1) == 1
        assert world.world_day(expected) == 2
        assert world.world_day(expected - 1, hour_utc=0) == 2
        assert monday_utc_start(expected - 1) == saturday - 7 * world.DAY_SECONDS
        assert monday_utc_start(expected) == saturday
        for reset in (week_started_at, lab_test_recharges.week_start):
            assert reset(expected - 1) == expected - 7 * world.DAY_SECONDS
            assert reset(expected) == expected
    assert world.world_day(expected) == 1


def test_independent_world_clocks(tmp_path):
    """Read two different sign-in days at the same instant over TCP.

    Args:
        tmp_path: Independent world databases.
    """
    start = 20000 * 86400
    now = start + 5 * 3600 + 30 * 60
    factory = partial(
        GlobalGameServer,
        daily_sign_in={
            "starts_at": start,
            "reset_with_world": True,
            "rewards": [{"item_id": 9101, "quantity": 1}, {"item_id": 9102, "quantity": 2}],
        },
    )
    bag = {"slots": 2, "items": {str(item): {"max_stack": 10, "bound": False} for item in (9101, 9102)}}
    harness = fixture.GlobalGameTest()
    with ExitStack() as stack:
        worlds = []
        for minute in [30, 31]:
            harness.database = tmp_path / f"game-{minute}.sqlite3"
            web, game = stack.enter_context(
                harness.serve(bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory)
            )
            web.settings.game.day_start = f"05:{minute}"
            web.clock = lambda: now
            worlds.append((web, game))
        for (web, game), expected_day in zip(worlds, (2, 1), strict=True):
            client = stack.enter_context(harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]))
            harness.take(client, 10003)
            role = harness.create(client, "Calendar")
            harness.read_scene(client, role, config={49: 1, 587: 0})
            client.send(10276, integer(1, 1))
            harness.take(client, 11606)
            assert dict(harness.take(client, 11823, repeated=True))[15] == expected_day

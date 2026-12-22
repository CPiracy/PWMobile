"""Exercise the polling loop while an independent SQLite writer holds a lock."""

import sqlite3
from contextlib import ExitStack, closing
from unittest.mock import Mock

import test_global_game as fixture
from test_local_world import short_pool_timeout

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GlobalGameServer, Scene


def test_busy_result_poll_is_retried(tmp_path):
    """Retry a blocked deadline check on the next poll without closing the listener."""
    path = tmp_path / "arena.db"
    with (
        LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK) as game,
        closing(sqlite3.connect(path, timeout=0)) as writer,
        closing(sqlite3.connect(path, timeout=0)) as reader,
    ):
        player = Mock()
        player.mission_timer_due.return_value = False
        player.story_timeout_due.return_value = False
        player.practice_counter_buff_due.return_value = False
        player.practice_result_due.side_effect = lambda now: reader.execute(
            "SELECT COUNT(*) FROM characters"
        ).fetchone()
        game.next_heartbeat = float("inf")
        game.practice_scoring = {11: object()}
        game.connections.add(player)
        try:
            writer.execute("BEGIN EXCLUSIVE")
            game.service_actions()
            player.periodic_update.assert_not_called()
            writer.rollback()
            game.service_actions()
            player.periodic_update.assert_called_once_with()
        finally:
            game.connections.remove(player)


def test_pool_exhausted_result_poll_is_retried(tmp_path):
    """Keep the game poll alive when a timer cannot obtain a pooled connection."""

    def start_game(world, *, startup_database):
        """Bind the pooled game listener in the integrated startup transaction."""
        return GlobalGameServer(
            world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK, startup_database=startup_database
        )

    with (
        short_pool_timeout(),
        LocalWorldServer(tmp_path / "arena.db", port=0, accounts=fixture.ACCOUNTS, start_game=start_game) as world,
        world.game as game,
    ):
        player = Mock()
        player.mission_timer_due.return_value = False
        player.story_timeout_due.return_value = False
        player.practice_counter_buff_due.return_value = False

        def practice_result_due(now):
            """Read a genuine world snapshot for the pending timer."""
            with world.transaction():
                return True

        player.practice_result_due.side_effect = practice_result_due
        game.next_heartbeat = float("inf")
        game.practice_scoring = {11: object()}
        game.connections.add(player)
        try:
            with ExitStack() as held:
                for _ in range(15):
                    held.enter_context(world.transaction())
                game.service_actions()
                player.periodic_update.assert_not_called()
            game.service_actions()
            player.periodic_update.assert_called_once_with()
        finally:
            game.connections.remove(player)

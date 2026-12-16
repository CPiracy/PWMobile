"""Exercise the polling loop while an independent SQLite writer holds a lock."""

import sqlite3
from contextlib import closing
from unittest.mock import Mock

import test_global_game as fixture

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

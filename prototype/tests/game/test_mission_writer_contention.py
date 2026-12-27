"""Verify the normal rejection response when another SQLite writer holds the world."""

from contextlib import closing
from unittest.mock import patch

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer
from sqlalchemy import event

from pwm.db import missions as mission_store


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("command", [11257, 12895], ids=["accept", "turn_in"])
def test_busy_mission_refuses_once_without_losing_the_session(tmp_path, command, journal):
    """Hold a physical writer during one request and verify a deliberate retry.

    Args:
        tmp_path: Isolated world database directory.
        command: Native acceptance or submission opcode.
        journal: SQLite journal mode for the independent writer.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mission-busy.sqlite3"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    key = 7401
    quest = dict(fixture.LAB_QUEST, mission_id=key, action={"complete_on_accept": True}, experience=3)
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "Report", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client, closing(web.connect()) as writer:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            payload = integer(1, key)
            if command == 12895:
                client.send(11257, payload)
                assert wait_for(client, 10482)[2] == 1
            assert writer.execute(f"PRAGMA journal_mode = {journal}").fetchone()[0] == journal
            event.listen(web.account_store.engine, "checkout", fixture.short_busy_timeout)
            with (
                writer,
                patch.object(game, "change_mission", wraps=game.change_mission) as request,
                patch("pwm.game.global_game.record") as events,
            ):
                writer.execute("BEGIN IMMEDIATE")
                client.send(command, payload)
                if command == 12895:
                    assert wait_for(client, 12550) == {1: key, 2: 0}
                else:
                    assert wait_for(client, 10482) == {2: 0}
                request.assert_called_once()
                events.assert_any_call(
                    "game_mission_storage_busy",
                    role_id=role,
                    mission_id=key,
                    command=command,
                    reason="OperationalError",
                )
            with web.transaction() as database:
                expected = mission_store.COMPLETED if command == 12895 else None
                assert mission_store.mission_stage(database, role, key) == expected
            assert game.role("local", role)["experience"] == 0
            if command == 11257:
                client.send(11257, payload)
                assert wait_for(client, 10482)[2] == 1
            for result in (1, 0):
                client.send(12895, payload)
                assert wait_for(client, 12550) == {1: key, 2: result}
            assert game.role("local", role)["experience"] == 3

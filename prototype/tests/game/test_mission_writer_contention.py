"""Verify the normal rejection response when another SQLite writer holds the world."""

from contextlib import closing
from unittest.mock import patch

import pytest
import test_global_game as fixture
from acceptance_starts import wait_for
from loopback_client import integer
from sqlalchemy import event

from pwm.db import missions as mission_store
from pwm.game.global_world_time import world_day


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


@pytest.mark.parametrize("state", ["absent", "running", "elapsed", "undated"])
def test_scene_ack_uses_a_writer_only_for_pending_mission_changes(tmp_path, capsys, state):
    """Publish stable mission state under a write lock, or leave pending changes for reentry.

    Args:
        tmp_path: Isolated SQLite directory.
        capsys: Captured server diagnostics.
        state: Role's saved countdown or legacy daily payout state.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "ack-timer.sqlite3"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    key = 7401
    action = (
        {"position": list(scene.spawn), "radius": 0.2, "requires_interaction": True}
        if state == "undated"
        else {"countdown_seconds": 5}
    )
    quest = dict(fixture.LAB_QUEST, mission_id=key, action=action, repeat_daily=state == "undated")
    requires_write = state in ("elapsed", "undated")
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        now = 1006 if state == "elapsed" else 1001
        web.clock = lambda: now
        role = game.create_role("local", "TimerEntry", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        initial = None
        if state != "absent":
            initial = (mission_store.TURNED_IN, None) if state == "undated" else (mission_store.ACCEPTED, 1005)
            with web.transaction(write=True) as db:
                assert mission_store.accept(db, role, key, *initial)
        event.listen(web.account_store.engine, "checkout", fixture.short_busy_timeout)

        def select_role(client):
            """Select the saved role and read the map assignment before the ACK."""
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            assert case.take(client, 12354) == {1: 0, 2: role}
            assert case.read_scene(client, role, class_id=scene.class_id) == scene.spawn

        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client, closing(web.connect()) as writer:
            select_role(client)
            writer.execute("BEGIN IMMEDIATE")
            client.send(10276, integer(1, 1))
            if requires_write:
                while (packet := client.receive()) is not None:
                    assert packet[0] != 11306
            else:
                missions = wait_for(client, 11306)
                if state == "running":
                    case.assert_mission_entry(missions[1], key, 1)
                    assert wait_for(client, 11525)[4] == 4
                else:
                    assert 1 not in missions
                client.send(1)
                wait_for(client, 2)
            saved = writer.execute(
                "SELECT stage, timer_deadline FROM global_missions WHERE character_id = ? AND mission_id = ?",
                (role, key),
            ).fetchone()
            assert (tuple(saved) if saved is not None else None) == initial
            writer.rollback()

        if requires_write:
            diagnostics = capsys.readouterr().out
            assert '"phase": "sync_scene_missions"' in diagnostics
            assert '"sqlite_errorname": "SQLITE_BUSY"' in diagnostics
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                select_role(client)
                client.send(10276, integer(1, 1))
                missions = wait_for(client, 11306)
                if state == "elapsed":
                    case.assert_mission_entry(missions[1], key, 2)
                    assert wait_for(client, 11525)[4] == 0
                    assert wait_for(client, 11827)[3] == 2
                else:
                    assert 1 not in missions
                client.send(1)
                wait_for(client, 2)
            with web.transaction() as db:
                if state == "elapsed":
                    assert mission_store.mission_stage(db, role, key) == mission_store.COMPLETED
                    assert mission_store.active_mission_timers(db, role) == []
                else:
                    assert mission_store.current_daily_attempt(db, role, key) == world_day(now)

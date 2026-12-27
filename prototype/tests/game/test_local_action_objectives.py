"""Require a continuous public action and an explicit correct answer from the active character."""

from unittest.mock import Mock, call

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from acceptance_late_progression import Clock
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_scene_events import CONTACT, POINT, SCENE, SOURCE, STATION

from pwm.db import missions
from pwm.events import RequestDiagnostics
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_STATE_REQUEST
from pwm.game.global_shop import SILVER_COIN, wallet_balance

READ, ANSWER = 2490, 2825


@pytest.mark.parametrize("diagnostics", [False, True])
def test_native_timed_action_and_correct_quiz_answer(monkeypatch, diagnostics):
    """Reject shortcuts, short holds, interrupted actions and incorrect selections.

    Args:
        monkeypatch: Capture the diagnostic event stream separately from the game log.
        diagnostics: Enable reporting without changing timing or progress.
    """
    action = {"position": list(STATION), "radius": 0.24, "requires_interaction": True}
    rules = [
        {
            "mission_id": READ,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "action": action | {"interaction_seconds": 2},
            "turn_in_on_interaction": True,
            "auto_accept_next": ANSWER,
            "silver": 11,
        },
        {
            "mission_id": ANSWER,
            "scene_class": SOURCE,
            "npc": None,
            "action": action | {"quiz_answer": 1},
            "turn_in_on_interaction": True,
            "silver": 19,
        },
    ]
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    case.setUp()
    try:
        with case.serve(SCENE, quest=rules, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            web.clock = clock
            role = case.role(game, "TimedAnswer")
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.open(client, role, SOURCE, selecting=True)

                def submit(key, *, target=0, state=missions.COMPLETED):
                    client.send(MISSION_STATE_REQUEST, integer(1, key) + integer(2, target) + integer(3, state))
                    sender.barrier(client)

                client.send(MISSION_ACCEPT, integer(1, READ))
                sender.barrier(client)
                client.send(13032, position(STATION))
                sender.barrier(client)
                events = Mock()
                monkeypatch.setattr("pwm.events.record", events)
                if diagnostics:
                    game.request_diagnostics = RequestDiagnostics()
                submit(READ)
                submit(READ, target=1, state=missions.ACCEPTED)
                submit(READ, state=missions.ACCEPTED)
                clock.value += 1
                submit(READ)
                assert case.stage(game, role, READ) == missions.ACCEPTED
                assert case.stage(game, role, ANSWER) is None
                client.send(13032, position(POINT))
                client.send(13032, position(STATION))
                sender.barrier(client)
                clock.value += 8
                submit(READ)
                assert case.stage(game, role, READ) == missions.ACCEPTED
                submit(READ, state=missions.ACCEPTED)
                clock.value += 2
                submit(READ)
                assert case.stage(game, role, READ) == missions.TURNED_IN
                assert case.stage(game, role, ANSWER) == missions.ACCEPTED

                accepted = {"operation": "mission_interaction", "result": "accepted"}
                rejected = {"operation": "mission_interaction", "result": "rejected"}
                outcomes = [
                    call("game_request_rejected", **rejected, reason="action_not_started"),
                    call("game_request_rejected", **rejected, reason="wrong_target"),
                    call("game_request_accepted", **accepted, transition="action_started"),
                    call("game_request_rejected", **rejected, reason="action_too_early"),
                    call("game_request_accepted", **accepted, transition="action_completed"),
                ]
                assert events.call_args_list == (outcomes if diagnostics else [])

                submit(ANSWER, target=0)
                assert case.stage(game, role, ANSWER) == missions.ACCEPTED
                submit(ANSWER, target=1)
                submit(ANSWER, target=1)
                assert case.stage(game, role, ANSWER) == missions.TURNED_IN
                with game.world.transaction() as connection:
                    assert wallet_balance(connection, role, SILVER_COIN, 0) == 30
    finally:
        case.doCleanups()


def test_world_chat_objective_requires_a_real_accepted_text_message():
    """Reject mission-state shortcuts and count successful World text at the statue."""
    from pwm.game.global_game import SEND_WORLD_CHAT, WORLD_CHAT_CHANNEL
    from pwm.protocol.catalog import command_type

    key = 2958
    rule = {
        "mission_id": key,
        "scene_class": SOURCE,
        "npc": CONTACT,
        "action": {"position": list(STATION), "radius": 0.24, "requires_interaction": True, "world_chat": True},
        "turn_in_on_interaction": True,
    }
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    case.setUp()
    try:
        with case.serve(SCENE, quest=rule, starting_stats=fixture.LAB_STARTING_STATS, world_chat_cooldown=1) as (
            web,
            game,
        ):
            role = case.role(game, "Rally")
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                sender.reply(client, 12354)
                sender.assignment(client, role, SOURCE)
                client.send(MISSION_ACCEPT, integer(1, key))
                client.send(13032, position(STATION))
                client.send(MISSION_STATE_REQUEST, integer(1, key) + integer(2, 0) + integer(3, 2))
                sender.barrier(client)
                assert case.stage(game, role, key) == missions.ACCEPTED
                cmd = command_type(SEND_WORLD_CHAT)
                client.send(SEND_WORLD_CHAT, cmd(f1="", f2=WORLD_CHAT_CHANNEL).SerializeToString())
                sender.barrier(client)
                assert case.stage(game, role, key) == missions.ACCEPTED
                client.send(SEND_WORLD_CHAT, cmd(f1="Help at the statue", f2=WORLD_CHAT_CHANNEL).SerializeToString())
                sender.barrier(client)
                assert case.stage(game, role, key) == missions.TURNED_IN
    finally:
        case.doCleanups()

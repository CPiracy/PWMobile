"""Verify daily attempts for native interactions and both kinds of battle."""

from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from unittest.mock import Mock, patch

import pytest
import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer
from test_mission_choice_objectives import move_client
from test_mission_choice_objectives import send as request_packets
from test_personal_copy_trials import CONTACT, COPY, ENTER_SCENE, PUBLIC, SKILL, START, TARGETS, fields, trial_profiles

from pwm.db import missions
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_LIST,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE,
    MissionSyncList,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.game.global_world_time import DAY_SECONDS

INSPECT = 12040
FIELD_ACTORS = (7501, 7502)
DAY = 200000
REWARD = 17


def lesson_profiles(action):
    """Build the same daily reward and contact around different native objectives.

    Args:
        action: Name of the selected native activity.

    Returns:
        Public terrain, optional copy, quest definition and combat profiles.
    """
    source, arena, quests, combat = trial_profiles()
    quest = quests[0] | {"repeat_daily": True}
    if action == "copy":
        combat["targets"] = [row for row in combat["targets"] if row["requires_mission"] == quest["mission_id"]]
        return source, (arena,), quest, combat
    if action == "field":
        targets = tuple(SceneNpc(actor, CONTACT + 1, START, 1, 2) for actor in FIELD_ACTORS)
        source = replace(source, npcs=(*source.npcs, *targets))
        quest["action"] = {"loot": {"npc_data_id": CONTACT + 1, "count": 1, "per_defeat": 1}}
        combat["targets"] = [
            {"scene_class": PUBLIC, "server_id": actor, "hp": 5, "shared_respawn_ms": DAY_SECONDS * 1000}
            for actor in FIELD_ACTORS
        ]
        return source, (), quest, combat
    quest["action"] = {"position": list(START), "radius": 0.2, "requires_interaction": True}
    return source, (), quest, None


@contextmanager
def select(case, web, game, role):
    """Select the stored role and acknowledge the public scene.

    Args:
        case: Loopback protocol fixture.
        web: Test login server.
        game: Active TCP game listener.
        role: Character selecting the test scene.

    Yields:
        An acknowledged native connection.
    """
    with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        case.take(client, 12354)
        case.read_scene(client, role)
        client.send(ENTER_SCENE_OK, integer(1, 1))
        practice.GlobalPracticeTest.replies(case, client)
        yield client


def test_daily_copy_separates_signup_from_the_checked_entrance(tmp_path):
    """Keep admission at the coordinator and require reaching the assigned arena gate.

    Args:
        tmp_path: Isolated save for the admitted character.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "daily-entrance.sqlite3"
    scene, extras, quest, combat = lesson_profiles("copy")
    key = quest["mission_id"]
    gate = (1.25, 2.5, 0.25)
    quest["action"]["copy_scene"]["entry_area"] = {"position": list(gate), "radius": 0.125}
    with case.serve(
        scene, extra_scenes=extras, quest=quest, combat=combat, starting_stats=fixture.LAB_STARTING_STATS
    ) as (
        web,
        game,
    ):
        role = game.create_role("local", "Gate Witness", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with select(case, web, game, role) as client:
            move_client(client, gate)
            assert fields(request_packets(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT)[0][2] == 0
            assert not fields(request_packets(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)
            move_client(client, START)
            assert fields(request_packets(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT)[0][2] == 1
            assert not fields(request_packets(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)
        with select(case, web, game, role) as client:
            assert not fields(request_packets(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)
            move_client(client, gate)
            assert fields(request_packets(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)[0][1] == COPY


@pytest.mark.parametrize("objective", ("inspect", "field", "copy"))
def test_daily_attempt_carries_over_and_requires_fresh_objective_after_payout(tmp_path, objective):
    """Keep unfinished progress across reset and prevent rewards during a clock rollback.

    Args:
        tmp_path: Isolated save for the activity across a restart.
        objective: Native interaction, shared field defeat, or private trial.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "daily.sqlite3"
    scene, extras, quest, combat = lesson_profiles(objective)
    key = quest["mission_id"]
    serve = partial(
        case.serve,
        scene,
        extra_scenes=extras,
        quest=quest,
        combat=combat,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, scene_players=True),
    )
    combat_clock = Mock(return_value=1_000_000_000)

    def send(client, command, *args):
        """Send a native operation and collect its responses.

        Args:
            client: Acknowledged test connection.
            command: Native opcode to send.
            *args: Scalar request fields in wire order.

        Returns:
            Application packets before a heartbeat.
        """
        client.send(command, b"".join(integer(field, value) for field, value in enumerate(args, 1)))
        return practice.GlobalPracticeTest.replies(case, client)

    def progress(client, field_actor=FIELD_ACTORS[0]):
        """Execute the actual activity for an already active mission.

        Args:
            client: Character who is completing the current objective.
            field_actor: Shared target to defeat in the public field.
        """
        if objective == "copy":
            assert fields(send(client, MISSION_SPECIAL_OPERATE, key), ENTER_SCENE)[0][1] == COPY
            send(client, ENTER_SCENE_OK, 1)
            for actor in TARGETS[0]:
                combat_clock.return_value += 2_000_000_000
                result = send(client, USE_SKILL, SKILL, actor)
            assert fields(result, ENTER_SCENE)[0][1] == PUBLIC
            send(client, ENTER_SCENE_OK, 1)
        elif objective == "field":
            combat_clock.return_value += 2_000_000_000
            result = send(client, USE_SKILL, SKILL, field_actor)
        else:
            result = send(client, INSPECT, key, 0, 2)
        assert fields(result, MISSION_STATE) == [{1: key, 2: 0, 3: missions.COMPLETED}]

    with serve() as (web, game):
        web.clock = lambda: DAY
        role = game.create_role("local", "Daily Witness", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with select(case, web, game, role) as client:
            assert fields(send(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT)[0][2] == 1

    with patch("pwm.game.global_game.time_ns", combat_clock), serve() as (web, game):
        now = Mock(return_value=DAY + DAY_SECONDS)
        web.clock = now
        with select(case, web, game, role) as client:
            assert fields(send(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT) == [{2: 0}]
            progress(client)
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT) == [{1: key, 2: 1}]
            assert fields(send(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT) == [{2: 0}]
            now.return_value = DAY + 2 * DAY_SECONDS
            with game.connections_lock:
                (handler,) = game.connections
            handler.periodic_update()
            refreshed = MissionSyncList.FromString(case.take_body(client, MISSION_LIST))
            word, bit = divmod(key, 32)
            assert not refreshed.done_flag[word] & (1 << bit)
            assert fields(send(client, MISSION_ACCEPT, key), MISSION_ACCEPT_RESULT)[0][2] == 1
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT) == [{1: key, 2: 0}]
            now.return_value -= DAY_SECONDS
            progress(client, FIELD_ACTORS[1])
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT) == [{1: key, 2: 0}]
            now.return_value += DAY_SECONDS
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT) == [{1: key, 2: 1}]
            assert fields(send(client, MISSION_COMMIT, key), MISSION_COMMIT_RESULT) == [{1: key, 2: 0}]
        with web.transaction() as database:
            assert missions.mission_stage(database, role, key) == missions.TURNED_IN
            assert wallet_balance(database, role, SILVER_COIN, 0) == 2 * REWARD


def test_daily_attempt_cannot_be_a_one_time_quest_prerequisite():
    """Reject profiles that would reset a one-time quest's admission evidence."""
    _, _, daily, _ = lesson_profiles("inspect")
    one_time = daily | {
        "mission_id": daily["mission_id"] + 1,
        "repeat_daily": False,
        "prerequisite_id": daily["mission_id"],
    }
    with pytest.raises(ValueError, match="daily.*prerequisite"):
        parse_missions([daily, one_time])

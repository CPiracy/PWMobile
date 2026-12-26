"""Verify that reusable combat positions support independent copy trials."""

import struct
from functools import partial
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_global_practice as practice
from loopback_client import integer
from protocol.fixture_fields import scalar_fields

from pwm.db import missions as mission_store
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import (
    CREATE_NPC,
    CREATE_PLAYER,
    ENTER_SCENE_OK,
    LEAVE_COPY_SCENE,
    GlobalGameServer,
    Scene,
    SceneNpc,
)
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import LOGIN_RESULT

PUBLIC, COPY = 11, 185
QUESTS = (713, 714)
TARGETS = ((7001, 7002), (7101, 7102))
CONTACT, SKILL = 5657, 42001
START = (0.25, 2.5, 0.25)
ARRIVAL = (0.75, 2.5, 0.25)
TARGET_POSITIONS = ((0.75, 2.5, 0.25), (1.25, 2.5, 0.25))
ENTER_SCENE = 10954
TARGET_HP = 10672


def fields(packets, command):
    """Decode fields from matching frames in wire order.

    Args:
        packets: Responses behind a heartbeat.
        command: Packet ID to keep.

    Returns:
        The field mapping of each accepted response.
    """
    return [dict(scalar_fields(body)) for opcode, body in packets if opcode == command]


def trial_profiles():
    """Configure two trials sharing their terrain and battle slots.

    Returns:
        Source scene, private room, quests, and combat settings.
    """
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    terrain = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
    source = Scene(
        PUBLIC, START, ground=terrain, require_ground_contact=True, npcs=(SceneNpc(600, CONTACT, START, 1, 1),)
    )
    room = Scene(
        COPY,
        ARRIVAL,
        ground=terrain,
        require_ground_contact=True,
        exit_to=PUBLIC,
        personal_copy=True,
        npcs=tuple(
            SceneNpc(actor, CONTACT + 1, point, 1, 2)
            for actors in TARGETS
            for actor, point in zip(actors, TARGET_POSITIONS, strict=True)
        ),
    )
    quests = [
        {
            "mission_id": mission,
            "scene_class": PUBLIC,
            "prerequisite_id": None,
            "npc": {"data_id": CONTACT, "position": list(START), "radius": 0.2},
            "experience": 13,
            "silver": 17,
            "action": {
                "copy_scene": {
                    "scene_class": COPY,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "defeat_targets": list(actors),
                    "return_position": list(START),
                }
            },
        }
        for mission, actors in zip(QUESTS, TARGETS, strict=True)
    ]
    combat = {
        "attacks": [
            {"profession": 1, "skill_id": SKILL, "min_level": 1, "damage": 5, "radius": 2, "cooldown_ms": 1000}
        ],
        "targets": [
            {"scene_class": COPY, "server_id": actor, "hp": 5, "requires_mission": mission}
            for mission, actors in zip(QUESTS, TARGETS, strict=True)
            for actor in actors
        ],
    }
    return source, room, quests, combat


@pytest.mark.parametrize("second_exit", [START, TARGET_POSITIONS[-1]])
def test_native_trial_reuses_positions_without_mixing_players_or_rewards(tmp_path, second_exit):
    """Keep admission, visibility and combat private across a complete return.

    Args:
        tmp_path: Isolated world database directory.
        second_exit: Destination of the second player's independent assignment.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reuse.db"
    source, room, quests, combat = trial_profiles()
    quests[1]["action"]["copy_scene"]["return_position"] = list(second_exit)
    clock = 1_000_000_000
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: clock),
        case.serve(
            source,
            extra_scenes=(room,),
            quest=quests,
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as first,
        case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as second,
    ):

        def send(client, command, *args):
            """Send a native request and wait for application frames.

            Args:
                client: Connected role.
                command: Wire command identifier.
                *args: Optional scalar fields in tag order.

            Returns:
                Ordered opcode and payload pairs.
            """
            client.send(command, b"".join(integer(field, value) for field, value in enumerate(args, 1)))
            return practice.GlobalPracticeTest.replies(case, client)

        def npc_ids(packets):
            """Read the runtime identity of each advertised combat actor."""
            return [dict(scalar_fields(packet[1]))[1] for packet in fields(packets, CREATE_NPC)]

        roles = []
        for client, name in ((first, "TrialFirst"), (second, "TrialSecond")):
            case.take(client, LOGIN_RESULT)
            roles.append(case.create(client, name))
            case.read_scene(client, roles[-1])
            send(client, ENTER_SCENE_OK, 1)

        for client, mission, actors in zip((first, second), QUESTS, TARGETS, strict=True):
            accepted = send(client, MISSION_ACCEPT, mission)
            assert fields(accepted, MISSION_ACCEPT_RESULT)[0][2] == 1
            assert fields(send(client, MISSION_SPECIAL_OPERATE, mission), ENTER_SCENE)[0][1] == COPY
            snapshot = send(client, ENTER_SCENE_OK, 1)
            assert npc_ids(snapshot) == list(actors)
            assert not fields(snapshot, CREATE_PLAYER)

        assert not fields(send(first, USE_SKILL, SKILL, TARGETS[1][0]), TARGET_HP)
        assert fields(send(second, LEAVE_COPY_SCENE), ENTER_SCENE)[0][1] == PUBLIC
        send(second, ENTER_SCENE_OK, 1)
        assert tuple(game.role("second", roles[1])[axis] for axis in "xyz") == second_exit
        assert fields(send(first, MISSION_COMMIT, QUESTS[0]), MISSION_COMMIT_RESULT) == [{1: QUESTS[0], 2: 0}]
        assert fields(send(first, LEAVE_COPY_SCENE), ENTER_SCENE)[0][1] == PUBLIC
        send(first, ENTER_SCENE_OK, 1)
        assert tuple(game.role("local", roles[0])[axis] for axis in "xyz") == START
        refused = send(first, MISSION_ACCEPT, QUESTS[1])
        assert fields(refused, MISSION_ACCEPT_RESULT) == [{2: 0}]
        assert not fields(refused, ENTER_SCENE)
        assert fields(send(first, MISSION_SPECIAL_OPERATE, QUESTS[0]), ENTER_SCENE)[0][1] == COPY
        assert npc_ids(send(first, ENTER_SCENE_OK, 1)) == list(TARGETS[0])

        for index, actor in enumerate(TARGETS[0]):
            clock += 1_000_000_000
            hit = send(first, USE_SKILL, SKILL, actor)
            assert fields(hit, TARGET_HP) == [{1: actor, 2: 0}]
            if index == 0:
                assert not fields(hit, ENTER_SCENE)
            else:
                assert fields(hit, MISSION_STATE) == [{1: QUESTS[0], 2: 0, 3: mission_store.COMPLETED}]
                assert fields(hit, ENTER_SCENE)[0][1] == PUBLIC
        send(first, ENTER_SCENE_OK, 1)
        assert tuple(game.role("local", roles[0])[axis] for axis in "xyz") == START
        assert fields(send(first, MISSION_COMMIT, QUESTS[0]), MISSION_COMMIT_RESULT) == [{1: QUESTS[0], 2: 1}]
        assert fields(send(first, MISSION_COMMIT, QUESTS[0]), MISSION_COMMIT_RESULT) == [{1: QUESTS[0], 2: 0}]
        assert fields(send(first, MISSION_ACCEPT, QUESTS[1]), MISSION_ACCEPT_RESULT)[0][2] == 1

        with web.transaction() as database:
            assert mission_store.mission_stage(database, roles[0], QUESTS[0]) == mission_store.TURNED_IN
            assert mission_store.mission_stage(database, roles[1], QUESTS[1]) == mission_store.ACCEPTED
            assert mission_store.mission_stage(database, roles[1], QUESTS[0]) is None
            assert wallet_balance(database, roles[0], SILVER_COIN, 0) == 17
            assert wallet_balance(database, roles[1], SILVER_COIN, 0) == 0
        assert game.role("local", roles[0])["experience"] == 13
        assert game.role("second", roles[1])["experience"] == 0

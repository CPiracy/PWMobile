"""Verify the local automatic mission dialogue acknowledgement over native TCP."""

import struct
from copy import deepcopy
from dataclasses import replace

import pytest
import test_global_game as fixture
from loopback_client import integer, pending_packets, position
from protocol.fixture_fields import scalar_fields

from pwm.db import missions as mission_store
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import (
    MISSION_ABANDON,
    MISSION_ABANDON_RESULT,
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE,
    MISSION_STATE_REQUEST,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

CITY, OTHER, PRIOR, READ = 41, 42, 7491, 7492
SPAWN = (0.25, 4.0, 0.25)


def scenes():
    """Provide a grounded public source with an enabled water-only area and another public map."""
    shore = struct.pack("<IBBHH", 0, 1, 0, 400, 350)
    water = struct.pack("<IBBHH", 0, 0, 1, 400, 100)
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10, 6, 1)
    ground = PoleGrid(header + shore * 2 + water * 4)
    source = Scene(
        CITY,
        SPAWN,
        ground=ground,
        require_ground_contact=True,
        allow_pole_swim=True,
        npcs=(SceneNpc(6002, 602, SPAWN, 1, 0),),
    )
    return source, Scene(OTHER, SPAWN, ground=ground, require_ground_contact=True, allow_pole_swim=True)


def profiles():
    """Describe a local self-dialogue automatically accepted after one explicit parent."""
    return [
        {
            "scene_class": CITY,
            "mission_id": PRIOR,
            "npc": {"data_id": 602, "position": list(SPAWN), "radius": 0.2},
            "action": {"complete_on_accept": True},
            "auto_accept_next": READ,
        },
        {
            "scene_class": CITY,
            "mission_id": READ,
            "npc": None,
            "prerequisite_id": PRIOR,
            "action": {"read_message": True},
            "experience": 7,
            "silver": 11,
            "can_abandon": False,
        },
    ]


def test_read_profile_requires_automatic_parent_and_no_contact():
    """Retain a location-free reading objective with ordinary one-time rewards."""
    reader = parse_missions(profiles())[READ]
    assert reader.read_message is True
    assert reader.npc is None and reader.turn_in_npc is None and reader.action is None
    assert reader.prerequisites == (PRIOR,) and not reader.abandonable and not reader.complete_on_accept


@pytest.mark.parametrize(
    "problem",
    [
        "manual_parent",
        "missing_parent",
        "multiple_parents",
        "npc",
        "report",
        "starter",
        "abandon",
        "interaction",
        "move",
        "choice",
        "pickup",
        "area",
        "combined_action",
        "false_read",
        "integer_read",
        "nonboolean_recovery",
        "client_accept",
        "unlock",
    ],
)
def test_read_profile_rejects_competing_objectives(problem):
    """Require one automatic predecessor and prohibit alternate admission or completion modes."""
    plan = profiles()
    reader = plan[-1]
    if problem == "manual_parent":
        del plan[0]["auto_accept_next"]
    elif problem == "missing_parent":
        reader["prerequisite_id"] = None
    elif problem == "multiple_parents":
        del reader["prerequisite_id"]
        reader["prerequisite_any_of"] = [PRIOR, PRIOR - 1]
        plan.insert(0, deepcopy(plan[0]) | {"mission_id": PRIOR - 1})
    elif problem == "npc":
        reader["npc"] = plan[0]["npc"]
    elif problem == "report":
        reader["turn_in_npc"] = plan[0]["npc"]
    elif problem == "starter":
        reader["start_professions"] = [1]
    elif problem == "abandon":
        reader["can_abandon"] = True
    elif problem == "interaction":
        reader["turn_in_on_interaction"] = True
    elif problem == "move":
        reader["turn_in_on_public_move"] = True
    elif problem == "choice":
        reader["choice_prerequisite"] = PRIOR
    elif problem == "pickup":
        reader["pickup_prerequisite"] = {}
    elif problem == "area":
        reader["area_prerequisite"] = {}
    elif problem == "combined_action":
        reader["action"]["position"] = list(SPAWN)
    elif problem == "false_read":
        reader["action"]["read_message"] = False
    elif problem == "integer_read":
        reader["action"]["read_message"] = 1
    elif problem == "nonboolean_recovery":
        reader["action"]["recover_reading_after_turn_in"] = 1
    elif problem == "client_accept":
        reader["client_accept"] = {"logic_id": 1, "min_level": 1, "profession": 1}
    else:
        reader["unlock_function"] = 1
    with pytest.raises(ValueError):
        parse_missions(plan)


@pytest.mark.parametrize("problem", ["private", "no_ground", "missing"])
def test_read_profile_requires_registered_grounded_public_scene(tmp_path, problem):
    """Reject nonpublic or ungrounded reading locations at server construction."""
    source, other = scenes()
    plan = profiles()
    plan[-1]["scene_class"] = OTHER
    if problem == "private":
        other = replace(other, exit_to=CITY, arrival_only=True, allow_pole_swim=False)
    elif problem == "no_ground":
        other = Scene(OTHER, SPAWN)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reading-invalid.sqlite3"
    extra = () if problem == "missing" else (other,)
    with pytest.raises(ValueError, match="missing" if problem == "missing" else "read"):
        with case.serve(source, extra_scenes=extra, quest=plan, starting_stats=fixture.LAB_STARTING_STATS):
            pass


def packets_through_heartbeat(client):
    """Read queued responses through the next client heartbeat."""
    client.send(1)
    replies = []
    for opcode, payload in pending_packets(client, "reading heartbeat"):
        if opcode == 2:
            break
        replies.append((opcode, payload))
    return replies


def state_updates(client, *payloads):
    """Submit explicit objective states and capture only mission target updates."""
    for payload in payloads:
        client.send(MISSION_STATE_REQUEST, payload)
    return [dict(scalar_fields(body)) for opcode, body in packets_through_heartbeat(client) if opcode == MISSION_STATE]


def request_result(client, command, mission_id, result_command):
    """Send a native mission request and parse its dedicated result through a barrier."""
    client.send(command, integer(1, mission_id))
    results = [
        dict(scalar_fields(body)) for opcode, body in packets_through_heartbeat(client) if opcode == result_command
    ]
    assert len(results) == 1
    return results[0]


def saved_stage(web, role):
    """Read durable reading progress independently of the connection."""
    with web.transaction() as database:
        return mission_store.mission_stage(database, role, READ)


def rewards(web, game, role):
    """Read the actual experience and silver balances after a packet barrier."""
    with web.transaction() as database:
        silver = wallet_balance(database, role, SILVER_COIN, 0)
    return game.role("local", role)["experience"], silver


def select(case, client, role, scene_class=CITY):
    """Restore a character at its saved map before acknowledging the assignment."""
    case.take(client, 10003)
    client.send(11271, integer(1, role))
    case.take(client, 12354)
    case.read_scene(client, role, class_id=scene_class)


def acknowledge(client):
    """Acknowledge the native scene assignment and drain its snapshots."""
    client.send(10276, integer(1, 1))
    packets_through_heartbeat(client)


def test_reading_recovers_after_a_report_paid_by_the_previous_profile(tmp_path):
    """Restore an opted-in reading once without replaying either reward."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reading-upgrade.sqlite3"
    parent, reader = profiles()
    parent |= {"experience": 3, "silver": 5}
    legacy = {key: value for key, value in parent.items() if key != "auto_accept_next"}
    options = dict(extra_scenes=(other,), starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(source, quest=[legacy], **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "LegacyReader")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT) == {1: PRIOR, 2: 1}
            assert saved_stage(web, role) is None
            assert rewards(web, game, role) == (3, 5)
        game.save_position("local", role, other.spawn, scene=other, ground_profile=other.ground_profile)

    reader["action"]["recover_reading_after_turn_in"] = True
    state = integer(1, READ) + integer(2, 0) + integer(3, mission_store.COMPLETED)
    with case.serve(source, quest=[parent, reader], **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role, OTHER)
            acknowledge(client)
            assert saved_stage(web, role) is None
        game.save_position("local", role, SPAWN, scene=source, ground_profile=source.ground_profile)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            assert saved_stage(web, role) is None
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert rewards(web, game, role) == (3, 5)
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT) == {1: PRIOR, 2: 0}
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert state_updates(client, state, state) == [{1: READ, 2: 0, 3: 2}]
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 1}
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert rewards(web, game, role) == (10, 16)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.TURNED_IN
            assert state_updates(client, state) == []
            assert rewards(web, game, role) == (10, 16)


def test_read_message_requires_explicit_state_and_separate_commit_across_restarts(tmp_path):
    """Verify the owned, grounded self-dialogue and one atomic award across restarts."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reading.sqlite3"
    options = dict(quest=profiles(), extra_scenes=(other,), starting_stats=fixture.LAB_STARTING_STATS)
    valid = integer(1, READ) + integer(2, 0) + integer(3, mission_store.COMPLETED)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "ReadingOwner")
            case.read_scene(client, role, class_id=CITY)
            assert state_updates(client, valid) == []
            acknowledge(client)
            assert saved_stage(web, role) is None
            assert request_result(client, MISSION_ACCEPT, READ, MISSION_ACCEPT_RESULT) == {2: 0}
            assert state_updates(client, valid) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            client.send(MISSION_COMMIT, integer(1, PRIOR))
            automatic = packets_through_heartbeat(client)
            [accepted] = [dict(scalar_fields(body)) for opcode, body in automatic if opcode == MISSION_ACCEPT_RESULT]
            assert accepted[2] == 1
            case.assert_mission_entry(accepted[1], READ, mission_store.ACCEPTED)
            assert {1: PRIOR, 2: 1} in [
                dict(scalar_fields(body)) for opcode, body in automatic if opcode == MISSION_COMMIT_RESULT
            ]
            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert rewards(web, game, role) == (0, 0)
            assert request_result(client, MISSION_ABANDON, READ, MISSION_ABANDON_RESULT) == {1: READ, 2: 0}
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert game.change_mission("local", role, game.missions[READ], commit=False) is None
            assert game.change_mission("local", role, game.missions[READ], commit=True) is None
            assert (
                state_updates(
                    client,
                    integer(1, READ) + integer(3, 2),
                    integer(1, READ) + integer(2, 1) + integer(3, 2),
                    integer(1, READ) + integer(2, 0) + integer(3, 1),
                    valid + integer(2, 0),
                    valid + integer(4, 6002),
                )
                == []
            )
            for x in (0.75, 1.25, 1.75):
                client.send(13032, position((x, 4.0, 0.25)))
                packets_through_heartbeat(client)
            assert not source.ground.on_surface((1.75, 4.0, 0.25))
            assert game.role("local", role)["x"] == 1.75
            assert state_updates(client, valid) == []
            for x in (1.25, 0.75, 0.25):
                client.send(13032, position((x, 4.0, 0.25)))
                packets_through_heartbeat(client)
            game.save_position("local", role, SPAWN, scene=source, ground_profile="stale-ground")
            assert state_updates(client, valid) == []
            game.save_position("local", role, SPAWN, scene=source, ground_profile=source.ground_profile)
            assert saved_stage(web, role) == mission_store.ACCEPTED
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as client:
            case.take(client, 10003)
            foreign = case.create(client, "ReadingWitness")
            case.read_scene(client, foreign, class_id=CITY)
            acknowledge(client)
            assert state_updates(client, valid) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert saved_stage(web, foreign) is None and saved_stage(web, role) == mission_store.ACCEPTED
        game.save_position("local", role, other.spawn, scene=other, ground_profile=other.ground_profile)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role, OTHER)
            acknowledge(client)
            assert state_updates(client, valid) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert saved_stage(web, role) == mission_store.ACCEPTED
        game.save_position("local", role, SPAWN, scene=source, ground_profile=source.ground_profile)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            assert state_updates(client, valid) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert state_updates(client, valid, valid) == [{1: READ, 2: 0, 3: 2}]
            assert saved_stage(web, role) == mission_store.COMPLETED
            assert rewards(web, game, role) == (0, 0)
            game.save_position("local", role, (0.25, 8.0, 0.25), scene=source, ground_profile=source.ground_profile)
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert saved_stage(web, role) == mission_store.COMPLETED
            game.save_position("local", role, SPAWN, scene=source, ground_profile=source.ground_profile)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.COMPLETED
            assert state_updates(client, valid) == []
            assert rewards(web, game, role) == (0, 0)
            client.send(MISSION_COMMIT, integer(1, READ) + integer(1, READ))
            assert all(opcode != MISSION_COMMIT_RESULT for opcode, _ in packets_through_heartbeat(client))
            assert saved_stage(web, role) == mission_store.COMPLETED
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 1}
            assert saved_stage(web, role) == mission_store.TURNED_IN
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert rewards(web, game, role) == (7, 11)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert saved_stage(web, role) == mission_store.TURNED_IN
            assert state_updates(client, valid) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert request_result(client, MISSION_ACCEPT, READ, MISSION_ACCEPT_RESULT) == {2: 0}
            assert rewards(web, game, role) == (7, 11)


def test_read_profile_never_accepts_after_an_already_turned_in_parent(tmp_path):
    """Keep old prerequisite history from manufacturing a new automatic acknowledgement."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reading-existing-parent.sqlite3"
    with case.serve(source, extra_scenes=(other,), quest=profiles(), starting_stats=fixture.LAB_STARTING_STATS) as (
        web,
        game,
    ):
        role = game.create_role("local", "PriorOwner", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with web.transaction(write=True) as database:
            parent = game.missions[PRIOR]
            assert parent.accept(database, role)
            assert parent.advance(database, role, mission_store.COMPLETED, mission_store.TURNED_IN)
            assert not game.missions[READ].accept(database, role)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, READ, MISSION_ACCEPT_RESULT) == {2: 0}
            assert state_updates(client, integer(1, READ) + integer(2, 0) + integer(3, 2)) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
            assert saved_stage(web, role) is None


def test_read_message_can_open_one_normal_automatic_successor(tmp_path):
    """Accept a second reading only when the first is explicitly turned in."""
    source, other = scenes()
    plan = profiles()
    successor = READ + 1
    plan[-1]["auto_accept_next"] = successor
    plan.append(
        dict(
            scene_class=CITY,
            mission_id=successor,
            npc=None,
            prerequisite_any_of=[READ],
            action={"read_message": True},
            experience=3,
        )
    )
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reading-chain.sqlite3"
    with case.serve(source, extra_scenes=(other,), quest=plan, starting_stats=fixture.LAB_STARTING_STATS) as (
        web,
        game,
    ):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "ReadingChain")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT) == {1: PRIOR, 2: 1}
            state = integer(1, successor) + integer(2, 0) + integer(3, 2)
            assert state_updates(client, state) == []
            assert state_updates(client, integer(1, READ) + integer(2, 0) + integer(3, 2)) == [{1: READ, 2: 0, 3: 2}]
            assert state_updates(client, state) == []
            client.send(MISSION_COMMIT, integer(1, READ))
            replies = packets_through_heartbeat(client)
            [accepted] = [dict(scalar_fields(body)) for opcode, body in replies if opcode == MISSION_ACCEPT_RESULT]
            assert accepted[2] == 1
            case.assert_mission_entry(accepted[1], successor, mission_store.ACCEPTED)
            assert {1: READ, 2: 1} in [
                dict(scalar_fields(body)) for opcode, body in replies if opcode == MISSION_COMMIT_RESULT
            ]
            assert state_updates(client, state) == [{1: successor, 2: 0, 3: 2}]
            assert request_result(client, MISSION_COMMIT, successor, MISSION_COMMIT_RESULT) == {1: successor, 2: 1}
            assert rewards(web, game, role) == (10, 11)


def test_read_message_uses_its_own_public_scene_after_a_different_city_parent(tmp_path):
    """Allow the configured public destination while refusing the parent's city."""
    source, other = scenes()
    plan = profiles()
    plan[-1]["scene_class"] = OTHER
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reading-other-city.sqlite3"
    with case.serve(source, extra_scenes=(other,), quest=plan, starting_stats=fixture.LAB_STARTING_STATS) as (
        web,
        game,
    ):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "OtherCityReader")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT) == {1: PRIOR, 2: 1}
            assert saved_stage(web, role) == mission_store.ACCEPTED
            state = integer(1, READ) + integer(2, 0) + integer(3, 2)
            assert state_updates(client, state) == []
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 0}
        game.save_position("local", role, other.spawn, scene=other, ground_profile=other.ground_profile)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role, OTHER)
            acknowledge(client)
            assert state_updates(client, state) == [{1: READ, 2: 0, 3: 2}]
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT) == {1: READ, 2: 1}
            assert rewards(web, game, role) == (7, 11)


def delivered_reading(**access):
    """Provide an arrival letter without a fictitious automatic parent."""
    prior, letter = profiles()
    del prior["auto_accept_next"]
    letter.update(
        prerequisite_id=None,
        action={"read_message": True, "deliver_on_arrival": True},
        access=access,
    )
    return [prior, letter]


@pytest.mark.parametrize("problem", ["no_access", "prior", "recovery", "nonboolean", "next"])
def test_arrival_letter_requires_an_independent_checked_trigger(problem):
    """Reject ambiguous delivery policies instead of treating them as rewards on login."""
    plan = delivered_reading(min_level=20)
    letter = plan[1]
    if problem == "no_access":
        letter.pop("access")
    elif problem == "prior":
        letter["prerequisite_id"] = PRIOR
    elif problem == "recovery":
        letter["action"]["recover_reading_after_turn_in"] = True
    elif problem == "nonboolean":
        letter["action"]["deliver_on_arrival"] = 1
    else:
        plan[0]["auto_accept_next"] = READ
    with pytest.raises(ValueError):
        parse_missions(plan)


@pytest.mark.parametrize(
    ("access", "first", "second"),
    [
        ({"min_level": 1}, True, True),
        ({"min_level": 2}, False, False),
        ({"all_of": [PRIOR]}, False, True),
    ],
)
def test_letter_appears_only_on_eligible_scene_entry(tmp_path, access, first, second):
    """Gate delivery, explicit reading and a single payment on a real role."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "inbox.sqlite3"
    options = dict(quest=delivered_reading(**access), extra_scenes=(other,), starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "Reader")
            case.read_scene(client, role, class_id=CITY)
            assert saved_stage(web, role) is None
            acknowledge(client)
            assert saved_stage(web, role) == (mission_store.ACCEPTED if first else None)
            assert request_result(client, MISSION_ACCEPT, READ, MISSION_ACCEPT_RESULT)[2] == 0
            assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
            assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
            assert saved_stage(web, role) == (mission_store.ACCEPTED if first else None)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert saved_stage(web, role) == (mission_store.ACCEPTED if second else None)
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT)[2] == 0
            state = integer(1, READ) + integer(2, 0) + integer(3, mission_store.COMPLETED)
            assert state_updates(client, state, state) == ([{1: READ, 2: 0, 3: 2}] if second else [])
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT)[2] == int(second)
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT)[2] == 0
            assert rewards(web, game, role) == ((7, 11) if second else (0, 0))
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert saved_stage(web, role) == (mission_store.TURNED_IN if second else None)
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT)[2] == 0


def test_secret_letter_cannot_be_submitted_away_from_recipient(tmp_path):
    """Require the actual recipient after reading at a different location."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "recipient.sqlite3"
    plan = delivered_reading(min_level=1)
    plan[1]["turn_in_npc"] = plan[0]["npc"]
    options = dict(quest=plan, extra_scenes=(other,), starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "Postman")
            case.read_scene(client, role, class_id=CITY)
            acknowledge(client)
            state = integer(1, READ) + integer(2, 0) + integer(3, mission_store.COMPLETED)
            assert state_updates(client, state) == [{1: READ, 2: 0, 3: 2}]
        game.save_position("local", role, (0.75, 4.0, 0.25), scene=source, ground_profile=source.ground_profile)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT)[2] == 0
            assert rewards(web, game, role) == (0, 0)
        game.save_position("local", role, SPAWN, scene=source, ground_profile=source.ground_profile)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            select(case, client, role)
            acknowledge(client)
            assert request_result(client, MISSION_COMMIT, READ, MISSION_COMMIT_RESULT)[2] == 1
            assert rewards(web, game, role) == (7, 11)

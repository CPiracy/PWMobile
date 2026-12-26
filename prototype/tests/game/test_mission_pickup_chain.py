"""Exercise ordered local action receipts and shared positions for garden purchases."""

import test_global_game as fixture
from test_mission_choice_objectives import move_client, send
from test_mission_pickups import CITY, POINTS, SPAWN, flat_scene
from test_read_message_quest import request_result

from pwm.db import missions
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE_REQUEST,
)
from pwm.protocol.global_wire import LOGIN_RESULT


def garden_rules():
    """Create both paths with shared terrain but separate native mission and action IDs."""
    contact = {"position": list(SPAWN), "radius": 0.2, "data_id": flat_scene().npcs[0].data_id}
    rows = []
    for key, parent, first in ((2919, 2930, 2916), (2926, 2931, 2923)):
        rows.append(
            dict(mission_id=parent, npc=contact, scene_class=CITY, prerequisite_id=None, action={"speak": True})
        )
        chain = [
            {
                "pickup_mission_id": client_id,
                "scene_class": CITY,
                "targets": [
                    {
                        "count": 1,
                        "objects": [
                            {"position": list(point), "radius": 0.2, "seconds": 2, "object_id": client_id * 10}
                        ],
                    }
                ],
                "confirm_after_contact": True,
            }
            for client_id, point in zip(range(first, first + 3), POINTS, strict=True)
        ]
        rows.append(
            dict(
                mission_id=key,
                npc=contact,
                scene_class=CITY,
                prerequisite_id=parent,
                action={"pay_silver": 5000},
                pickup_chain=chain,
            )
        )
    return rows


def test_garden_purchase_requires_each_ordered_client_action(tmp_path):
    """Require each receipt in its branch, even where another branch uses the same point.

    Args:
        tmp_path: Isolated SQLite store for a single fresh character.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "garden.sqlite3"
    moment = [1800000000.0]

    def game_factory(world, *args, **kwargs):
        """Mount a deterministic clock in the isolated test world."""
        world.clock = lambda: moment[0]
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    with (
        case.serve(
            flat_scene(),
            quest=garden_rules(),
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=game_factory,
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "Gardener")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, 2930, missions.TURNED_IN, None)
        assert request_result(client, MISSION_ACCEPT, 2919, MISSION_ACCEPT_RESULT)[2] == 0
        move_client(client, POINTS[2])
        moment[0] += 3
        send(client, MISSION_STATE_REQUEST, 2918, 0, missions.COMPLETED)
        with game.world.transaction() as db:
            assert not missions.pickup_receipts(db, role, 2918)
        for key, other, point in zip(range(2916, 2919), range(2923, 2926), POINTS, strict=True):
            move_client(client, point)
            moment[0] += 3
            send(client, MISSION_STATE_REQUEST, key, 0, missions.COMPLETED)
            send(client, MISSION_STATE_REQUEST, other, 0, missions.COMPLETED)
            with game.world.transaction() as db:
                assert set(missions.pickup_receipts(db, role, key)) == {key * 10}
                assert not missions.pickup_receipts(db, role, other)
        move_client(client, SPAWN)
        assert request_result(client, MISSION_ACCEPT, 2919, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_ACCEPT, 2926, MISSION_ACCEPT_RESULT)[2] == 0


def test_pending_garden_reset_keeps_its_paid_prior_choice(tmp_path):
    """Distinguish a saved timer from a new offer after the fertilizer requirement.

    Args:
        tmp_path: Isolated world database for the previous and new admissions.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "garden-legacy.sqlite3"
    moment = [1800000000.0]
    rows = garden_rules()
    rows.append(
        {
            "mission_id": 2921,
            "prerequisite_id": 2919,
            "scene_class": CITY,
            "npc": rows[0]["npc"],
            "turn_in_npc": rows[0]["npc"],
            "action": {"next_world_reset": True},
            "legacy_admission": {"prerequisite_id": 2930},
            "silver": 2,
        }
    )

    def game_factory(world, *args, **kwargs):
        """Mount a deterministic clock in the isolated test world."""
        world.clock = lambda: moment[0]
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    with (
        case.serve(flat_scene(), quest=rows, starting_stats=fixture.LAB_STARTING_STATS, game_factory=game_factory) as (
            web,
            game,
        ),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "OldGardener")
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, 2930, missions.TURNED_IN, None)
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        assert request_result(client, MISSION_ACCEPT, 2921, MISSION_ACCEPT_RESULT)[2] == 0
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, 2921, missions.COMPLETED, None)
        assert request_result(client, MISSION_COMMIT, 2921, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 2921, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            assert missions.mission_stage(db, role, 2921) == missions.TURNED_IN
            assert missions.mission_stage(db, role, 2919) is None

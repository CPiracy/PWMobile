"""Exercise the artifact timer that starts only when its item is used."""

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import move_client, send
from test_mission_pickups import CITY, RECIPIENT, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import USE_ITEM, load_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT


def test_item_starts_one_eight_second_timer_at_its_artifact(tmp_path):
    """Prove that waiting idly or using a second note cannot start or extend the countdown.

    Args:
        tmp_path: Isolated SQLite store hosting this artifact and role.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "artifact.sqlite3"
    moment = [1800000000.0]
    note, key = 1165, 4726
    actor = flat_scene().npcs[0]
    row = {
        "mission_id": key,
        "prerequisite_id": None,
        "scene_class": CITY,
        "npc": {"position": list(SPAWN), "radius": 0.3, "data_id": actor.data_id},
        "action": {"countdown_seconds": 8},
        "timer_item": note,
        "entry_items": [{"item_id": note, "quantity": 2}],
    }

    def factory(world, *args, **kwargs):
        """Mount a deterministic clock in the isolated local server."""
        world.clock = lambda: moment[0]
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    with (
        case.serve(
            flat_scene(),
            quest=[row],
            bag={"slots": 2, "items": {str(note): {"bound": True, "max_stack": 99}}},
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=factory,
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "ArtifactReader")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 1
        moment[0] += 20
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            (stack,) = load_bag(db, role).values()
            assert stack.quantity == 2
        use = integer(1, 0) + integer(2, stack.guid) + integer(3, 1)
        move_client(client, RECIPIENT)
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        with game.world.transaction() as db:
            assert sum(stack.quantity for stack in load_bag(db, role).values()) == 2
        move_client(client, SPAWN)
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        moment[0] += 7
        client.send(USE_ITEM, use)
        packets_through_heartbeat(client)
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
        moment[0] += 1
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            assert missions.mission_stage(db, role, key) == missions.TURNED_IN
            assert sum(stack.quantity for stack in load_bag(db, role).values()) == 1

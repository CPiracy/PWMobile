"""Require a genuine Ascendance Stone use in the accepted recovery route."""

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions
from pwm.db.roles import owned_role, save_role_progression
from pwm.game.global_game import ENTER_SCENE_OK
from pwm.game.global_inventory import USE_ITEM, add_items, load_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT

CONTACT = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}
STONE = 1126
QUESTS = [
    dict(
        mission_id=811,
        prerequisite_id=None,
        scene_class=CITY,
        npc=CONTACT,
        action={"speak": True},
        auto_accept_next=814,
    ),
    dict(
        mission_id=813,
        prerequisite_id=811,
        scene_class=CITY,
        npc=CONTACT,
        action={"character_objective": {"kind": "ascension", "target": 3, "item_id": STONE}},
        auto_accept_next=814,
    ),
    dict(
        mission_id=814,
        prerequisite_any_of=[813, 811],
        scene_class=CITY,
        npc=None,
        action={"reach_level": 4},
        personal_level_report=True,
    ),
]


def test_ascendance_stone_and_real_level_change_are_committed_together(tmp_path):
    """Reject the stone before its assignment and debit it on the valid alternate ascension."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "ascendance-stone.sqlite3"
    progression = {
        "automatic": {
            "max_auto_level": 5,
            "server_level": 5,
            "ascension_gates": {"2": 811},
            "levels": {
                str(level): {"exp_required": 100, "stat_increases_by_profession": {"1": {}}} for level in range(1, 5)
            },
        }
    }
    bag = {"slots": 20, "items": {str(STONE): {"max_stack": 10, "bound": True}}}
    with (
        case.serve(
            flat_scene(), starting_stats=fixture.LAB_STARTING_STATS, quest=QUESTS, progression=progression, bag=bag
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "AscensionSeeker")
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            save_role_progression(db, dict(owned_role(db, "local", role), level=2, experience=99))
            assert add_items(db, role, game.bag, STONE, 2)
            (guid,) = (stack.guid for stack in load_bag(db, role).values() if stack.item_id == STONE)

        def use_stone():
            """Run the exact Global backpack request."""
            client.send(USE_ITEM, integer(1, 0) + integer(2, guid) + integer(3, 1))
            packets_through_heartbeat(client)

        use_stone()
        with game.world.transaction(write=True) as db:
            assert sum(stack.quantity for stack in load_bag(db, role).values()) == 2
            assert missions.accept(db, role, 811, missions.TURNED_IN, None)
        assert request_result(client, MISSION_ACCEPT, 813, MISSION_ACCEPT_RESULT)[2] == 1
        use_stone()
        with game.world.transaction() as db:
            assert sum(stack.quantity for stack in load_bag(db, role).values()) == 2
            assert missions.mission_stage(db, role, 813) == missions.ACCEPTED
        assert game.grant_experience("local", role, 1)
        packets_through_heartbeat(client)
        use_stone()
        use_stone()
        with game.world.transaction() as db:
            assert sum(stack.quantity for stack in load_bag(db, role).values()) == 1
            assert owned_role(db, "local", role)["level"] == 3
            assert missions.mission_stage(db, role, 813) == missions.COMPLETED
        assert request_result(client, MISSION_COMMIT, 813, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 813, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            assert missions.mission_stage(db, role, 814) == missions.ACCEPTED

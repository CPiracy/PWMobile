"""Exercise a starter Pneuma card after the confirmed conversion and media payment."""

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import move_client, send
from test_mission_pickups import CITY, POINTS, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import missions, pneuma
from pwm.db.roles import owned_role, save_role_progression
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import USE_ITEM, add_items, load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_STATE_REQUEST,
)
from pwm.game.global_pneuma import SYNC_PNEUMA
from pwm.protocol.global_wire import LOGIN_RESULT


def starting_bag(tmp_path):
    """Provide one native scroll, its matching shard and three tutorial media."""
    items = (13040, 13052, 1118, 1119, 1120)
    common = [
        "Id MaxStackSize CanUse MinLevelRequire MaxLevelRequire NeedXiuZhenLv IsSeasonLimit ProfessionRequire SexReq IsCanBatchUse Color",
        *(f"{key} 99 {int(key >= 13040)} 1 999 -1 0 -1 -1 0 2" for key in items),
    ]
    uses = [
        "Id ScriptId IsSkillUse ConsumeFlag UseParamA UseParamB CoolDownId NeatenAutoUseType UseParamC",
        "13040 291 0 1 3 1 -1 -1 0",
        "13052 292 0 1 3 1 -1 6 0",
    ]
    for table, rows in (("CommonItem", common), ("UsableItem", uses)):
        content = chr(10).join(row.replace(" ", chr(9)) for row in rows) + chr(10)
        (tmp_path / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
    return backpack_from_tables(tmp_path, {"slots": 7, "items": {str(key): {"bound": True} for key in items}})


def test_confirmed_conversion_is_required_before_native_card_use(tmp_path):
    """Apply one actual card only after ordered local conditions and media debit.

    Args:
        tmp_path: Isolated SQLite store and small authored inventory fixture.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "pneuma.sqlite3"
    moment = [1800000000.0]
    contact = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}
    quest = [
        dict(mission_id=1937, prerequisite_id=None, scene_class=CITY, npc=contact, action={"speak": True}),
        {
            "mission_id": 1939,
            "prerequisite_id": 1937,
            "scene_class": CITY,
            "npc": contact,
            "unlock_function": 108,
            "unlock_function_min_level": 40,
            "action": {"item_operation": {"kind": "pneuma_use", "item_id": 13040, "source_id": 3, "count": 1}},
            "entry_items": [{"item_id": 13040, "quantity": 1}],
            "entry_cost": [{"item_id": key, "quantity": 1} for key in (1118, 1119, 1120)],
            "pickup_prerequisite": {
                "pickup_mission_id": 1938,
                "scene_class": CITY,
                "confirm_after_contact": True,
                "targets": [
                    {
                        "count": 1,
                        "objects": [{"object_id": 19380, "position": list(POINTS[0]), "radius": 0.18, "seconds": 2}],
                    }
                ],
            },
        },
    ]

    def factory(world, *args, **kwargs):
        """Mount the test clock in the local server."""
        world.clock = lambda: moment[0]
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    with (
        case.serve(
            flat_scene(),
            quest=quest,
            bag=starting_bag(tmp_path),
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=factory,
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "MediaFinder")
        case.read_scene(client, role, class_id=CITY, config={587: 0, 1445: 1})
        send(client, ENTER_SCENE_OK, 1)
        with game.world.transaction(write=True) as db:
            save_role_progression(db, dict(owned_role(db, "local", role), level=40))
            assert missions.accept(db, role, 1937, missions.TURNED_IN, None)
            assert add_items(db, role, game.bag, 1118, 1)
            assert add_items(db, role, game.bag, 1119, 1)
        assert request_result(client, MISSION_ACCEPT, 1939, MISSION_ACCEPT_RESULT)[2] == 0
        move_client(client, POINTS[0])
        moment[0] += 3
        send(client, MISSION_STATE_REQUEST, 1938, 0, missions.COMPLETED)
        move_client(client, SPAWN)
        assert request_result(client, MISSION_ACCEPT, 1939, MISSION_ACCEPT_RESULT)[2] == 0
        with game.world.transaction(write=True) as db:
            assert missions.mission_stage(db, role, 1938) is None
            assert {stack.item_id for stack in load_bag(db, role).values()} == {1118, 1119}
            assert add_items(db, role, game.bag, 1120, 1)
        assert request_result(client, MISSION_ACCEPT, 1939, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 1939, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction() as db:
            (card,) = load_bag(db, role).values()
            assert card.item_id == 13040
        use = integer(1, 0) + integer(2, card.guid) + integer(3, 1)
        client.send(USE_ITEM, use)
        assert any(command == SYNC_PNEUMA for command, _ in packets_through_heartbeat(client))
        assert request_result(client, MISSION_COMMIT, 1939, MISSION_COMMIT_RESULT)[2] == 1
        with game.world.transaction() as db:
            assert pneuma.card(db, role, 3) is not None
            assert missions.mission_stage(db, role, 1939) == missions.TURNED_IN
            assert not load_bag(db, role)

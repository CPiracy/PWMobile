"""Verify starter book and Eidolon objectives through native Global actions."""

from functools import partial

import test_global_game as fixture
from loopback_client import integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import books, eidolons, missions
from pwm.game import global_eidolons, global_sacred_books
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer
from pwm.game.global_inventory import USE_ITEM, load_bag, parse_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT

BOOK = 8
BOOK_ITEM = 8007
COMPANION_GUID = 51011303
COMPANION_TEMPLATE = 8
EGG = 11303
CONTACT = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}
QUESTS = [
    dict(
        mission_id=522,
        prerequisite_id=None,
        scene_class=CITY,
        npc=CONTACT,
        action={"complete_on_accept": True},
        items=[{"item_id": EGG, "quantity": 1}],
    ),
    dict(
        mission_id=510,
        prerequisite_id=522,
        scene_class=CITY,
        npc=None,
        action={"character_objective": {"kind": "summon_companion", "target": COMPANION_TEMPLATE}},
    ),
    dict(mission_id=7731, prerequisite_id=None, scene_class=CITY, npc=CONTACT, action={"speak": True}),
    dict(
        mission_id=7733,
        prerequisite_id=7731,
        scene_class=CITY,
        npc=None,
        auto_accept_next=7732,
        action={"character_objective": {"kind": "master_book", "target": BOOK}},
    ),
    dict(
        mission_id=7732,
        prerequisite_id=7733,
        scene_class=CITY,
        npc=None,
        action={"character_objective": {"kind": "equip_book", "target": BOOK}},
    ),
]


def test_book_learning_and_equipping_are_distinct_authoritative_actions(tmp_path):
    """Advance the two phases only through an owned book and a committed board placement."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "lesson.sqlite3"
    bag = parse_bag({"slots": 20, "items": {str(item): {"bound": True, "max_stack": 10} for item in (BOOK_ITEM, EGG)}})
    factory = partial(
        GlobalGameServer,
        sacred_books={str(BOOK): {"item_id": BOOK_ITEM, "luck_bonus": 1}},
        sacred_book_first_slot_level=1,
        eidolon_missions={str(COMPANION_GUID): {"data_id": COMPANION_TEMPLATE, "mission_id": 522, "egg_item": EGG}},
    )
    with (
        case.serve(
            flat_scene(), quest=QUESTS, bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "PracticeApprentice")
        case.read_scene(client, role, class_id=CITY, config={587: 0, 489: 1, 1461: 1, 1963: 1})
        send(client, ENTER_SCENE_OK, 1)
        packets_through_heartbeat(client)

        def ask(key, *, commit=False, allowed=True):
            """Read the status of an actual authorized quest request."""
            opcode, result = (
                (MISSION_COMMIT, MISSION_COMMIT_RESULT) if commit else (MISSION_ACCEPT, MISSION_ACCEPT_RESULT)
            )
            fields = request_result(client, opcode, key, result)
            assert fields[2] == int(allowed), (key, fields)

        def stage(key):
            """Return the committed mission stage."""
            with game.world.transaction() as db:
                return missions.mission_stage(db, role, key)

        ask(510, allowed=False)
        ask(7733, allowed=False)
        client.send(global_eidolons.SELECT, integer(1, COMPANION_GUID))
        packets_through_heartbeat(client)
        with game.world.transaction(write=True) as db:
            assert eidolons.selection(db, role) is None
            assert missions.accept(db, role, 7731, missions.TURNED_IN, None)
        ask(522)
        ask(522, commit=True)
        ask(510)
        ask(510, commit=True, allowed=False)
        client.send(global_eidolons.SELECT, integer(1, COMPANION_GUID))
        packets_through_heartbeat(client)
        assert stage(510) == missions.ACCEPTED
        with game.world.transaction() as db:
            (egg,) = [stack.guid for stack in load_bag(db, role).values() if stack.item_id == EGG]
        client.send(USE_ITEM, integer(1, 0) + integer(2, egg) + integer(3, 1))
        packets_through_heartbeat(client)
        assert stage(510) == missions.ACCEPTED
        with game.world.transaction() as db:
            assert all(stack.item_id != EGG for stack in load_bag(db, role).values())
        client.send(global_eidolons.SELECT, integer(1, COMPANION_GUID))
        packets_through_heartbeat(client)
        assert stage(510) == missions.COMPLETED
        ask(510, commit=True)

        board = integer(1, 0) + integer(2, BOOK) + integer(3, 0) + integer(4, 1)
        ask(7733)
        ask(7733, commit=True, allowed=False)
        client.send(global_sacred_books.ACTIVATE_BOOK, integer(1, BOOK))
        packets_through_heartbeat(client)
        assert stage(7733) == missions.ACCEPTED
        assert game.grant_item("local", role, BOOK_ITEM, 1)
        packets_through_heartbeat(client)
        ask(7733, commit=True, allowed=False)
        client.send(global_sacred_books.SET_BOARD_SLOT, board)
        packets_through_heartbeat(client)
        assert stage(7733) == missions.ACCEPTED
        client.send(global_sacred_books.ACTIVATE_BOOK, integer(1, BOOK))
        packets_through_heartbeat(client)
        assert stage(7733) == missions.COMPLETED
        ask(7733, commit=True)
        assert stage(7732) == missions.ACCEPTED
        ask(7732, commit=True, allowed=False)
        client.send(global_sacred_books.SET_BOARD_SLOT, board)
        packets_through_heartbeat(client)
        assert stage(7732) == missions.COMPLETED
        ask(7732, commit=True)
        ask(7732, commit=True, allowed=False)
        with game.world.transaction() as db:
            assert books.rank(db, role, BOOK) == 1
            assert books.first_slot(db, role) == BOOK

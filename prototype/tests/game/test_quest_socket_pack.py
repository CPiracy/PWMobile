"""Verify that authored socket lessons extend only mounted predecessors."""

import tomllib
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path

import pytest
import test_global_game as fixture
import test_global_practice as practice
from loopback_client import SPAWN, assert_game_config, integer
from protocol.fixture_fields import scalar_fields
from test_mission_item_operations_tcp import packets_for

from pwm.db import gem_sockets, missions
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import load_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_missions import parse_mission, parse_missions
from pwm.game.global_shop import SILVER_COIN

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-socket-pack.toml"
CONTACTS = {468: (6191, (4, 0, 0)), 479: (5657, (8, 0, 0)), 591: (6387, (12, 0, 0)), 992: (5657, (8, 0, 0))}


@pytest.mark.parametrize("with_992", (False, True))
def test_socket_pack_keeps_active_predecessors_and_does_not_replace_missing_work(with_992):
    """Keep 1965 unavailable until the combat predecessor is mounted.

    Args:
        with_992: Whether the composition includes the prerequisite encounter.
    """
    from attach_quest_sockets import build_socket_lessons

    policy = tomllib.loads(PACK.read_text(encoding="utf-8"))
    prior = parse_missions(
        [
            {
                "mission_id": key,
                "scene_class": 11,
                "npc": {"data_id": npc, "position": list(point), "radius": 0.8},
                "turn_in_npc": {"data_id": npc, "position": list(point), "radius": 0.8},
                "action": {"speak": True},
            }
            for key, (npc, point) in CONTACTS.items()
            if with_992 or key != 992
        ]
    )
    actors = tuple(SceneNpc(npc + 2000000, npc, point, 1, 0) for npc, point in set(CONTACTS.values()))
    scene = Scene(11, (0, 0, 0), npcs=actors)
    rows = build_socket_lessons(policy, {11: scene}, prior)
    lessons = {row["mission_id"]: parse_mission(row, None) for row in rows}
    expected = {264: 468, 1964: 479, 1966: 591}
    if with_992:
        expected[1965] = 992
    assert set(lessons) == set(expected)
    for key, predecessor in expected.items():
        lesson = lessons[key]
        assert lesson.prerequisites == (predecessor,)
        workshop = prior[479 if key == 264 else predecessor].turn_in_npc
        assert lesson.npc == lesson.turn_in_npc == workshop
        assert lesson.access.min_level == 15
        assert lesson.access.professions == tuple(range(15))
        assert lesson.item_operation.kind == "socket"
        assert lesson.item_operation.issue_at_accept


def test_socket_lessons_use_new_insertions_after_a_saved_slot_is_occupied(tmp_path):
    """Complete two lessons through separate insertions and one native removal.

    Args:
        tmp_path: Isolated catalog and character database directory.
    """
    case = fixture.GlobalGameTest()
    case.directory = tmp_path
    case.database = tmp_path / "socket.sqlite3"

    weapon, gem, other = 830201, 830202, 830203
    case.gem_socket_profile()
    bag = backpack_from_tables(
        case.directory,
        {
            "slots": 8,
            "items": {str(weapon): {"bound": True}, str(gem): {"bound": True}, str(other): {"bound": False}},
            "training_socket": {
                "min_level": 15,
                "loadouts": {"4": {"item_id": weapon, "gem_id": gem, "physical_attack_bonus": 18}},
            },
            "physical_attack_base": [100, 100],
        },
    )
    scene = Scene(11, SPAWN, npcs=(SceneNpc(600, 602, SPAWN, 1, 0),))
    contact = {"data_id": 602, "position": list(SPAWN), "radius": 1}
    first = dict(
        fixture.LAB_QUEST,
        scene_class=11,
        npc=contact,
        turn_in_npc=contact,
        silver=7,
        action={"item_operation": {"kind": "socket", "count": 1, "issue_at_accept": True}},
    )
    second = dict(first, mission_id=702, prerequisite_id=701, silver=11)
    third = dict(second, mission_id=703)
    serve = partial(
        case.serve, scene, quest=[first, second, third], bag=bag, starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS
    )

    @contextmanager
    def enter_lesson(web, game, role, native_gem):
        """Yield an acknowledged connection and its native reply collector.

        Args:
            web: Local web server issuing game credentials.
            game: Game listener receiving the lesson commands.
            role: Character selecting the training scene.
            native_gem: Expected weapon slot value on reconnect.

        Yields:
            The connection and its reply collector.
        """
        _, ticket = case.ticket(web, fixture.TEST_KEY)
        with case.connect(game, ticket) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert_game_config(case, client, {587: 0, 242: 1, 243: 15})
            first_slot = (1, integer(1, 0) + integer(2, native_gem))
            case.assertEqual(case.take(client, 10356, repeated=True)[0], first_slot)
            case.read_scene(client, role, 15, include_config=False)
            client.send(10276, integer(1, 1))
            replies = partial(practice.GlobalPracticeTest.replies, case, client)
            case.assertTrue(packets_for(replies(), 11606))
            yield client, replies

    with serve() as (web, game):
        role = game.create_role("local", "Socket Lessons", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with closing(web.connect()) as database, database:
            database.execute("UPDATE global_role_stats SET level = 15 WHERE character_id = ?", (role,))
        with enter_lesson(web, game, role, 2**64 - 1) as (client, replies):
            client.send(11257, integer(1, 702))
            case.assertEqual(packets_for(replies(), 10482)[0][2], 0)
            client.send(11257, integer(1, 701))
            issued = replies()
            stacks = {stack[1]: stack for row in packets_for(issued, 10408) if (stack := dict(scalar_fields(row[3])))}
            case.assertEqual({key: stack[4] for key, stack in stacks.items()}, {weapon: 1, gem: 1})
            order = integer(1, 1) + integer(2, 0) + integer(3, stacks[gem][2])
            client.send(10163, order)
            case.assertFalse(packets_for(replies(), 11732))
            client.send(11816, integer(1, stacks[weapon][2]))
            case.assertTrue(packets_for(replies(), 10408))
            client.send(10163, order)
            installed = replies()
            case.assertEqual(packets_for(installed, 11525), [{1: 701, 2: 0, 3: 0, 4: 1}])
            case.assertIn(118, [row.get(39) for row in packets_for(installed, 12432)])
            client.send(12895, integer(1, 701))
            case.assertEqual(packets_for(replies(), 12550), [{1: 701, 2: 1}])

    with serve() as (web, game):
        with enter_lesson(web, game, role, gem) as (client, replies):
            client.send(11257, integer(1, 702))
            accepted = replies()
            case.assertEqual(packets_for(accepted, 10482)[0][2], 1)
            case.assertFalse(packets_for(accepted, 10408))
            client.send(11257, integer(1, 703))
            case.assertEqual(packets_for(replies(), 10482)[0][2], 1)
            client.send(12895, integer(1, 702))
            case.assertEqual(packets_for(replies(), 12550), [{1: 702, 2: 0}])
            remove = integer(1, 2) + integer(2, 0) + integer(3, 2**64 - 1)
            with closing(web.connect()) as database, database:
                database.execute(
                    "CREATE TRIGGER keep_socket BEFORE DELETE ON lab_role_gem_slots BEGIN SELECT RAISE(IGNORE); END"
                )
            client.send(10163, remove)
            case.assertFalse(packets_for(replies(), 11732))
            with closing(web.connect()) as database, database:
                case.assertEqual(gem_sockets.role_gem(database, role), gem)
                case.assertFalse(load_bag(database, role))
                database.execute("DROP TRIGGER keep_socket")
            client.send(10163, remove)
            removed = replies()
            case.assertEqual(packets_for(removed, 11732), [{1: 2}])
            case.assertFalse(packets_for(removed, 11525))
            restored = dict(scalar_fields(packets_for(removed, 10408)[0][3]))
            case.assertEqual((restored[1], restored[4]), (gem, 1))
            order = integer(1, 1) + integer(2, 0) + integer(3, restored[2])
            with closing(web.connect()) as database, database:
                database.execute(
                    "CREATE TRIGGER block_credit BEFORE UPDATE ON global_missions BEGIN SELECT RAISE(IGNORE); END"
                )
            client.send(10163, order)
            case.assertFalse(packets_for(replies(), 11732))
            with closing(web.connect()) as database, database:
                case.assertIsNone(gem_sockets.role_gem(database, role))
                case.assertEqual([stack.quantity for stack in load_bag(database, role).values()], [1])
                case.assertEqual(missions.mission_stage(database, role, 702), missions.ACCEPTED)
                database.execute("DROP TRIGGER block_credit")
            client.send(10163, order)
            case.assertEqual(packets_for(replies(), 11525), [{1: 702, 2: 0, 3: 0, 4: 1}])
            client.send(12895, integer(1, 702))
            case.assertEqual(packets_for(replies(), 12550), [{1: 702, 2: 1}])
            client.send(12895, integer(1, 702))
            case.assertEqual(packets_for(replies(), 12550), [{1: 702, 2: 0}])
        with web.transaction() as database:
            case.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 18)
            case.assertEqual(missions.mission_stage(database, role, 703), missions.ACCEPTED)

"""Exercise native Fate operations with mounted quest rewards and real world settings."""

from functools import partial

import test_fate_quest_rewards as fixture
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import TEST_KEY, request

from pwm.db import roles
from pwm.game.global_inventory import load_bag


def test_fate_reward_presets(tmp_path):
    """Check level gates, material consumption and both presets over a restart.

    Args:
        tmp_path: Private directory for the disposable world database.
    """
    case = fixture.FateQuestRewardTest()
    serve = partial(serve_profile, load_profile(), tmp_path / "fate.sqlite3", {"local": TEST_KEY})

    def send(client, command, payload=b""):
        """Wait for every message preceding the loopback heartbeat."""
        client.send(command, payload)
        return case.replies(client)

    def select(client):
        """Enter the scene containing the reward contact."""
        case.take(client, 10003)
        packets = dict(send(client, 11271, integer(1, role)))
        assert dict(scalar_fields(packets[10954]))[1] == 11
        return send(client, 10276, integer(1, 1))

    def inventory(web):
        """Read only the awarded charm and upgrade material."""
        with web.transaction() as db:
            return {
                item.item_id: (item.guid, item.quantity)
                for item in load_bag(db, role).values()
                if item.item_id in (150000, 150220)
            }

    def strength(client):
        """Read displayed strength independently of the persistence layer."""
        body = dict(send(client, 12356))[10333]
        return dict(scalar_fields(dict(scalar_fields(body))[1]))[13]

    def preset(client, number):
        """Require the preset confirmation before checking derived attributes."""
        result = dict(send(client, 12723, integer(1, number)))
        assert dict(scalar_fields(result[10525]))[5] == number

    with serve() as (web, game):
        assert game.native_fate_operations and game.native_fate_deployments
        assert game.fate_min_level == 239 and game.fate_charms.slot_levels == {8: 259}
        scene = game.scenes[11]
        mission = game.missions[7115]
        role = game.create_role("local", "FateCheck", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=239)
            assert roles.update_role_position(
                db, "local", role, mission.turn_in_npc.area.position, scene, scene.ground_profile
            )
        token, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            select(client)
            objective = integer(1, 7115)
            assert 10482 in dict(send(client, 11257, objective))
            assert 10408 in dict(send(client, 12895, objective))
            items = inventory(web)
            guid, quantity = items[150000]
            dust, count = items[150220]
            assert (quantity, count) == (1, 6)
            send(client, 12895, objective)
            assert inventory(web) == items
            initial = strength(client)
            equip = integer(1, 0) + integer(2, guid)
            assert 10408 in dict(send(client, 10134, equip + integer(3, 0) + integer(4, -1)))
            assert strength(client) == initial + 8
            upgrade = integer(1, guid) + integer(2, dust) + integer(3, 3)
            assert 10408 in dict(send(client, 11331, upgrade))
            assert strength(client) == initial + 15
            assert 10408 not in dict(send(client, 11331, upgrade))
            assert inventory(web)[150220] == (dust, 3)
            path = f"/characters/{role}/fate-charms"
            assert (
                request(web.server_port, "POST", path, token, {"action": "deploy", "position": 1, "guid": 9201})[0]
                == 200
            )
            preset(client, 1)
            dependent = equip + integer(3, 1) + integer(4, -1)
            assert 10408 not in dict(send(client, 10134, dependent))
            assert strength(client) == initial
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=259)
        _, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            select(client)
            base = strength(client)
            assert 10408 in dict(send(client, 10134, dependent))
            assert strength(client) == base + 9

    with serve() as (web, game):
        _, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            packets = select(client)
            assert dict(scalar_fields(dict(packets)[10525]))[5] == 1
            rows = [dict(scalar_fields(dict(scalar_fields(body))[3])) for op, body in packets if op == 10408]
            (restored,) = [item for item in rows if item[2] == guid]
            assert (restored[6], restored[7], restored[14]) == (1, 101, 1)
            assert strength(client) == base + 9
            preset(client, 0)
            assert strength(client) == base + 15
            assert inventory(web) == {150000: (guid, 1), 150220: (dust, 3)}

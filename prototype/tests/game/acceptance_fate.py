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
    profile = load_profile()
    pack = 11 if profile[0].model.game.fate_pack else 0
    serve = partial(serve_profile, profile, tmp_path / "fate.sqlite3", {"local": TEST_KEY})

    def send(client, command, payload=b""):
        """Wait for every message preceding the loopback heartbeat."""
        client.send(command, payload)
        return case.replies(client)

    def select(client):
        """Enter the scene containing the reward contact."""
        case.take(client, 10003)
        packets = dict(send(client, 11271, integer(1, role)))
        assert dict(scalar_fields(packets[10954]))[1] == 11
        config = dict(scalar_fields(packets[12035]))
        assert (config[2135], config[2136], config.get(2137, 0)) == (1, 1, 0)
        return send(client, 10276, integer(1, 1))

    def item_updates(packets):
        """Read one correctly addressed row per charm and material.

        Args:
            packets: Native replies from a completed request.

        Returns:
            Selected item IDs to pairs of packet slot and item fields.
        """
        updates = {}
        for opcode, payload in packets:
            if opcode != 10408:
                continue
            row = dict(scalar_fields(payload))
            item = dict(scalar_fields(row[3]))
            if item[1] in (150000, 150220):
                assert row[1] == pack and item[1] not in updates
                updates[item[1]] = (row[2], item)
        return updates

    def deploy(web, client, token, companion):
        """Place the owned companion through the lab route and check its native snapshot.

        Args:
            web: Loopback API listener for the profile.
            client: Character receiving the updated roster.
            token: Local session belonging to the selected character's account.
            companion: Earned companion GUID, or None to clear its position.
        """
        path = f"/characters/{role}/fate-charms"
        assert (
            request(web.server_port, "POST", path, token, {"action": "deploy", "position": 1, "guid": companion})[0]
            == 200
        )
        formation = dict(scalar_fields(dict(case.replies(client))[10306]))
        empty = 2**64 - 1
        assert formation[1] == 0
        assert list(scalar_fields(formation[2])) == [(1, 0), (2, companion or empty), (2, empty), (2, empty)]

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
        assert not game.recharge_catalog and game.test_recharges is None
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
            assert dict(scalar_fields(dict(send(client, 10792))[10289])) == {1: 0}
            objective = integer(1, 7115)
            assert 10482 in dict(send(client, 11257, objective))
            awarded = item_updates(send(client, 12895, objective))
            items = inventory(web)
            guid, quantity = items[150000]
            dust, count = items[150220]
            assert (quantity, count) == (1, 6)
            charm_slot, charm_fields = awarded[150000]
            dust_slot, dust_fields = awarded[150220]
            assert (charm_fields[2], charm_fields[4], dust_fields[2], dust_fields[4]) == (guid, 1, dust, 6)
            send(client, 12895, objective)
            assert inventory(web) == items
            initial = strength(client)
            equip = integer(1, 0) + integer(2, guid)
            slot, selected = item_updates(send(client, 10134, equip + integer(3, 0) + integer(4, -1)))[150000]
            assert (slot, selected[2], selected[6]) == (charm_slot, guid, 1)
            assert strength(client) == initial + 8
            upgrade = integer(1, guid) + integer(2, dust) + integer(3, 3)
            upgraded = item_updates(send(client, 11331, upgrade))
            assert (upgraded[150000][0], upgraded[150000][1][14]) == (charm_slot, 1)
            assert (upgraded[150220][0], upgraded[150220][1][4]) == (dust_slot, 3)
            assert strength(client) == initial + 15
            assert 10408 not in dict(send(client, 11331, upgrade))
            assert inventory(web)[150220] == (dust, 3)
            deploy(web, client, token, 9201)
            preset(client, 1)
            dependent = equip + integer(3, 1) + integer(4, -1)
            assert 10408 not in dict(send(client, 10134, dependent))
            assert strength(client) == initial
            deploy(web, client, token, None)
        with web.transaction(write=True) as db:
            roles.save_stats(db, role, level=259)
        token, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            select(client)
            base = strength(client)
            assert 10408 not in dict(send(client, 10134, dependent))
            assert strength(client) == base
            deploy(web, client, token, 9201)
            slot, selected = item_updates(send(client, 10134, dependent))[150000]
            assert (slot, selected[2], selected[7]) == (charm_slot, guid, 101)
            assert strength(client) == base + 9

    with serve() as (web, game):
        _, ticket = case.ticket(web, TEST_KEY)
        with case.connect(game, ticket) as client:
            packets = select(client)
            assert dict(scalar_fields(dict(packets)[10525]))[5] == 1
            updated = item_updates(packets)
            slot, restored = updated[150000]
            assert (slot, restored[2], updated[150220][0]) == (charm_slot, guid, dust_slot)
            assert (restored[6], restored[7], restored[14]) == (1, 101, 1)
            assert strength(client) == base + 9
            preset(client, 0)
            assert strength(client) == base + 15
            assert inventory(web) == {150000: (guid, 1), 150220: (dust, 3)}

"""Earn the charm and upgrade materials through a quest before using them."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer, scalar_fields
from test_local_world import TEST_KEY, request

from pwm.config.models import Game, Settings
from pwm.game.global_eidolons import OPEN_SKILL_FIELD
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import item_message


class FateQuestRewardTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_fate_snapshot_on_reaching_minimum_level_without_reentry(self):
        """Announce the saved preset once when experience first unlocks Fate."""
        with self.serve(
            game_factory=partial(GlobalGameServer, fate_presets=True, fate_min_level=2),
            starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS,
            progression=fixture.EARLY_CONQUEST_PROGRESSION,
        ) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LevelCharm", profession=9)
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.assertNotIn(10525, dict(self.replies(client)))
                for amount, level, expected in ((143, 2, 1), (5, 3, 0)):
                    self.assertTrue(game.grant_experience("local", role, amount))
                    packets = self.replies(client)
                    self.assertEqual(dict(scalar_fields(dict(packets)[10716]))[20], level)
                    self.assertEqual(sum(cmd == 10525 for cmd, _ in packets), expected)

    def test_level_gate_restores_a_saved_charm_position_during_play(self):
        """Show the previously equipped charm when a new slot requirement is met."""
        charm, dust = 150000, 150220
        profile = {
            "slots": {"0": [charm]},
            "strength": 3,
            "native_wire": True,
            "resonance_strength": 5,
            "upgrade": {"item_id": dust, "quantity": 1, "strength": 7},
        }
        bag = {
            "slots": 2,
            "items": {str(charm): {"max_stack": 1, "bound": True}, str(dust): {"max_stack": 1, "bound": True}},
        }
        serve = partial(
            self.serve,
            bag=bag,
            starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS,
            progression=fixture.EARLY_CONQUEST_PROGRESSION,
        )
        factory = partial(GlobalGameServer, fate_presets=True)
        config = {587: 0, 2135: 1}
        with serve(game_factory=partial(factory, fate_charms=profile)) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SavedCharm", profession=9)
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                self.replies(client)
                self.assertTrue(game.grant_item("local", role, charm, 1))
                guid = dict(scalar_fields(self.take(client, 10408)[3]))[2]
                change = {"action": "equip", "slot": 0, "preset": 0, "guid": guid}
                path = f"/characters/{role}/fate-charms"
                self.assertEqual(request(web.server_port, "POST", path, token, change)[0], 200)

        gated = profile | {"slot_levels": {"0": 2}}
        with serve(game_factory=partial(factory, fate_charms=gated)) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                for amount, expected in ((0, [0]), (143, [1]), (5, [])):
                    if amount:
                        self.assertTrue(game.grant_experience("local", role, amount))
                    items = [
                        dict(scalar_fields(dict(scalar_fields(body))[3]))
                        for cmd, body in self.replies(client)
                        if cmd == 10408
                    ]
                    self.assertEqual([item[6] for item in items if item[2] == guid], expected)

    def test_quest_items_are_usable_for_one_upgrade_and_resonance_after_relogin(self):
        charm, dust, mission = 71001, 71002, 7103
        profile = {
            "slots": {"1": [charm], "2": [charm]},
            "strength": 3,
            "resonance_strength": 5,
            "slot_missions": {"2": mission},
            "upgrade": {"item_id": dust, "quantity": 2, "strength": 7},
        }
        bag = {
            "slots": 3,
            "items": {str(charm): {"max_stack": 1, "bound": True}, str(dust): {"max_stack": 2, "bound": True}},
        }
        quest = {
            "mission_id": mission,
            "scene_class": 11,
            "npc": {"data_id": 71004, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": charm, "quantity": 2}, {"item_id": dust, "quantity": 2}],
        }
        factory = partial(GlobalGameServer, fate_presets=True, fate_charms=profile)
        serve = partial(
            self.serve, game_factory=factory, quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS
        )
        with self.assertRaises(ValueError), self.serve(game_factory=factory, bag=bag):
            self.fail("A dependent slot needs an available mission")
        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "QuestCharm")
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(11257, integer(1, mission))
                self.assertIn(10482, dict(self.replies(client)))
                client.send(12895, integer(1, mission))
                rewards = self.replies(client)
                items = [
                    dict(scalar_fields(dict(scalar_fields(payload))[3]))
                    for message, payload in rewards
                    if message == 10408
                ]
                self.assertCountEqual([(item[1], item[4]) for item in items], [(charm, 1), (charm, 1), (dust, 2)])
                first, second = [item[2] for item in items if item[1] == charm]
                self.assertNotEqual(first, second)
                client.send(12895, integer(1, mission))
                self.assertNotIn(10408, dict(self.replies(client)))
                path = f"/characters/{role}/fate-charms"
                for slot, guid in enumerate((first, second), 1):
                    change = {"action": "equip", "slot": slot, "preset": 0, "guid": guid}
                    self.assertEqual(request(web.server_port, "POST", path, token, change)[0], 200)
                upgrade = {"action": "upgrade", "guid": first}
                self.assertEqual(request(web.server_port, "POST", path, token, upgrade)[0], 200)
                (dust_slot,) = [
                    dict(scalar_fields(body))[2]
                    for message, body in rewards
                    if message == 10408 and dict(scalar_fields(dict(scalar_fields(body))[3]))[1] == dust
                ]
                self.assertEqual(
                    [body for message, body in self.replies(client) if message == 10408],
                    [item_message(dust_slot, None)],
                )
                self.assertEqual(request(web.server_port, "POST", path, token, upgrade | {"guid": second})[0], 409)
                self.assertNotIn(10408, dict(self.replies(client)))
        with serve() as (web, game):
            token, _ = self.ticket(web, TEST_KEY)
            self.assertEqual(
                request(web.server_port, "GET", path, token),
                (
                    200,
                    {
                        "preset": 0,
                        "slots": {"1": first, "2": second},
                        "upgraded": [first],
                        "strength_bonus": 18,
                    },
                ),
            )
            self.assertEqual(game.role_with_display_stats(game.role("local", role))["strength"], 25)

    def test_native_fate_item_fields_survive_reentry_and_clear_replaced_slot(self):
        """Project every saved preset and the item rank onto ordinary bag updates."""
        charm, dust = 150000, 150220
        profile = {
            "slots": {"0": [charm]},
            "strength": 3,
            "resonance_strength": 5,
            "native_wire": True,
            "upgrade": {"item_id": dust, "quantity": 3, "strength": 7},
        }
        bag = {
            "slots": 4,
            "items": {str(charm): {"max_stack": 1, "bound": True}, str(dust): {"max_stack": 99, "bound": True}},
        }
        factory = partial(GlobalGameServer, fate_presets=True, fate_charms=profile)
        serve = partial(self.serve, game_factory=factory, bag=bag, starting_stats=fixture.LAB_STARTING_STATS)

        def charm_updates(packets):
            """Decode the item data indexed by the GUID sent to the client."""
            projected = {}
            for message, payload in packets:
                if message == 10408:
                    item = dict(scalar_fields(dict(scalar_fields(payload))[3]))
                    if item[1] == charm:
                        projected[item[2]] = tuple(item[field] for field in (6, 7, 8, 14))
            return projected

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "NativeCharm")
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                path = f"/characters/{role}/fate-charms"
                for item, amount in ((charm, 1), (charm, 1), (dust, 3)):
                    self.assertTrue(game.grant_item("local", role, item, amount))
                first, second = sorted(charm_updates(self.replies(client)))

                def equip(guid, preset):
                    """Equip one instance through the authored operation."""
                    change = {"action": "equip", "slot": 0, "preset": preset, "guid": guid}
                    self.assertEqual(request(web.server_port, "POST", path, token, change)[0], 200)

                equip(first, 0)
                self.assertEqual(charm_updates(self.replies(client)), {first: (1, 0, 0, 0)})
                client.send(12723, integer(1, 1))
                self.take(client, 10525)
                equip(first, 1)
                self.assertEqual(charm_updates(self.replies(client)), {first: (1, 1, 0, 0)})
                upgrade = {"action": "upgrade", "guid": first}
                self.assertEqual(request(web.server_port, "POST", path, token, upgrade)[0], 200)
                self.assertEqual(charm_updates(self.replies(client)), {first: (1, 1, 0, 1)})
                equip(second, 1)
                self.assertEqual(charm_updates(self.replies(client)), {first: (1, 0, 0, 1), second: (0, 1, 0, 0)})

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(charm_updates(self.replies(client)), {first: (1, 0, 0, 1), second: (0, 1, 0, 0)})

    def test_native_fate_actions_require_level_and_spend_the_selected_material_stack(self):
        """Apply client operations only when the role, slot and exact material match."""
        self.check_companion_preset(preset=0, rate=80, expected_strength=19, fate_pack=11)

    def test_second_preset_restores_companion_charm_at_displayed_rate(self):
        """Compare the second preset with an empty chart after restarting the world."""
        self.check_companion_preset(preset=1, rate=60, expected_strength=16, fate_pack=0)

    def check_companion_preset(self, *, preset, rate, expected_strength, fate_pack):
        """Exercise native operations with or without the dedicated client pack.

        Args:
            preset: Active preset to populate with the upgraded item.
            rate: Percentage of the companion group's bonus applied to the role.
            expected_strength: Strength with the upgraded charm and the companion.
            fate_pack: Expected packet destination for both native Fate items.
        """
        charm, dust, filler, mission, companion = 150000, 150220, 6000, 7115, 9201
        profile = {
            "slots": {"0": [charm], "8": [charm]},
            "strength": 3,
            "resonance_strength": 5,
            "native_wire": True,
            "slot_companions": {"8": 1},
            "companion_rates": {str(companion): rate},
            "upgrade": {"item_id": dust, "quantity": 3, "strength": 7},
        }
        bag = {
            "slots": 4,
            "items": {
                str(charm): {"max_stack": 1, "bound": True},
                str(dust): {"max_stack": 3, "bound": True},
                str(filler): {"max_stack": 3, "bound": True},
            },
        }
        quest = {
            "mission_id": mission,
            "scene_class": 11,
            "npc": {"data_id": 7116, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": charm, "quantity": 1}, {"item_id": dust, "quantity": 6}],
        }
        factory = partial(
            GlobalGameServer,
            fate_presets=True,
            fate_min_level=239,
            fate_charms=profile,
            eidolon_missions={str(companion): {"mission_id": mission, "data_id": 23}},
        )

        def formation_slots(payload):
            """Read the three positional GUIDs without collapsing their repeated wire field."""
            outer = dict(scalar_fields(payload))
            self.assertEqual(outer[1], 0)
            fields = list(scalar_fields(outer[2]))
            self.assertEqual(fields[0], (1, 0))
            return [value for field, value in fields if field == 2]

        def slot_updates(packets):
            """Read slot updates and require each item to stay in its expected pack.

            Args:
                packets: Native replies from the completed game operation.

            Returns:
                Decoded item fields keyed by physical slot.
            """
            changed = {}
            for opcode, body in packets:
                if opcode != 10408:
                    continue
                pack = dict(scalar_fields(body))
                item = dict(scalar_fields(pack[3]))
                self.assertEqual(pack[1], 0 if item[1] == filler else fate_pack)
                self.assertNotIn(pack[2], changed)
                changed[pack[2]] = item
            return changed

        serve = partial(
            self.serve,
            game_factory=factory,
            quest=quest,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
            settings=Settings(game=Game(fate_pack=fate_pack == 11)),
        )
        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "NativeFateAction")
                self.read_scene(client, role, config={587: 0, OPEN_SKILL_FIELD: 1, 2135: 1, 2136: 1})
                client.send(10276, integer(1, 1))
                self.assertNotIn(10306, dict(self.replies(client)))
                client.send(11257, integer(1, mission))
                self.assertIn(10482, dict(self.replies(client)))
                client.send(12895, integer(1, mission))
                granted = slot_updates(self.replies(client))
                self.assertEqual([(item[1], item[4]) for item in granted.values()], [(charm, 1), (dust, 3), (dust, 3)])
                with closing(web.connect()) as database:
                    rows = database.execute(
                        "SELECT slot, guid FROM global_bag WHERE character_id = ? ORDER BY slot", (role,)
                    ).fetchall()
                (_, guid), (left, first), (right, second) = rows

                def operation(kind, item, slot, group=0):
                    """Build the client request for the named group."""
                    return integer(1, kind) + integer(2, item) + integer(3, group) + integer(4, slot)

                def changed():
                    """Read the slot changes already sent for this request."""
                    return slot_updates(self.replies(client))

                client.send(10134, operation(0, guid, -1))
                self.assertEqual(changed(), {})
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level = 239 WHERE character_id = ?", (role,))
                client.send(12723, integer(1, preset))
                self.assertEqual(self.take(client, 10525)[5], preset)
                client.send(10134, operation(0, guid, -1))
                self.assertEqual(changed()[0][6 + preset], 1)
                for unsupported in (operation(1, first, 0), operation(2, guid, 0)):
                    client.send(10134, unsupported)
                    self.assertEqual(changed(), {})

                target = integer(1, guid)
                client.send(11331, target + integer(2, second) + integer(2, second) + integer(3, 1) + integer(3, 2))
                self.assertEqual(changed(), {})
                client.send(11331, target + integer(2, first) + integer(2, guid) + integer(3, 2) + integer(3, 1))
                self.assertEqual(changed(), {})
                upgrade = target + integer(2, second) + integer(3, 3)
                client.send(11331, upgrade)
                updates = changed()
                self.assertEqual(updates[0][14], 1)
                self.assertEqual(updates[right][4], 0)
                self.assertNotIn(left, updates)
                client.send(11331, upgrade)
                self.assertEqual(changed(), {})
                self.assertTrue(game.grant_item("local", role, filler, 1))
                self.assertEqual(changed()[right][1], filler)

                client.send(10134, operation(1, guid, 0))
                self.assertEqual(changed()[0][6 + preset], 0)
                path = f"/characters/{role}/fate-charms"
                self.assertEqual(request(web.server_port, "GET", path, token)[1]["slots"], {})
                with closing(web.connect()) as database:
                    saved = database.execute(
                        "SELECT guid, quantity FROM global_bag WHERE character_id = ? AND item_id = ?", (role, dust)
                    )
                    self.assertEqual([tuple(row) for row in saved], [(first, 3)])

                deploy = {"action": "deploy", "position": 1, "guid": companion}
                self.assertEqual(request(web.server_port, "POST", path, token, deploy)[0], 200)
                empty = 2**64 - 1
                self.assertEqual(formation_slots(self.take_body(client, 10306)), [companion, empty, empty])
                companion_slot = operation(0, guid, -1, group=1)
                client.send(10134, companion_slot)
                self.assertEqual(changed(), {})
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level = 259 WHERE character_id = ?", (role,))
                client.send(10134, companion_slot)
                self.assertEqual(changed()[0][6 + preset], 101)
                client.send(12356)
                stats = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual(stats[13], expected_strength)

        with serve() as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=259, config={587: 0, OPEN_SKILL_FIELD: 1, 2135: 1, 2136: 1})
                client.send(10276, integer(1, 1))
                packets = self.replies(client)
                codes = [opcode for opcode, _ in packets]
                self.assertLess(codes.index(11652), codes.index(10306))
                self.assertEqual(formation_slots(dict(packets)[10306]), [companion, empty, empty])
                self.assertEqual(dict(scalar_fields(dict(packets)[10525]))[5], preset)
                items = slot_updates(packets)
                self.assertEqual(set(items), {0, left, right})
                self.assertEqual((items[left][2], items[left][4]), (first, 3))
                self.assertEqual(items[right][1], filler)
                restored = items[0]
                self.assertEqual(restored[2], guid)
                self.assertEqual([restored[k] for k in (6, 7, 8)], [101 if k == preset else 0 for k in range(3)])
                self.assertEqual(restored[14], 1)
                for choice, strength in ((1 - preset, 7), (preset, expected_strength)):
                    client.send(12723, integer(1, choice))
                    self.assertEqual(self.take(client, 10525)[5], choice)
                    client.send(12356)
                    self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[13], strength)
                self.assertEqual(request(web.server_port, "POST", path, token, deploy | {"guid": None})[0], 200)
                self.assertEqual(formation_slots(self.take_body(client, 10306)), [empty, empty, empty])
                self.assertEqual(changed()[0][6 + preset], 0)
                client.send(10562, integer(1, 0) + integer(2, 1) + integer(4, 0))
                sorted_slots = []
                for opcode, payload in self.replies(client):
                    if opcode == 10408:
                        pack = dict(scalar_fields(payload))
                        item = dict(scalar_fields(pack[3]))
                        sorted_slots.append((pack[1], pack[2], item[1]))
                expected = [(0, 0, filler), (fate_pack, 1, charm), (fate_pack, 2, dust)]
                if fate_pack:
                    expected.insert(0, (fate_pack, 0, empty))
                    expected.insert(3, (0, 2, empty))
                self.assertEqual(sorted_slots, expected)

    def test_turning_in_gate_mission_reactivates_saved_active_charm(self):
        """Restore a gated item's bonus on the next Stats query and after restart."""
        self.check_gate_mission_reactivation(native=False)

    def test_native_fate_resonance_requires_eligible_items_in_the_same_preset(self):
        """Count the configured two-piece resonance only in the eligible active group."""
        lower_color, first, second, dust = 150000, 150040, 150041, 150220
        profile = {
            "slots": {str(slot): [lower_color, first, second] for slot in (0, 1)},
            "strength": 3,
            "resonance_strength": 5,
            "resonance_items": [first, second],
            "native_wire": True,
            "upgrade": {"item_id": dust, "quantity": 3, "strength": 7},
        }
        bag = {
            "slots": 4,
            "items": {str(item): {"max_stack": 1, "bound": True} for item in (lower_color, first, second, dust)},
        }
        factory = partial(GlobalGameServer, fate_presets=True, fate_min_level=239, fate_charms=profile)
        serve = partial(
            self.serve,
            game_factory=factory,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
            settings=Settings(game=Game(fate_pack=True)),
        )

        def verify_strength(client, expected):
            """Read the authoritative Strength displayed for the active scheme.

            Args:
                client: Loopback client for the selected character.
                expected: Strength expected from its current chart.
            """
            client.send(12356)
            self.assertEqual(dict(scalar_fields(self.take(client, 10333)[1]))[13], expected)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "ColorResonance")
                config = self.take(client, 12035)
                self.assertEqual((config[2135], config[2136]), (1, 1))
                self.read_scene(client, role, include_config=False)
                client.send(10276, integer(1, 1))
                self.replies(client)
                for item in (lower_color, first, second):
                    self.assertTrue(game.grant_item("local", role, item, 1))
                owned = {}
                for number, body in self.replies(client):
                    if number == 10408:
                        fields = dict(scalar_fields(body))
                        row = dict(scalar_fields(fields[3]))
                        self.assertEqual((fields[1], row[14]), (11, 0))
                        owned[row[1]] = row[2]

                def change(item, slot, *, operation=0):
                    """Submit an equip or remove action in the ordinary group.

                    Args:
                        item: Catalog ID of the owned test charm.
                        slot: Zero-based position in the ordinary group.
                        operation: Native equip or remove selector.

                    Returns:
                        Game replies keyed by command.
                    """
                    client.send(
                        10134, integer(1, operation) + integer(2, owned[item]) + integer(3, 0) + integer(4, slot)
                    )
                    return dict(self.replies(client))

                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level = 238 WHERE character_id = ?", (role,))
                self.assertNotIn(10408, change(second, 0))
                verify_strength(client, 7)
                with closing(web.connect()) as database, database:
                    database.execute("UPDATE global_role_stats SET level = 239 WHERE character_id = ?", (role,))
                self.assertIn(10408, change(second, 0))
                verify_strength(client, 10)
                self.assertIn(10408, change(lower_color, 1))
                verify_strength(client, 13)
                self.assertIn(10408, change(lower_color, 1, operation=1))
                self.assertIn(10408, change(first, 1))
                verify_strength(client, 18)
                client.send(12723, integer(1, 1))
                self.assertEqual(self.take(client, 10525)[5], 1)
                self.assertIn(10408, change(second, 0))
                verify_strength(client, 10)
                client.send(12723, integer(1, 0))
                self.assertEqual(self.take(client, 10525)[5], 0)
                verify_strength(client, 18)

        with serve() as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=239, config={587: 0, 2135: 1, 2136: 1, 2140: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                verify_strength(client, 18)

    def test_turning_in_gate_mission_refreshes_native_charm_position(self):
        """Publish the restored item position at turn-in without requiring relogin."""
        self.check_gate_mission_reactivation(native=True)

    def check_gate_mission_reactivation(self, *, native):
        """Restore a saved selection when the role earns the missing requirement.

        Args:
            native: Whether to verify the native item position on the live connection.
        """
        charm, dust, mission = 71011, 71012, 7113
        unrestricted = {
            "slots": {"1": [charm], "2": [charm]},
            "strength": 3,
            "native_wire": native,
            "resonance_strength": 5,
            "upgrade": {"item_id": dust, "quantity": 1, "strength": 7},
        }
        gated = unrestricted | {"slot_missions": {"2": mission}}
        bag = {
            "slots": 3,
            "items": {str(charm): {"max_stack": 1, "bound": True}, str(dust): {"max_stack": 1, "bound": True}},
        }
        quest = {
            "mission_id": mission,
            "scene_class": 11,
            "npc": {"data_id": 7114, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": dust, "quantity": 1}],
        }
        serve = partial(self.serve, quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS)

        def verify_view(client, expected_strength):
            client.send(12356)
            view = dict(scalar_fields(self.take(client, 10333)[1]))
            self.assertEqual(view[13], expected_strength)

        def updated_items(packets):
            """Read item records in the exact order published by the server."""
            return [dict(scalar_fields(dict(scalar_fields(body))[3])) for command, body in packets if command == 10408]

        def positions(packets):
            """Read the three Fate positions of the saved charm's GUID."""
            return [tuple(item[k] for k in (6, 7, 8)) for item in updated_items(packets) if item[2] == guid]

        options = {"fate_presets": True}
        config = {587: 0, 2135: 1}
        if native:
            options["fate_min_level"] = 239
            config[2136] = 1
        with serve(game_factory=partial(GlobalGameServer, fate_charms=unrestricted, **options)) as (web, game):
            token, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "SavedGateCharm")
                self.read_scene(client, role, config=config)
                client.send(10276, integer(1, 1))
                self.replies(client)
                if native:
                    with closing(web.connect()) as database, database:
                        database.execute("UPDATE global_role_stats SET level = 239 WHERE character_id = ?", (role,))
                self.assertTrue(game.grant_item("local", role, charm, 2))
                with closing(web.connect()) as database:
                    (guid,) = database.execute(
                        "SELECT guid FROM global_bag WHERE character_id = ? AND item_id = ? ORDER BY slot",
                        (role, charm),
                    ).fetchone()
                path = f"/characters/{role}/fate-charms"
                self.assertEqual(
                    request(
                        web.server_port,
                        "POST",
                        path,
                        token,
                        {
                            "action": "equip",
                            "slot": 2,
                            "preset": 0,
                            "guid": guid,
                        },
                    )[0],
                    200,
                )
                self.assertEqual(request(web.server_port, "GET", path, token)[1]["strength_bonus"], 3)

        factory = partial(GlobalGameServer, fate_charms=gated, **options)
        for restored in (False, True):
            with serve(game_factory=factory) as (web, game):
                token, ticket = self.ticket(web, TEST_KEY)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    self.read_scene(client, role, level=239 if native else 1, config=config)
                    client.send(10276, integer(1, 1))
                    frames = self.replies(client)
                    if native:
                        self.assertEqual(positions(frames), [(3 if restored else 0, 0, 0)])
                    if not restored:
                        self.assertEqual(
                            request(web.server_port, "GET", path, token)[1],
                            {
                                "preset": 0,
                                "slots": {},
                                "upgraded": [],
                                "strength_bonus": 0,
                            },
                        )
                        verify_view(client, 7)
                        client.send(12895, integer(1, mission))
                        refused = self.replies(client)
                        self.assertEqual(dict(scalar_fields(dict(refused)[12550])), {1: mission, 2: 0})
                        self.assertEqual(updated_items(refused), [])
                        client.send(11257, integer(1, mission))
                        self.assertIn(10482, dict(self.replies(client)))
                        client.send(12895, integer(1, mission))
                        frames = self.replies(client)
                        self.assertEqual(dict(scalar_fields(dict(frames)[12550])), {1: mission, 2: 1})
                    verify_view(client, 10)
                    self.assertEqual(
                        request(web.server_port, "GET", path, token)[1],
                        {
                            "preset": 0,
                            "slots": {"2": guid},
                            "upgraded": [],
                            "strength_bonus": 3,
                        },
                    )
                    if not restored:
                        if native:
                            self.assertEqual(positions(frames), [(3, 0, 0)])
                        self.assertCountEqual(
                            [item[1] for item in updated_items(frames)], [charm, dust] if native else [dust]
                        )
                        client.send(12895, integer(1, mission))
                        repeated = self.replies(client)
                        self.assertEqual(dict(scalar_fields(dict(repeated)[12550])), {1: mission, 2: 0})
                        self.assertEqual(updated_items(repeated), [])

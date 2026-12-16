"""Verify independent authored loot rolls and an empty outcome over TCP."""

import json
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import call, patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from prepare_loot import generate

from pwm.config.documents import ConfigFiles
from pwm.game.global_combat import VictoryDropPool, parse_combat
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.protocol.global_wire import integer, scalar_fields


class VictoryDropPoolTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_toml_drop_uses_npc_data_id_and_combines_successful_rolls(self):
        """Apply one rule to shared opponents without replacing an authored drop."""
        scene = Scene(9370, (0, 0, 0), npcs=(SceneNpc(9371, 9381, (1, 0, 0), 1, 2),))
        target = {"scene_class": 9370, "server_id": 9371, "hp": 1, "shared_respawn_ms": 60_000}
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 9374, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [target],
        }
        path = self.directory / "drops.toml"
        path.write_text("[loot.9381]\nrolls=2\nitems = [{id=9375,quantity=2},{id=9375,quantity=1,chance=0.25}]")
        settings = ConfigFiles.load([path]).model
        with self.assertRaisesRegex(ValueError, "only one victory drop"):
            conflicting = dict(target, victory_drop={"item_id": 9375, "quantity": 1})
            parse_combat(dict(combat, targets=[conflicting]), {9370: scene}, {}, loot=settings.loot)
        with self.assertRaisesRegex(ValueError, "19381"):
            parse_combat(combat, {9370: scene}, {}, loot={9381: settings.loot[9381], 19381: settings.loot[9381]})

        def factory(web, *args, **kwargs):
            web.settings = settings
            return GlobalGameServer(web, *args, scene_players=True, **kwargs)

        with (
            self.serve(
                scene,
                combat=combat,
                bag=BagProfile(2, {9375: BagItem(10, False, pickup_bound=True)}),
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=factory,
            ) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "TomlDrop")
            self.read_scene(client, role, class_id=9370)
            client.send(10276, integer(1, 1))
            self.replies(client)
            with patch("pwm.game.global_combat.random", side_effect=[0.2, 0.3]) as draw:
                client.send(12890, integer(1, 9374) + integer(2, 9371))
                drops = [dict(scalar_fields(body)) for opcode, body in self.replies(client) if opcode == 11292]
                self.assertEqual(draw.call_count, 2)
            self.assertCountEqual([(drop[2], drop[3], drop[8]) for drop in drops], [(role, 9375, 3), (role, 9375, 2)])

    def test_independent_victory_rolls_create_distinct_loot_objects_once(self):
        """Keep repeated item rolls separate and persist them across restart."""
        scene_id, first, second, third, skill, ore, fiber = range(9370, 9377)
        actors = first, second, third
        scene = Scene(scene_id, (0, 0, 0), npcs=tuple(SceneNpc(actor, actor + 10, (1, 0, 0), 1, 2) for actor in actors))
        shared_pool = {
            "entries": [{"item_id": ore, "quantity": 2, "weight": 2}, {"item_id": fiber, "quantity": 1, "weight": 3}],
            "no_drop_weight": 5,
            "rolls": 3,
        }
        smaller_pool = {"entries": [{"item_id": fiber, "quantity": 2, "weight": 1}], "no_drop_weight": 2}
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [
                {
                    "scene_class": scene_id,
                    "server_id": actor,
                    "hp": 1,
                    "experience": 2,
                    "shared_respawn_ms": 60_000,
                    ("victory_drop_pool_id" if index < 2 else "victory_drop_pool"): 65001
                    if index < 2
                    else smaller_pool,
                }
                for index, actor in enumerate(actors)
            ],
            "victory_drop_pools": {"65001": shared_pool},
        }
        bag = BagProfile(2, {ore: BagItem(10, False, pickup_bound=True), fiber: BagItem(10, False, pickup_bound=False)})
        serve = partial(
            self.serve,
            scene,
            combat=combat,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        )
        now = 100

        def drops(packets):
            return [dict(scalar_fields(body)) for opcode, body in packets if opcode == 11292]

        def attack(client, actor):
            client.send(12890, integer(1, skill) + integer(2, actor))
            return self.replies(client)

        with self.assertRaisesRegex(ValueError, "pickup-enabled bag item"):
            with serve(bag=BagProfile(2, {ore: bag.items[ore]})):
                self.fail("The pool accepted a reward outside the bag profile")

        with serve() as (web, game):
            with (
                patch("pwm.api.local_world.time", lambda: now),
                patch("pwm.game.global_game.time_ns", lambda: now * 1_000_000_000),
                patch("pwm.game.global_combat.randrange", side_effect=[0, 5, 1, 5, 8, 9, 0]) as draw,
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                self.take(client, 10003)
                role = self.create(client, "PoolRoute")
                self.read_scene(client, role, class_id=scene_id)
                client.send(10276, integer(1, 1))
                view = self.replies(client)
                visible = [
                    dict(scalar_fields(dict(scalar_fields(body))[1]))[1] for opcode, body in view if opcode == 10870
                ]
                self.assertCountEqual(visible, actors)
                self.assertEqual(drops(view), [])
                won_drops = []
                for actor, expected in zip(actors, ([(ore, 2), (ore, 2)], [], [(fiber, 2)]), strict=True):
                    result = attack(client, actor)
                    self.assertEqual(dict(scalar_fields(dict(result)[11468])), {1: 2})
                    found = drops(result)
                    self.assertEqual([(drop[3], drop[8]) for drop in found], expected)
                    self.assertTrue(all(drop[2] == role for drop in found))
                    won_drops.extend(found)
                    now += 1
                self.assertEqual(draw.call_args_list, [call(10)] * 6 + [call(3)])
                self.assertEqual(len({drop[1] for drop in won_drops}), 3)

        with (
            patch("pwm.api.local_world.time", lambda: now),
            serve() as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            patch("pwm.game.global_combat.randrange") as draw,
        ):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, class_id=scene_id)
            client.send(10276, integer(1, 1))
            restored = self.replies(client)
            self.assertCountEqual(drops(restored), won_drops)
            self.assertNotIn(10870, dict(restored))
            self.assertIn(6, [dict(scalar_fields(body)).get(9) for opcode, body in restored if opcode == 12432])
            for actor in actors:
                self.assertNotIn(10639, dict(attack(client, actor)))
            draw.assert_not_called()
            for drop, bound, quantity in zip(won_drops, (1, 1, 0), (2, 4, 2), strict=True):
                client.send(10483, integer(1, drop[1]))
                picked = dict(self.replies(client))
                self.assertEqual(dict(scalar_fields(picked[12749])), {1: drop[1], 2: 0})
                item = dict(scalar_fields(dict(scalar_fields(picked[10408]))[3]))
                self.assertEqual((item[1], item[3], item[4]), (drop[3], bound, quantity))
                client.send(10483, integer(1, drop[1]))
                repeated = dict(self.replies(client))
                self.assertEqual(dict(scalar_fields(repeated[12749])), {1: drop[1], 2: 1})
                self.assertNotIn(10408, repeated)

    def test_pool_configuration_checks_weights_entries_and_shared_target(self):
        scene = Scene(9370, (0, 0, 0), npcs=(SceneNpc(9371, 9381, (1, 0, 0), 1, 2),))
        drops = {"entries": [{"item_id": 9375, "quantity": 2, "weight": 1}]}
        target = {"scene_class": scene.class_id, "server_id": 9371, "hp": 1, "shared_respawn_ms": 60000}
        profile = {
            "attacks": [
                {"profession": 1, "skill_id": 9374, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ]
        }
        invalid = (
            target | {"victory_drop_pool": drops | {"entries": []}},
            target | {"victory_drop_pool": drops | {"no_drop_weight": -1}},
            target | {"victory_drop_pool": {"entries": [drops["entries"][0] | {"weight": True}]}},
            target | {"victory_drop_pool": drops, "victory_drop": {"item_id": 9375, "quantity": 1}},
            {
                key: value
                for key, value in (target | {"victory_drop_pool": drops}).items()
                if key != "shared_respawn_ms"
            },
            target | {"victory_drop_pool_id": True},
            target | {"victory_drop_pool_id": "65001"},
            target | {"victory_drop_pool_id": 65001, "victory_drop": {"item_id": 9375, "quantity": 1}},
            target | {"victory_drop_pool_id": 65001, "victory_drop_pool": drops},
        )
        for invalid_target in invalid:
            with self.subTest(target=invalid_target), self.assertRaises(ValueError):
                candidate = profile | {"targets": [invalid_target]}
                if "victory_drop_pool_id" in invalid_target:
                    candidate["victory_drop_pools"] = {"65001": drops}
                parse_combat(candidate, {scene.class_id: scene}, {})
        for invalid_catalog in ({"065001": drops}, {"65001": drops | {"entries": []}}, []):
            with self.subTest(catalog=invalid_catalog), self.assertRaises(ValueError):
                parse_combat(
                    profile
                    | {"targets": [target | {"victory_drop_pool_id": 65001}], "victory_drop_pools": invalid_catalog},
                    {scene.class_id: scene},
                    {},
                )
        with self.assertRaisesRegex(ValueError, "unknown victory drop pool"):
            parse_combat(profile | {"targets": [target | {"victory_drop_pool_id": 65001}]}, {scene.class_id: scene}, {})
        _, targets, _ = parse_combat(
            profile | {"targets": [target | {"victory_drop_pool": drops}]}, {scene.class_id: scene}, {}
        )
        with patch("pwm.game.global_combat.randrange", return_value=0) as draw:
            (reward,) = targets[scene.class_id, 9371].draw_victory_drops()
        self.assertEqual((reward.item_id, reward.quantity), (9375, 2))
        draw.assert_called_once_with(1)
        _, targets, _ = parse_combat(
            profile | {"targets": [target | {"victory_drop_pool_id": 65001}], "victory_drop_pools": {"65001": drops}},
            {scene.class_id: scene},
            {},
        )
        with patch("pwm.game.global_combat.randrange", return_value=0) as draw:
            (reward,) = targets[scene.class_id, 9371].draw_victory_drops()
        self.assertEqual((reward.item_id, reward.quantity), (9375, 2))
        draw.assert_called_once_with(1)

    def test_pool_roll_count_accepts_only_integers_in_range(self):
        """Accept both boundaries and reject out-of-range or non-integer counts."""
        profile = {"entries": [{"item_id": 9375, "quantity": 2, "weight": 1}]}
        for rolls in (0, -1, 101, True, False, 2.0, "2", None):
            with self.subTest(rolls=rolls), self.assertRaisesRegex(ValueError, "roll"):
                VictoryDropPool.parse(profile | {"rolls": rolls})
        for rolls in (1, 100):
            with self.subTest(rolls=rolls):
                self.assertEqual(VictoryDropPool.parse(profile | {"rolls": rolls}).rolls, rolls)
        self.assertEqual(VictoryDropPool.parse(profile).rolls, 1)

    def test_stack_counts_and_first_roll_only_rewards(self):
        profile = {
            "rolls": 2,
            "count_weights": [1, 2, 1, 1],
            "entries": [
                {"item_id": 6000, "quantity": 2, "weight": 4},
                {"item_id": 2000, "quantity": 1, "weight": 1, "first_roll_only": True},
            ],
        }
        pool = VictoryDropPool.parse(profile)
        with patch("pwm.game.global_combat.randrange", side_effect=[3, 4, 0, 4, 4, 0, 4]) as draw:
            self.assertEqual([(d.item_id, d.quantity) for d in pool.draw()], [(2000, 1), (6000, 2), (6000, 2)])
            self.assertEqual(draw.call_count, 7)
        with patch("pwm.game.global_combat.randrange", side_effect=[0, 1, 4]):
            self.assertEqual(list(pool.draw()), [])
        for invalid in ([1, 0, 0, 0], [1, 2, -1, 0], [1, True, 0, 0], [0, 1], None):
            with self.subTest(weights=invalid), self.assertRaises(ValueError):
                VictoryDropPool.parse(profile | {"count_weights": invalid})
        with self.assertRaises(ValueError):
            VictoryDropPool.parse(profile | {"no_drop_weight": 1})
        with self.assertRaises(ValueError):
            VictoryDropPool.parse(profile | {"entries": [profile["entries"][0] | {"first_roll_only": 1}]})

    def test_generated_pool_22000_has_empty_single_and_double_outcomes(self):
        scene_id, skill = 592, 9374
        actors = (6667, 6671, 6672)
        scene = Scene(scene_id, (0, 0, 0), npcs=tuple(SceneNpc(i, 22964, (1, 0, 0), 1, 2) for i in actors))
        base = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [
                {"scene_class": scene_id, "server_id": actor, "hp": 1, "shared_respawn_ms": 60000} for actor in actors
            ],
        }
        rules = Path(__file__).resolve().parents[3] / "config" / "loot" / "estimated.json"
        combat = generate(base, {scene_id: scene}, {22964: (22000, 0, 1)}, json.loads(rules.read_text()))
        bag = BagProfile(4, {i: BagItem(9999, True, pickup_bound=True) for i in (6000, 6100)})
        now = 100
        with (
            self.serve(
                scene,
                combat=combat,
                bag=bag,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            patch("pwm.api.local_world.time", lambda: now),
            patch("pwm.game.global_game.time_ns", lambda: now * 1_000_000_000),
            patch("pwm.game.global_combat.randrange", side_effect=[59, 60, 39, 95, 40, 0]),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "SharedList")
            self.read_scene(client, role, class_id=scene_id)
            client.send(10276, integer(1, 1))
            self.replies(client)
            for actor, expected in zip(actors, ([], [6000], [6100, 6000]), strict=True):
                client.send(12890, integer(1, skill) + integer(2, actor))
                packets = self.replies(client)
                self.assertIn(10639, dict(packets))
                self.assertEqual([dict(scalar_fields(body))[3] for op, body in packets if op == 11292], expected)
                now += 2

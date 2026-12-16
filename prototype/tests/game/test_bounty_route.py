"""Confirm solo bounty posters are earned before spending Bounty Orders."""

import json
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice
import test_stone_exchange as exchange
from audit_loot import report
from prepare_loot import bounty_rewards, generate

from pwm.game.global_combat import parse_combat
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_shop import BOUNTY_ORDERS
from pwm.protocol.global_wire import integer, scalar_fields

BOUNTIES = {5: {"m_NpcID": 17108, "m_PlayerMinPerformLevel": 100, "m_RewardItem": [1257, 70133, -1]}}
SCENE = Scene(41, (0, 0, 0), npcs=tuple(SceneNpc(i, 17108, (1, 0, 0), 100, 2) for i in (301, 302, 303)))
COMBAT = {
    "attacks": [{"profession": 1, "skill_id": 41, "min_level": 1, "damage": 1, "radius": 4, "cooldown_ms": 1000}],
    "targets": [{"scene_class": 41, "server_id": i, "hp": 1, "shared_respawn_ms": 60000} for i in (301, 302, 303)],
}
BAG = BagProfile(
    10,
    exchange.BAG.items
    | {
        1257: BagItem(
            9999, True, pickup_bound=True, can_batch_use=True, wallet_credit=(BOUNTY_ORDERS, 200), auto_use_category=8
        )
    },
)


def profile():
    return generate(COMBAT, {41: SCENE}, {17108: (-1, 0, 100)}, {}, bounties=bounty_rewards(BOUNTIES))


class BountyRouteTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_only_final_hit_poster_rows_are_enabled_and_explicit_rewards_win(self):
        rows = BOUNTIES | {4: dict(BOUNTIES[5], m_NpcID=17106), 8: dict(BOUNTIES[5], m_NpcID=17111)}
        self.assertEqual(bounty_rewards(rows), {17108: (1257, 100)})
        with self.assertRaises(ValueError):
            bounty_rewards({5: dict(BOUNTIES[5], m_RewardItem=[100])})
        explicit = COMBAT | {"targets": [COMBAT["targets"][0] | {"victory_drop": {"item_id": 1, "quantity": 2}}]}
        result = generate(explicit, {41: SCENE}, {17108: (-1, 0, 100)}, {}, bounties=bounty_rewards(rows))
        self.assertEqual(result["targets"], explicit["targets"])
        party = Scene(41, SCENE.spawn, npcs=SCENE.npcs, party_ground_loot=True)
        with self.assertRaises(ValueError):
            parse_combat(profile(), {41: party}, {})

    def test_threshold_requires_a_drop_and_does_not_change_default_targets(self):
        for minimum in (0, -1, True):
            with self.subTest(minimum=minimum), self.assertRaises(ValueError):
                invalid = profile()
                invalid["targets"][0]["min_solo_drop_level"] = minimum
                parse_combat(invalid, {41: SCENE}, {})
        bare = profile()
        del bare["targets"][0]["victory_drop"]
        with self.assertRaises(ValueError):
            parse_combat(bare, {41: SCENE}, {})
        self.assertEqual(generate(COMBAT, {41: SCENE}, {17108: (-1, 0, 100)}, {})["targets"], COMBAT["targets"])

    def test_audit_checks_level_and_poster_conversion(self):
        manifest = {"catalog": {str(i): str(i) for i in BAG.items}, "level": 99, "profession": 1}
        with TemporaryDirectory() as folder:
            output = Path(folder) / "report.json"

            def check():
                report(profile(), manifest, output, start_scene=SCENE, bag=BAG, exchange=exchange.PROFILE)
                return {r["item_id"] for r in json.loads(output.read_text()) if r["status"] == "reachable"}

            self.assertEqual(check(), set())
            manifest["level"] = 100
            self.assertEqual(check(), {1257, 2033})

    def earn_stone_budget(self, client, game, clock, db, role):
        """Collect eighteen posters and exchange them for Bounty Orders.

        Respawn updates reach the client asynchronously. Each attack must target
        the generation the player has already seen. Finish the last respawn
        before advancing the shop calendar.

        Args:
            client: Connected TCP client in the bounty scene.
            game: Server that advances shared respawns.
            clock: Adjustable time source shared by combat and the world.
            db: Connection used to set the level and verify the inventory.
            role: Character receiving the posters.
        """
        with db:
            db.execute("UPDATE global_role_stats SET level=100 WHERE character_id=?", (role,))
        for _ in range(18):
            client.send(12890, integer(1, 41) + integer(2, 301))
            drop = dict(scalar_fields(dict(self.replies(client))[11292]))
            client.send(10483, integer(1, drop[1]))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12749]))[2], 0)
            clock.return_value += 61
            game.advance_shared_respawns()
            respawn = dict(scalar_fields(self.take(client, 10870)[1]))
            self.assertEqual((respawn[1], respawn[12]), (301, 1))
        self.assertEqual([(s.item_id, s.quantity) for s in load_bag(db, role).values()], [(1257, 18)])
        client.send(10562, integer(1, 0) + integer(2, 1) + integer(3, 8) + integer(4, 0))
        self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12432]))[80], 3600)
        self.assertEqual(load_bag(db, role), {})

    def test_ten_daily_purchases_fund_one_fourth_tier_stone_across_restart(self):
        bag = BagProfile(10, BAG.items | {2034: BagItem(999, True), 2038: BagItem(999, True)})
        recipes = {
            "8": {"material": 2033, "quantity": 5, "product": 2034},
            "9": {"material": 2034, "quantity": 2, "product": 2038},
        }
        factory = partial(GlobalGameServer, item_combine=recipes, scene_players=True)
        with (
            patch("pwm.game.global_game.time", return_value=1796572800) as clock,
            patch("pwm.game.global_game.time_ns", lambda: clock.return_value * 1_000_000_000),
        ):
            role = None
            for start, stop in ((0, 5), (5, 10), (10, 10)):
                with (
                    self.serve(
                        SCENE,
                        bag=bag,
                        combat=profile(),
                        exchange=exchange.PROFILE,
                        game_factory=factory,
                        starting_stats=fixture.LAB_STARTING_STATS,
                    ) as (web, game),
                    self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                    closing(web.connect()) as db,
                ):
                    web.clock = lambda: clock.return_value

                    def inventory():
                        return sorted((s.item_id, s.quantity, s.bound) for s in load_bag(db, role).values())

                    def combine(key):
                        client.send(12104, integer(1, key) + integer(2, 1) + integer(3, 0))
                        return 10408 in dict(self.replies(client))

                    self.take(client, 10003)
                    if start:
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    else:
                        role = self.create(client, "StoneMaker")
                    self.read_scene(client, role, class_id=41, level=100 if start else 1)
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    if not start:
                        self.earn_stone_budget(client, game, clock, db, role)
                    else:
                        self.assertEqual(inventory(), [(2034 if start == 5 else 2038, 1, True)])
                        client.send(10668, integer(1, 102) + integer(2, 1))
                        self.assertNotIn(10408, dict(self.replies(client)))
                    for day in range(start, stop):
                        if day:
                            clock.return_value += 86400
                        client.send(1)
                        self.take(client, 2)
                        client.send(10668, integer(1, 102) + integer(2, 1))
                        balance = dict(scalar_fields(dict(self.replies(client))[12432]))
                        self.assertEqual(balance[80], 360 * (9 - day))
                        if day in (3, 8):
                            self.assertFalse(combine(8))
                            expected = [(2033, 4, True)]
                            if day == 8:
                                expected.append((2034, 1, True))
                            self.assertEqual(inventory(), expected)
                        if day in (4, 9):
                            self.assertTrue(combine(8))
                            self.assertEqual(inventory(), [(2034, (day + 1) // 5, True)])
                            self.assertEqual(combine(9), day == 9)
                    if stop == 10:
                        self.assertFalse(combine(9))
                        self.assertEqual(inventory(), [(2038, 1, True)])

    def test_two_victories_and_pickups_pay_for_blessing_stone_two(self):
        now = 100
        with (
            self.serve(
                SCENE,
                combat=profile(),
                exchange=exchange.PROFILE,
                bag=BAG,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            patch("pwm.game.global_game.time_ns", lambda: now * 1_000_000_000),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "BountyRoute")
            self.read_scene(client, role, class_id=41)
            client.send(10276, integer(1, 1))
            self.replies(client)
            for actor in (301, 302, 303):
                with db:
                    db.execute("UPDATE global_role_stats SET level=?", (99 if actor == 301 else 100,))
                now += 2
                client.send(12890, integer(1, 41) + integer(2, actor))
                packets = self.replies(client)
                self.assertIn(10639, dict(packets))
                if actor == 301:
                    self.assertNotIn(11292, dict(packets))
                    continue
                drop = dict(scalar_fields(dict(packets)[11292]))
                self.assertEqual(drop[3], 1257)
                client.send(10483, integer(1, drop[1]))
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12749]))[2], 0)
                client.send(10562, integer(1, 0) + integer(2, 1) + integer(3, 8) + integer(4, 0))
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[12432]))[80], 200 * (actor - 301))
                client.send(10668, integer(1, 102) + integer(2, 1))
                reply = dict(self.replies(client))
                if actor == 302:
                    self.assertNotIn(12204, reply)
                else:
                    self.assertEqual(dict(scalar_fields(reply[12432]))[80], 40)
                    self.assertEqual(dict(scalar_fields(reply[12204]))[2], 102)
            self.assertEqual([(s.item_id, s.quantity) for s in load_bag(db, role).values()], [(2033, 1)])

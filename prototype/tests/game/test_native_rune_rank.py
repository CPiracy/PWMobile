"""Exercise the Rune rank button on a prepared pair of real card IDs."""

import unittest
from contextlib import closing
from functools import partial

import test_authored_meridians
import test_global_game as fixture
from protocol.examples import example_body

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields


class NativeRuneRankTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    ticket = fixture.GlobalGameTest.ticket
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_exp_runes_move_to_the_owners_rune_bag_once_and_survive_restart(self):
        """Keep EXP runes out of equipment and roll back mixed stacks on a failed grant."""
        from pwm.game.global_inventory import load_bag
        from pwm.game.global_item_data import backpack_from_tables

        ids = range(156500, 156506)
        common = (
            "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\tIsSeasonLimit\t"
            "ProfessionRequire\tSexReq\tIsCanBatchUse\n"
            + "".join(f"{key}\t999\t1\t145\t999\t-1\t0\t-1\t-1\t1\n" for key in ids)
        )
        uses = (
            "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tUseParamC\tUseParamD\tCoolDownId\tNeatenAutoUseType\n"
            + "".join(f"{key}\t334\t-1\t1\t{card}\t0\t1\t1\t-1\t7\n" for card, key in enumerate(ids, 3001))
        )
        for table, content in (("CommonItem", common), ("UsableItem", uses)):
            (self.directory / f"{table}_JD.txt").write_text(content, encoding="utf-8-sig")
        bag = backpack_from_tables(self.directory, {"slots": 7, "items": {str(k): {"bound": True} for k in ids}})
        profile = {"role_id": 1, "guid": 410001, "card_id": 1, "slots": [0]}
        serve = partial(
            self.serve,
            game_factory=partial(GlobalGameServer, card_formations=profile),
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        )

        def quantities(replies):
            fields = list(scalar_fields(dict(replies)[11656]))
            cards = [dict(scalar_fields(value)) for tag, value in fields if tag == 1]
            self.assertEqual(len({card[1] for card in cards}), len(cards))
            self.assertEqual(cards[0][1], 410001)
            return {card[2]: card[6] for card in cards[1:]}

        sort = example_body(10562, "sort_exp_runes")
        expected = {key: 2 for key in range(3001, 3007)}
        for restored in (False, True):
            with (
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                if not restored:
                    role = game.create_role("local", "RuneBag", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    db.execute("UPDATE global_role_stats SET level = 144 WHERE character_id = ?", (role,))
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=145 if restored else 144, config={587: 0, 1306: 1})
                client.send(10276, integer(1, 1))
                self.assertEqual(quantities(self.replies(client)), expected if restored else {})
                if restored:
                    self.assertFalse(load_bag(db, role))
                    break
                for item_id in ids:
                    self.assertTrue(game.grant_item("local", role, item_id, 2))
                    self.take(client, 10408)
                stacks = load_bag(db, role)
                guid = next(stack.guid for stack in stacks.values() if stack.item_id == 156500)
                use = integer(1, 0) + integer(2, guid) + integer(3, 1)
                client.send(10894, use)
                client.send(10562, sort)
                self.assertNotIn(11656, dict(self.replies(client)))
                self.assertEqual(load_bag(db, role), stacks)
                db.execute("UPDATE global_role_stats SET level = 145 WHERE character_id = ?", (role,))
                client.send(10894, use)
                self.assertEqual(quantities(self.replies(client)), {3001: 1})
                db.execute("""
                    CREATE TRIGGER skip_rune BEFORE INSERT ON global_exp_runes
                    WHEN NEW.card_id = 3006 BEGIN SELECT RAISE(IGNORE); END
                """)
                before = tuple(db.iterdump())
                client.send(10562, sort)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(db.iterdump()), before)
                db.execute("DROP TRIGGER skip_rune")
                client.send(10562, example_body(10562, "sort_exp_runes"))
                self.assertEqual(quantities(self.replies(client)), expected)
                self.assertFalse(load_bag(db, role))
                client.send(10562, sort)
                self.assertNotIn(11656, dict(self.replies(client)))

    def test_mission_grants_the_pair_once_and_preserves_the_spent_duplicate(self):
        """Grant both cards on hand-in and restore only the promoted card."""
        target, material = 410001, 410002
        quest = {
            "mission_id": 7502,
            "scene_class": 11,
            "npc": {"data_id": 8502, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
        }
        profile = {
            "role_id": 1,
            "guid": target,
            "card_id": 1,
            "slots": [0],
            "rank_material_guid": material,
            "reward_mission_id": quest["mission_id"],
        }
        serve = partial(
            self.serve,
            quest=quest,
            game_factory=partial(GlobalGameServer, card_formations=profile),
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        mission = integer(1, quest["mission_id"])
        equip = integer(1, 0) + integer(2, target) + integer(4, 0) * 2
        advance = integer(1, 4) + integer(2, target) + integer(3, material)
        with (
            serve() as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as database,
        ):
            role = game.create_role("local", "EarnedRune", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            database.execute("UPDATE global_role_stats SET level = 145 WHERE character_id = ?", (role,))
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level=145, config={587: 0, 1306: 1})
            client.send(10276, integer(1, 1))
            self.assertNotIn(11656, dict(self.replies(client)))
            client.send(11257, mission)
            self.assertEqual(self.take(client, 10482)[2], 1)
            self.replies(client)
            before = tuple(database.iterdump())
            for operation in (equip, advance):
                client.send(10498, operation)
                self.assertEqual(self.replies(client), [])
            self.assertEqual(tuple(database.iterdump()), before)
            database.execute("""
                CREATE TRIGGER skip_reward BEFORE UPDATE OF stage ON global_missions
                BEGIN SELECT RAISE(IGNORE); END
            """)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550)[2], 0)
            client.send(10498, equip)
            self.assertEqual(self.replies(client), [])
            database.execute("DROP TRIGGER skip_reward")
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550)[2], 1)
            self.assert_runes(self.replies(client), {target: 0, material: 0}, equipped=0)
            client.send(10498, example_body(10498, "equip_harpy"))
            self.assert_runes(self.replies(client), {target: 0, material: 0}, equipped=target, sync=4)
            client.send(10498, example_body(10498, "advance_harpy"))
            self.assertEqual(self.take_body(client, 11656), example_body(11656, "advanced_harpy"))
            self.assertEqual(self.replies(client), [])

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level=145, config={587: 0, 1306: 1})
            client.send(10276, integer(1, 1))
            self.assert_runes(self.replies(client), {target: 1}, equipped=target)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550)[2], 0)
            client.send(10498, advance)
            self.assertEqual(self.replies(client), [])

    def test_bag_upgrade_waits_for_the_card_reward(self):
        """Keep the HTTP view and upgrade unavailable until the quest is paid."""
        quest = {
            "mission_id": 7503,
            "scene_class": 11,
            "npc": {"data_id": 8503, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": 74093, "quantity": 1}],
        }
        profile = {
            "role_id": 1,
            "guid": 410003,
            "card_id": 1,
            "slots": [0],
            "upgrade": {"item_id": 74093, "quantity": 1},
            "reward_mission_id": quest["mission_id"],
        }
        bag = {"slots": 2, "items": {"74093": {"max_stack": 2, "bound": True}}}
        factory = partial(GlobalGameServer, card_formations=profile)
        with self.serve(quest=quest, game_factory=factory, bag=bag) as (web, game):
            token, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = fixture.GlobalGameTest.create(self, client, "QuestCard")
                path = f"/characters/{role}/card-formation"
                self.read_scene(client, role, config={587: 0, 1306: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                for method, body in (("GET", None), ("POST", {"action": "upgrade"})):
                    self.assertEqual(fixture.request(web.server_port, method, path, token, body)[0], 404)
                client.send(11257, integer(1, quest["mission_id"]))
                self.replies(client)
                client.send(12895, integer(1, quest["mission_id"]))
                self.assertEqual(self.take(client, 12550)[2], 1)
                self.replies(client)
                self.assertEqual(fixture.request(web.server_port, "GET", path, token)[1]["rank"], 0)
                status, result = fixture.request(web.server_port, "POST", path, token, {"action": "upgrade"})
                self.assertEqual((status, result["rank"]), (200, 1))

    def test_consumes_one_unequipped_duplicate_and_restores_rank(self):
        """Apply one valid command and restore the equipment layout after restart."""
        target, material = 410001, 410002
        profile = {"role_id": 1, "guid": target, "card_id": 1, "slots": [0], "rank_material_guid": material}
        serve = partial(
            self.serve,
            game_factory=partial(GlobalGameServer, card_formations=profile),
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        rank = integer(1, 4) + integer(2, target)
        request = rank + integer(3, material)
        for restored in (False, True):
            with (
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as database,
            ):
                if not restored:
                    role = game.create_role("local", "HarpyRune", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    with database:
                        database.execute("UPDATE global_role_stats SET level = 145 WHERE character_id = ?", (role,))
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, level=145, config={587: 0, 1306: 1})
                client.send(10276, integer(1, 1))
                self.assert_runes(
                    self.replies(client),
                    {target: 1} if restored else {target: 0, material: 0},
                    equipped=target if restored else 0,
                )
                if restored:
                    before = tuple(database.iterdump())
                    client.send(10498, request)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)
                    continue
                client.send(10498, integer(1, 0) + integer(2, target) + integer(4, 0) * 2)
                self.assert_runes(self.replies(client), {target: 0, material: 0}, equipped=target, sync=4)
                for invalid in (rank, rank + integer(3, target), request + integer(3, material)):
                    before = tuple(database.iterdump())
                    client.send(10498, invalid)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)
                database.execute("""
                    CREATE TRIGGER skip_rune_rank BEFORE INSERT ON global_card_formation_rank
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                before = tuple(database.iterdump())
                client.send(10498, request)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                database.execute("DROP TRIGGER skip_rune_rank")
                client.send(10498, integer(3, material) + rank)
                self.assert_runes(self.replies(client), {target: 1}, equipped=target, sync=1)

    def assert_runes(self, replies, ranks, *, equipped, sync=0):
        """Check the card pack, current position, and update kind."""
        payload = dict(replies)[11656]
        fields = list(scalar_fields(payload))
        cards = [dict(scalar_fields(value)) for tag, value in fields if tag == 1]
        self.assertEqual({card[1]: card[3] for card in cards}, ranks)
        self.assertEqual({card[2] for card in cards}, {1})
        array = dict(fields)[2]
        self.assertEqual(list(scalar_fields(array)), [(1, equipped)] + [(1, 0)] * 5)
        self.assertEqual(dict(fields)[5], sync)

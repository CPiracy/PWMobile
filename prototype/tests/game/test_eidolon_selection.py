"""Exercise role-specific selection of quest companions over the local TCP server."""

import unittest
from contextlib import closing
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice
from protocol.examples import example_body

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields


class EidolonSelectionTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_only_earned_companions_can_replace_the_active_selection_across_restart(self):
        """Keep the last valid choice on malformed, unknown or premature requests."""
        first, second = 9201, 2**64 - 2
        missions = {str(first): 7501, str(second): 7502}
        quests = [
            {
                "mission_id": mission,
                "scene_class": 11,
                "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
                "action": {"complete_on_accept": True},
                **({"unlock_function": 264} if mission == 7501 else {}),
            }
            for mission in (7502, 7501)
        ]
        profile = {
            str(second): {"mission_id": 7502, "data_id": 7, "mutant": True, "variant_level": 7},
            str(first): {"mission_id": 7501, "data_id": 0},
        }
        factory = partial(GlobalGameServer, eidolon_missions=profile)
        serve = partial(self.serve, game_factory=factory, quest=quests)

        def select(client, guid, *, allowed):
            """Send a choice and check the active GUID without assuming a callback."""
            case = "quest_companion" if guid == first else "unsigned_guid"
            client.send(10365, example_body(10365, case))
            updates = [body for code, body in self.replies(client) if code == 11999]
            self.assertEqual(updates, [example_body(11999, case)] if allowed else [])
            if allowed:
                self.assertEqual(dict(scalar_fields(updates[0])), {1: 0, 2: guid})

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "CompanionOne")
            self.read_scene(client, role, config={587: 0, 1963: 1})
            select(client, first, allowed=False)
            client.send(10276, integer(1, 1))
            entry = dict(self.replies(client))
            self.assertNotIn(11999, entry)
            self.assertEqual(list(scalar_fields(entry[10433])), [(2, 1)])
            for guid in (second, first):
                mission = integer(1, missions[str(guid)])
                client.send(11257, mission)
                self.assertIn(10482, dict(self.replies(client)))
                select(client, guid, allowed=False)
                client.send(12895, mission)
                updates = dict(self.replies(client))
                if guid == first:
                    self.assertEqual(list(scalar_fields(updates[10433])), [(1, 264), (2, 0)])
                else:
                    self.assertNotIn(10433, updates)
                pack = list(scalar_fields(updates[11652]))
                self.assertEqual([v for k, v in pack if k == 2], [1] if guid == second else [0, 1])
                expected = [{1: second, 2: 7, 6: 1, 7: 7}]
                if guid == first:
                    expected.insert(0, {1: first, 2: 0, 6: 1})
                self.assertEqual([dict(scalar_fields(v)) for k, v in pack if k == 3], expected)
                select(client, guid, allowed=True)
            select(client, second, allowed=True)
            for body in (
                b"",
                b"\x08\x80",
                integer(1, 0),
                integer(1, 2**64 - 1),
                integer(1, 7),
                integer(1, first) * 2,
                integer(2, first),
            ):
                client.send(10365, body)
                self.assertNotIn(11999, dict(self.replies(client)))
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, config={587: 0, 1963: 1})
            select(client, first, allowed=False)
            client.send(10276, integer(1, 1))
            updates = dict(self.replies(client))
            self.assertEqual(list(scalar_fields(updates[10433])), [(1, 264), (2, 1)])
            self.assertEqual(dict(scalar_fields(updates[11999])), {1: 0, 2: second})
            pack = scalar_fields(updates[11652])
            self.assertEqual(
                [dict(scalar_fields(body)) for tag, body in pack if tag == 3],
                [{1: first, 2: 0, 6: 1}, {1: second, 2: 7, 6: 1, 7: 7}],
            )
            select(client, first, allowed=True)
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as other:
                self.take(other, 10003)
                outsider = self.create(other, "CompanionTwo")
                self.read_scene(other, outsider, config={587: 0, 1963: 1})
                other.send(10276, integer(1, 1))
                self.assertNotIn(11999, dict(self.replies(other)))
                select(other, first, allowed=False)
                other.send(12770, example_body(12770, "open"))
                self.assertEqual(list(scalar_fields(self.take_body(other, 11652))), [(1, 2), (4, 1)])

        remapped = partial(GlobalGameServer, eidolon_missions={str(first): 7502})
        with self.serve(game_factory=remapped, quest=quests) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.assertNotIn(11999, dict(self.replies(client)))

    def test_earned_moon_shift_book_is_spent_once_for_the_selected_eidolon(self):
        """Learn from a quest reward and preserve a second copy across retries."""
        quest = {
            "mission_id": 7501,
            "scene_class": 11,
            "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": 11550, "quantity": 2}],
        }
        bag = {"slots": 4, "items": {str(book): {"max_stack": 999, "bound": True} for book in (11550, 12276)}}
        factory = partial(GlobalGameServer, eidolon_missions={"1": {"mission_id": 7501, "data_id": 23, "mutant": True}})
        serve = partial(
            self.serve, game_factory=factory, quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS
        )
        learn = example_body(11276, "moon_shift")

        def attempt(client, payload):
            client.send(11276, payload)
            return [(code, body) for code, body in self.replies(client) if code in (10408, 12923, 11652)]

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "Lunar")
            self.read_scene(client, role, config={587: 0, 1963: 1})
            client.send(10276, integer(1, 1))
            self.assertNotIn(11652, dict(self.replies(client)))
            client.send(12770, integer(1, 1))
            self.assertEqual(self.replies(client), [])
            client.send(12770, example_body(12770, "open"))
            self.assertEqual(self.take_body(client, 11652), example_body(11652, "empty"))
            self.assertEqual(attempt(client, learn), [])
            client.send(11257, integer(1, 7501))
            self.assertIn(10482, dict(self.replies(client)))
            client.send(12895, integer(1, 7501))
            earned = dict(self.replies(client))
            self.assertIn(10408, earned)
            self.assertEqual(earned[11652], example_body(11652, "earned"))
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level=100 WHERE character_id=?", (role,))
            self.assertEqual(attempt(client, learn), [])
            client.send(10365, integer(1, 1))
            self.assertIn(11999, dict(self.replies(client)))
            for level in (99, 1000):
                with closing(web.connect()) as db, db:
                    db.execute("UPDATE global_role_stats SET level=? WHERE character_id=?", (level, role))
                self.assertEqual(attempt(client, learn), [])
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level=100 WHERE character_id=?", (role,))
                db.execute("UPDATE global_bag SET item_id = 11006 WHERE character_id = ?", (role,))
            self.assertEqual(attempt(client, learn), [])
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_bag SET item_id = 11550 WHERE character_id = ?", (role,))
            for invalid in (
                b"",
                learn[:-1],
                learn + integer(1, 1),
                integer(1, 2) + learn[2:],
                example_body(10053, "normal_book_example"),
                learn[:-1] + bytes([1]),
            ):
                with self.subTest(payload=invalid.hex()):
                    self.assertEqual(attempt(client, invalid), [])
            for failure in ("ABORT, 'lesson failed'", "IGNORE"):
                with self.subTest(failure=failure), closing(web.connect()) as db:
                    db.execute(f"""CREATE TRIGGER reject_lesson BEFORE INSERT ON global_eidolon_skills
                                   BEGIN SELECT RAISE({failure}); END""")
                    self.assertEqual(attempt(client, learn), [])
                    self.assertEqual(
                        db.execute(
                            "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = 11550", (role,)
                        ).fetchone()[0],
                        2,
                    )
                    db.execute("DROP TRIGGER reject_lesson")
            result = dict(attempt(client, learn))
            self.assertEqual(result.get(11652), example_body(11652, "learned"))
            self.assertEqual(result.get(12923), example_body(12923, "moon_shift"))
            stack = dict(scalar_fields(dict(scalar_fields(result[10408]))[3]))
            self.assertEqual((stack[1], stack[4]), (11550, 1))
            self.assertEqual(attempt(client, learn), [])

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, level=100, config={587: 0, 1963: 1})
            client.send(10276, integer(1, 1))
            restored = dict(self.replies(client))
            self.assertIn(11999, restored)
            self.assertEqual(restored[11652], example_body(11652, "learned"))
            client.send(12770, example_body(12770, "open"))
            self.assertEqual(self.take_body(client, 11652), example_body(11652, "reopen"))
            self.assertEqual(attempt(client, learn), [])
            with closing(web.connect()) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT quantity FROM global_bag WHERE character_id = ? AND item_id = 11550", (role,)
                    ).fetchone()[0],
                    1,
                )
                self.assertEqual(
                    db.execute(
                        "SELECT skill_id FROM global_eidolon_skills WHERE character_id = ? AND guid = '1'", (role,)
                    ).fetchone()[0],
                    25,
                )

            self.assertTrue(game.grant_item("local", role, 12276, 1))
            self.replies(client)
            learned = dict(attempt(client, example_body(11276, "swinging_strike_ii")))
            self.assertEqual(learned[12923], example_body(12923, "swinging_strike_ii"))
            companion = dict(scalar_fields(dict(scalar_fields(learned[11652]))[3]))
            self.assertEqual(companion[41], integer(1, 25) + integer(2, 1))
            self.assertEqual(companion[42], integer(1, 421) + integer(2, 1))

    def test_event_purchase_learns_swinging_strike_once_after_relogin(self):
        """Apply a purchased superior book to the active quest companion."""
        quest = {
            "mission_id": 7501,
            "scene_class": 11,
            "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
        }
        shop = {
            "version": 147,
            "start": 20261125000000,
            "end": 20261201235959,
            "min_level": 30,
            "starting_yuanbao": 2500,
            "coin_price": 25,
            "coin_limit": 1000,
            "token_limit": 10000,
            "max_save_index": 57,
            "offer": {
                "goods_id": 1,
                "save_index": 1,
                "item_id": 12276,
                "stack": 1,
                "count_limit": 1,
                "min_level": 100,
                "price": 100,
            },
        }
        bag = {"slots": 4, "items": {"12276": {"max_stack": 999, "bound": False}}}
        factory = partial(GlobalGameServer, eidolon_missions={"1": {"mission_id": 7501, "data_id": 0, "mutant": True}})
        serve = partial(
            self.serve,
            game_factory=factory,
            quest=quest,
            bag=bag,
            token_shop=shop,
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        learn = example_body(11276, "swinging_strike_ii")
        role = None
        for restored in (False, True):
            with (
                patch("pwm.game.global_game.time", return_value=1795536000),
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                closing(web.connect()) as db,
            ):
                self.take(client, 10003)
                if restored:
                    client.send(11271, integer(1, role))
                else:
                    role = self.create(client, "SwingOwner")
                self.replies(client)
                client.send(10276, integer(1, 1))
                self.replies(client)
                if not restored:
                    with db:
                        db.execute("UPDATE global_role_stats SET level=100 WHERE character_id=?", (role,))
                    client.send(11257, integer(1, 7501))
                    self.replies(client)
                    client.send(12895, integer(1, 7501))
                    self.assertIn(11652, dict(self.replies(client)))
                    client.send(12824, integer(1, 100))
                    self.assertIn(10443, dict(self.replies(client)))
                    client.send(10400, integer(1, 1) + integer(2, 1) + integer(3, 100))
                    self.assertIn(10408, dict(self.replies(client)))
                    client.send(11276, learn)
                    self.assertNotIn(12923, dict(self.replies(client)))
                    client.send(10365, integer(1, 1))
                    self.assertIn(11999, dict(self.replies(client)))
                    with db:
                        db.execute("UPDATE global_role_stats SET level=99 WHERE character_id=?", (role,))
                    client.send(11276, learn)
                    self.assertNotIn(12923, dict(self.replies(client)))
                    with db:
                        db.execute("UPDATE global_role_stats SET level=100 WHERE character_id=?", (role,))
                    client.send(11276, example_body(11276, "swinging_strike_ii"))
                    result = dict(self.replies(client))
                    self.assertEqual(result[12923], example_body(12923, "swinging_strike_ii"))
                    self.assertIn(10408, result)
                client.send(12770, b"")
                roster = dict(scalar_fields(dict(self.replies(client))[11652]))
                self.assertEqual(dict(scalar_fields(roster[3]))[42], integer(1, 421) + integer(2, 1))
                self.assertFalse(db.execute("SELECT 1 FROM global_bag WHERE character_id=?", (role,)).fetchone())
                client.send(11276, learn)
                self.assertNotIn(12923, dict(self.replies(client)))

    def test_other_species_and_first_generation_keep_both_books(self):
        quest = {
            "mission_id": 7501,
            "scene_class": 11,
            "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
            "items": [{"item_id": book, "quantity": 1} for book in (11550, 12276)],
        }
        bag = {"slots": 4, "items": {str(book): {"max_stack": 999, "bound": False} for book in (11550, 12276)}}
        factory = partial(GlobalGameServer, eidolon_missions={"1": {"mission_id": 7501, "data_id": 0}})
        with (
            self.serve(game_factory=factory, quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS) as (
                web,
                game,
            ),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as db,
        ):
            self.take(client, 10003)
            role = self.create(client, "FirstGen")
            self.replies(client)
            client.send(10276, integer(1, 1))
            self.replies(client)
            with db:
                db.execute("UPDATE global_role_stats SET level=100 WHERE character_id=?", (role,))
            client.send(11257, integer(1, 7501))
            self.replies(client)
            client.send(12895, integer(1, 7501))
            self.assertIn(11652, dict(self.replies(client)))
            client.send(10365, integer(1, 1))
            self.assertIn(11999, dict(self.replies(client)))
            for case in ("moon_shift", "swinging_strike_ii"):
                client.send(11276, example_body(11276, case))
                self.assertFalse({10408, 12923, 11652}.intersection(dict(self.replies(client))))
            items = db.execute("SELECT item_id FROM global_bag WHERE character_id=?", (role,))
            self.assertEqual(sorted(row[0] for row in items), [11550, 12276])

    def test_profile_requires_real_missions_and_canonical_guids(self):
        """Reject ambiguous IDs, sentinels and references to absent missions."""
        quest = {
            "mission_id": 1,
            "scene_class": 11,
            "npc": {"data_id": 7503, "position": list(fixture.SPAWN), "radius": 1},
            "action": {"complete_on_accept": True},
        }
        companion = {"mission_id": 1, "data_id": 0}
        invalid_levels = [
            {"1": companion | {"mutant": True, "variant_level": level}} for level in (None, 0, -1, True, 2**31)
        ]
        invalid_levels.append({"1": companion | {"variant_level": 7}})
        for value in (
            *invalid_levels,
            {"1": 2},
            {"1": True},
            {"0": 1},
            {"01": 1},
            {str(2**64 - 1): 1},
            [],
            {},
            {"1": {"mission_id": 1, "data_id": 0, "mutant": 1}},
            {"1": {"mission_id": 1, "data_id": -1}},
            {"1": {"mission_id": 1, "data_id": True}},
            {"1": {"mission_id": 1}},
            {"1": {"mission_id": 1, "data_id": 0}, "2": 1},
        ):
            factory = partial(GlobalGameServer, eidolon_missions=value)
            with (
                self.subTest(value=value),
                self.assertRaises(ValueError),
                self.serve(game_factory=factory, quest=quest),
            ):
                self.fail("An invalid companion profile should not start")

"""Exercise a private Pneuma formation through the Global command route."""

import unittest
from contextlib import closing
from copy import deepcopy
from functools import partial

import test_global_pneuma as fixture
from acceptance_trade import exchange
from protocol.examples import example_body
from protocol.fixture_fields import integer
from test_global_game import LAB_STARTING_STATS, TEST_KEY

from pwm.config.models import Settings
from pwm.db import pneuma as store
from pwm.game.global_game import MAX_STAT, Scene
from pwm.protocol.catalog import command_type

FORMATION = {
    "slots": {"0": [2, 3], "1": [2]},
    "cards": {
        "1": {"max_hp": [36, 43, 57], "evasion": [19, 22, 29]},
        "3": {"max_hp": [36], "magical_critical_resistance": [19]},
        "18": {"max_hp": [73], "magical_critical_resistance": [39]},
    },
    "combinations": {"34": {"cards": [18, 1], "bonuses": {"magical_critical_resistance": 177}}},
}


def packets(replies, number):
    """Decode replies for one command, preserving repeated values and signed fields."""
    return [command_type(number).FromString(body) for code, body in replies if code == number]


def change(client, card, *, slot=2, formation=0, operation=0):
    """Send the native position arguments with the client's explicit zero parameter."""
    payload = b"".join(integer(field, value) for field, value in enumerate((operation, card, slot, formation, 0), 1))
    return exchange(client, 12445, payload)


def attributes(client):
    """Read private Stats with the native max HP, Evasion and MCrit Res fields."""
    (stats,) = packets(exchange(client, 12356), 10333)
    return (stats.f1.f7, stats.f1.f102, stats.f1.f72)


class PneumaFormationTest(unittest.TestCase):
    """Verify role ownership, the committed lineup and the derived bonuses."""

    setUp = fixture.SnowfoxTest.setUp
    serve = fixture.SnowfoxTest.serve
    ticket = fixture.SnowfoxTest.ticket
    connect = fixture.SnowfoxTest.connect
    create = fixture.SnowfoxTest.create
    take_body = fixture.SnowfoxTest.take_body
    take = fixture.SnowfoxTest.take
    read_scene = fixture.SnowfoxTest.read_scene

    def serve_formation(self, profile, **options):
        """Use a quest-backed disposable configuration for the selected layout."""
        settings = Settings.model_validate({"game": {"pneuma_formation": profile}})
        return self.serve(
            Scene(41, (0, 0, 0)),
            bag=fixture.BAG,
            quest=fixture.QUEST,
            starting_stats=LAB_STARTING_STATS,
            settings=settings,
            **options,
        )

    def create_with_cards(self, web, game, client, name):
        """Prepare the quest gate and owned cards in the scenario's own database."""
        self.take(client, 10003)
        role = self.create(client, name)
        self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
        with closing(web.connect()) as database, database:
            database.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
            for card in (1, 3, 18):
                store.activate(database, role, card)
        for commit in (False, True):
            self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
        exchange(client, 10276, integer(1, 1))
        return role

    def assert_layout(self, reply, expected, *, sync_type):
        """Require live slot and formation keys in each changed collection row."""
        (update,) = packets(reply, 11109)
        self.assertEqual(update.f3, sync_type)
        self.assertEqual(list(update.f2), [2, 3, 102])
        self.assertEqual(list(update.f4), [0, 1])
        self.assertEqual({card.f1: (card.f9, card.f6) for card in update.f1}, expected)

    def test_native_formation_routes_apply_card_and_same_formation_combination(self):
        """Exercise assignment, stale and foreign requests, replacement and reinstatement."""
        settings = Settings.model_validate({"game": {"pneuma_formation": FORMATION}})
        serve = partial(
            self.serve,
            Scene(41, (0, 0, 0)),
            bag=fixture.BAG,
            quest=fixture.QUEST,
            starting_stats=LAB_STARTING_STATS,
            settings=settings,
        )

        def reenter(web, game):
            """Get a fresh ticket after the saved world is restarted."""
            return self.connect(game, self.ticket(web, TEST_KEY)[1])

        with serve() as (web, game), reenter(web, game) as client:
            self.take(client, 10003)
            role = self.create(client, "SnowfoxLead")
            self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
            exchange(client, 10276, integer(1, 1))
            base = attributes(client)
            self.assertFalse(packets(change(client, 1), 11109))
            other = game.create_role("local", "OtherPneuma", {2: 0, 3: 1}, [])["id"]
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 40 WHERE character_id IN (?, ?)", (role, other))
                for owner, card in ((role, 1), (role, 18), (other, 3)):
                    store.activate(database, owner, card)
            self.assertFalse(packets(change(client, 1), 11109))
            for commit in (False, True):
                self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
            self.assertEqual(attributes(client), base)
            self.assertFalse(packets(change(client, 3), 11109))
            self.assertFalse(packets(change(client, 1, slot=4), 11109))
            for arguments in ({"slot": -1}, {"slot": 5}, {"formation": -1}, {"formation": 10}):
                with self.subTest(arguments=arguments):
                    self.assertFalse(packets(change(client, 1, **arguments), 11109))
            self.assertFalse(packets(change(client, 2**31), 11109))
            self.assert_layout(exchange(client, 12445, example_body(12445, "equip_pneuma")), {1: (0, 2)}, sync_type=6)
            self.assertFalse(packets(change(client, 1), 11109))
            self.assertFalse(packets(change(client, 1, slot=3), 11109))
            self.assertEqual(attributes(client), (base[0] + 36, base[1] + 19, base[2]))
            split = change(client, 18, formation=1)
            self.assert_layout(split, {18: (1, 2)}, sync_type=6)
            self.assertEqual(list(packets(split, 10769)[0].f1), [])
            self.assertEqual(attributes(client), (base[0] + 109, base[1] + 19, base[2] + 39))
            self.assert_layout(change(client, 18, formation=1, operation=1), {18: (-1, -1)}, sync_type=7)
            pair = change(client, 18, slot=3)
            self.assert_layout(pair, {18: (0, 3)}, sync_type=6)
            self.assertEqual(list(packets(pair, 10769)[0].f1), [34])
            full = (base[0] + 109, base[1] + 19, base[2] + 216)
            self.assertEqual(attributes(client), full)

        with serve() as (web, game), reenter(web, game) as client:
            self.take(client, 10003)
            exchange(client, 11271, integer(1, role))
            entry = exchange(client, 10276, integer(1, 1))
            self.assert_layout(entry, {1: (0, 2), 18: (0, 3)}, sync_type=0)
            self.assertIn([34], [list(message.f1) for message in packets(entry, 10769)])
            self.assertEqual(attributes(client), full)
            self.assertFalse(packets(change(client, 18, operation=1), 11109))
            with closing(web.connect()) as database, database:
                store.activate(database, role, 3)
            replacement = change(client, 3, slot=3)
            self.assert_layout(replacement, {3: (0, 3), 18: (-1, -1)}, sync_type=6)
            self.assertEqual(list(packets(replacement, 10769)[0].f1), [])
            self.assertEqual(attributes(client), (base[0] + 72, base[1] + 19, base[2] + 19))
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER reject_pneuma_replacement BEFORE UPDATE ON global_pneuma_deployments
                    BEGIN SELECT RAISE(IGNORE); END
                    """)
            rejected = change(client, 18, slot=3)
            self.assertFalse(packets(rejected, 11109) or packets(rejected, 10769))
            self.assertEqual(attributes(client), (base[0] + 72, base[1] + 19, base[2] + 19))
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER reject_pneuma_replacement")
            self.assert_layout(change(client, 18, slot=3), {3: (-1, -1), 18: (0, 3)}, sync_type=6)
            self.assertEqual(attributes(client), full)
            with closing(web.connect()) as database, database:
                store.save_shards(database, role, 1, 5)
            rank = change(client, 1, slot=0, formation=-1, operation=3)
            self.assert_layout(rank, {1: (0, 2)}, sync_type=2)
            self.assertEqual(packets(rank, 11109)[0].f1[0].f2, 2)
            self.assertEqual(attributes(client), (base[0] + 116, base[1] + 22, base[2] + 216))
            removal = change(client, 0, operation=1)
            self.assert_layout(removal, {1: (-1, -1)}, sync_type=7)
            self.assertEqual(list(packets(removal, 10769)[0].f1), [])
            self.assertFalse(packets(change(client, 0, operation=1), 11109))
            self.assertEqual(attributes(client), (base[0] + 73, base[1], base[2] + 39))
            with closing(web.connect()) as database:
                self.assertEqual({card for card, _, _ in store.cards(database, role)}, {1, 3, 18})
                self.assertEqual({card for card, _, _ in store.cards(database, other)}, {3})

    def test_formation_saturates_signed_and_float_stat_fields(self):
        """Cap native attributes after combining valid personal and set values."""
        personal = dict.fromkeys(("max_hp", "evasion", "magical_critical_resistance"), [MAX_STAT] * 3)
        combined = dict.fromkeys(personal, MAX_STAT)
        profile = {
            "slots": {"9": [3, 4]},
            "cards": {"1": personal, str(MAX_STAT): personal},
            "combinations": {str(MAX_STAT): {"cards": [1, MAX_STAT], "bonuses": combined}},
        }
        settings = Settings.model_validate({"game": {"pneuma_formation": profile}})
        with (
            self.serve(
                Scene(41, (0, 0, 0)),
                bag=fixture.BAG,
                quest=fixture.QUEST,
                starting_stats=LAB_STARTING_STATS,
                settings=settings,
            ) as (web, game),
            self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "BoundedPneuma")
            self.read_scene(client, role, class_id=41, config={587: 0, 1445: 1})
            exchange(client, 10276, integer(1, 1))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 40 WHERE character_id = ?", (role,))
                for card in (1, MAX_STAT):
                    store.activate(database, role, card)
            for commit in (False, True):
                self.assertIsNotNone(game.change_mission("local", role, game.missions[1938], commit=commit))
            self.assertTrue(packets(change(client, 1, formation=9, slot=3), 11109))
            pair = change(client, MAX_STAT, formation=9, slot=4)
            self.assertEqual(list(packets(pair, 10769)[0].f1), [MAX_STAT])
            self.assertEqual(attributes(client), (MAX_STAT, 2**31 - 128, MAX_STAT))

    def test_card_from_closed_position_can_move_without_losing_collection(self):
        """After a profile change, replace the obsolete position in one transaction."""
        with (
            self.serve_formation(FORMATION) as (web, game),
            self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
        ):
            role = self.create_with_cards(web, game, client, "MovedPneuma")
            self.assert_layout(change(client, 1), {1: (0, 2)}, sync_type=6)
        narrower = deepcopy(FORMATION)
        narrower["slots"]["0"] = [3, 4]
        with (
            self.serve_formation(narrower) as (web, game),
            self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            exchange(client, 11271, integer(1, role))
            entry = exchange(client, 10276, integer(1, 1))
            (snapshot,) = packets(entry, 11109)
            self.assertEqual([(c.f9, c.f6) for c in snapshot.f1 if c.f1 == 1], [(-1, -1)])
            self.assertEqual(attributes(client), (LAB_STARTING_STATS["1:0"]["max_hp"], 0, 0))
            with closing(web.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER reject_pneuma_move BEFORE INSERT ON global_pneuma_deployments
                    BEGIN SELECT RAISE(IGNORE); END
                    """)
            self.assertFalse(packets(change(client, 1, slot=3), 11109))
            with closing(web.connect()) as database, database:
                self.assertEqual([tuple(row) for row in store.deployments(database, role)], [(0, 2, 1, 1)])
                database.execute("DROP TRIGGER reject_pneuma_move")
            (moved,) = packets(change(client, 1, slot=3), 11109)
            self.assertEqual([(c.f1, c.f9, c.f6) for c in moved.f1], [(1, 0, 3)])
            self.assertFalse(packets(change(client, 1, slot=4), 11109))
            with closing(web.connect()) as database:
                self.assertEqual([tuple(row) for row in store.deployments(database, role)], [(0, 3, 1, 1)])
                self.assertEqual({card for card, _, _ in store.cards(database, role)}, {1, 3, 18})

    def test_a_replayed_frame_cannot_change_a_new_pneuma_occupant(self):
        """Permit a new slot-addressed removal but refuse an old equip or removal frame."""
        with (
            self.serve_formation(FORMATION) as (web, game),
            self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
        ):
            self.create_with_cards(web, game, client, "ReplayPneuma")
            client.sequence = 2**32 - 12
            equip_sequence = client.sequence
            self.assert_layout(change(client, 1), {1: (0, 2)}, sync_type=6)
            remove_sequence = client.sequence
            self.assert_layout(change(client, 0, operation=1), {1: (-1, -1)}, sync_type=7)
            self.assert_layout(change(client, 3), {3: (0, 2)}, sync_type=6)
            next_sequence = client.sequence
            for sequence, card, operation in ((equip_sequence, 1, 0), (remove_sequence, 0, 1)):
                client.sequence = sequence
                with self.subTest(operation=operation):
                    reply = change(client, card, operation=operation)
                    self.assertFalse(packets(reply, 11109) or packets(reply, 10769))
            client.sequence = next_sequence
            self.assertFalse(packets(change(client, 1, operation=1), 11109))
            self.assert_layout(change(client, 0, operation=1), {3: (-1, -1)}, sync_type=7)
            client.sequence = 2**32 - 1
            client.send(12445, command_type(12445)(f1=0, f2=18, f3=2, f4=0, f5=0).SerializeToString())
            client.sequence = 0
            wrapped = packets(change(client, 0, operation=1), 11109)
            self.assertEqual([(m.f3, m.f1[0].f1, m.f1[0].f6) for m in wrapped], [(6, 18, 2), (7, 18, -1)])
            self.assertFalse(packets(change(client, 0, operation=1), 11109))

    def test_pneuma_stars_and_formation_share_the_same_frame_order(self):
        """Spend shards once for each new request across rank and lineup changes."""
        with (
            self.serve_formation(FORMATION) as (web, game),
            self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
        ):
            role = self.create_with_cards(web, game, client, "RankOrderPneuma")
            with closing(web.connect()) as database, database:
                store.save_shards(database, role, 1, 16)
            placement = client.sequence
            self.assert_layout(change(client, 1), {1: (0, 2)}, sync_type=6)
            upgrade = client.sequence
            options = {"operation": 3, "slot": 0, "formation": -1}
            self.assert_layout(change(client, 1, **options), {1: (0, 2)}, sync_type=2)
            next_sequence = client.sequence
            client.sequence = upgrade
            self.assertFalse(packets(change(client, 1, **options), 11109))
            client.sequence = next_sequence
            self.assert_layout(change(client, 3), {1: (-1, -1), 3: (0, 2)}, sync_type=6)
            next_sequence = client.sequence
            client.sequence = upgrade
            self.assertFalse(packets(change(client, 1, **options), 11109))
            with closing(web.connect()) as database:
                self.assertEqual(tuple(store.card(database, role, 1)), (11, 2))
            client.sequence = next_sequence
            self.assert_layout(change(client, 1, **options), {1: (-1, -1)}, sync_type=2)
            client.sequence = placement
            self.assertFalse(packets(change(client, 1), 11109))
            with closing(web.connect()) as database:
                self.assertEqual(tuple(store.card(database, role, 1)), (1, 3))
                self.assertEqual([tuple(row) for row in store.deployments(database, role)], [(0, 2, 3, 1)])

    def test_startup_rejects_missing_bonuses_for_any_reachable_star(self):
        """Use the configured scroll and shard grade limits before opening the world."""
        bag = fixture.SnowfoxTest.low_grade_bag(self)
        for card, max_rank in ((1, 3), (2, 3), (4, 6)):
            settings = Settings.model_validate(
                {
                    "game": {
                        "pneuma_formation": {
                            "slots": {"0": [2]},
                            "cards": {str(card): {"max_hp": [36] * (max_rank - 1), "evasion": [19] * max_rank}},
                        }
                    }
                }
            )
            with (
                self.subTest(card=card, max_rank=max_rank),
                self.assertRaisesRegex(ValueError, rf"Pneuma card {card} requires max_hp through star {max_rank}"),
                self.serve(
                    Scene(41, (0, 0, 0)),
                    bag=bag,
                    quest=fixture.QUEST,
                    starting_stats=LAB_STARTING_STATS,
                    settings=settings,
                ),
            ):
                pass

    def test_startup_keeps_the_saved_rank_when_an_updated_profile_is_incomplete(self):
        """Reject a shorter profile while preserving an earned rank and its position."""
        original = deepcopy(FORMATION)
        original["cards"]["18"] = {"max_hp": [73, 131], "magical_critical_resistance": [39, 70]}
        with (
            self.serve_formation(original) as (web, game),
            self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
        ):
            role = self.create_with_cards(web, game, client, "SavedPneumaRank")
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_pneuma SET stars=2 WHERE character_id=? AND card_id=18", (role,))
            self.assert_layout(change(client, 18), {18: (0, 2)}, sync_type=6)
            self.assertEqual(attributes(client), (LAB_STARTING_STATS["1:0"]["max_hp"] + 131, 0, 70))
        with (
            self.assertRaisesRegex(ValueError, r"Pneuma card 18 requires max_hp through star 2"),
            self.serve_formation(FORMATION),
        ):
            pass
        with self.serve_formation(original) as (web, game), closing(web.connect()) as database:
            self.assertEqual([tuple(row) for row in store.deployments(database, role)], [(0, 2, 18, 2)])
            self.assertEqual(tuple(store.card(database, role, 18)), (0, 2))
            self.assertEqual(game.role("local", role)["max_hp"], LAB_STARTING_STATS["1:0"]["max_hp"] + 131)

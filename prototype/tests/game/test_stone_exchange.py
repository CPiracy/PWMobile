"""Exercise distinct daily exchanges funded by items in the same backpack."""

import json
import sqlite3
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice
from audit_loot import report
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_exchange import create_exchange_schema, parse_exchange
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_shop import BOUNTY_ORDERS, HONOR_COIN

MISSION = dict(
    fixture.LAB_QUEST,
    scene_class=11,
    experience=0,
    action={"complete_on_accept": True},
    npc={"data_id": 602, "position": list(fixture.SPAWN), "radius": 1},
    items=[{"item_id": 736, "quantity": 1}, {"item_id": 1257, "quantity": 4}],
)
PROFILE = {
    "starting_glory_coins": 0,
    "day_start_hour_utc": 16,
    "offers": {
        "1": {"item_id": 929, "price": 10, "daily_limit": 50, "max_purchase": 50, "min_level": 30, "bound": True},
        "8": {"item_id": 2000, "price": 100, "daily_limit": 40, "max_purchase": 40, "min_level": 27, "bound": True},
        "102": {"item_id": 2033, "price": 360, "daily_limit": 1, "max_purchase": 1, "min_level": 55, "bound": True},
    },
}
BAG = BagProfile(
    10,
    {
        **{i: BagItem(999, True) for i in (929, 2000, 2033)},
        736: BagItem(999, True, can_batch_use=True, wallet_credit=(HONOR_COIN, 100), auto_use_category=4),
        1257: BagItem(999, True, can_batch_use=True, wallet_credit=(BOUNTY_ORDERS, 200), auto_use_category=8),
    },
)


class StoneExchangeTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_audit_needs_an_available_quest_with_enough_currency_items(self):
        manifest = {
            "catalog": {str(i): str(i) for i in BAG.items},
            "available_targets": [],
            "available_missions": [701],
            "level": 55,
        }
        with TemporaryDirectory() as folder:
            output = Path(folder) / "report.json"

            def reachable(quantity):
                mission = MISSION | {"items": [MISSION["items"][0], {"item_id": 1257, "quantity": quantity}]}
                report({"targets": []}, manifest, output, missions=mission, exchange=PROFILE, bag=BAG)
                return {row["item_id"] for row in json.loads(output.read_text()) if row["status"] == "reachable"}

            self.assertEqual(reachable(2), {736, 1257, 2000, 2033})
            self.assertEqual(reachable(1), {736, 1257, 2000})
            manifest["level"] = 54
            self.assertEqual(reachable(2), {736, 1257, 2000})
            manifest["available_missions"] = []
            self.assertEqual(reachable(2), set())

    def test_calendar_exchange_requires_two_claimed_posters(self):
        manifest = {"catalog": {str(k): str(k) for k in BAG.items}, "available_targets": [], "level": 55}
        calendar = {"starts_at": 86400, "rewards": [{"item_id": 1257, "quantity": 1}] * 2}
        gift = {"rewards": [{"items": [{"item_id": 1257, "quantity": 1}]}]}
        with TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            for visits, expected in (([86400, 86401], False), ([86400, 172800], True)):
                with self.subTest(visits=visits):
                    report(
                        {"targets": []},
                        manifest | {"visit_times": visits},
                        output,
                        bag=BAG,
                        exchange=PROFILE,
                        daily_sign_in=calendar,
                    )
                    stone = next(row for row in json.loads(output.read_text()) if row["item_id"] == 2033)
                    self.assertEqual(stone["status"] == "reachable", expected)
            report(
                {"targets": []},
                manifest | {"visit_times": [86400, 172800]},
                output,
                bag=BAG,
                exchange=PROFILE,
                new_server_gift=gift,
            )
            stone = next(row for row in json.loads(output.read_text()) if row["item_id"] == 2033)
            self.assertEqual(stone["status"], "missing")

    def test_existing_daily_purchases_keep_their_hero_limit(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(
                "CREATE TABLE global_exchange_counts(character_id, day, purchased, PRIMARY KEY(character_id, day))"
            )
            db.execute("INSERT INTO global_exchange_counts VALUES (9, 7, 45)")
            create_exchange_schema(db)
            create_exchange_schema(db)
            self.assertEqual(
                db.execute("SELECT character_id, day, offer_id, purchased FROM global_exchange_counts").fetchall(),
                [(9, 7, 1, 45)],
            )

    def test_unknown_offer_wrong_stone_and_unbound_output_are_rejected(self):
        for key, values in [("9", {}), ("8", {"item_id": 2033}), ("102", {"bound": False})]:
            with self.subTest(key=key, values=values), self.assertRaises(ValueError):
                offers = PROFILE["offers"] | {key: PROFILE["offers"].get(key, PROFILE["offers"]["8"]) | values}
                parse_exchange(PROFILE | {"offers": offers}, BAG)

    def test_invalid_old_rows_roll_back_the_migration(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE global_exchange_counts(character_id, day, purchased)")
            db.execute("INSERT INTO global_exchange_counts VALUES (9, 7, 0)")
            before = tuple(db.iterdump())
            with self.assertRaises(sqlite3.IntegrityError):
                create_exchange_schema(db)
            self.assertEqual(tuple(db.iterdump()), before)

    def test_posters_and_honor_pay_for_different_offers_and_reset_independently(self):
        with patch("pwm.game.global_game.time", return_value=1796572800 - 1) as clock:
            role = None
            for restored in (False, True):
                with (
                    self.serve(bag=BAG, quest=MISSION, exchange=PROFILE, starting_stats=fixture.LAB_STARTING_STATS) as (
                        web,
                        game,
                    ),
                    self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                    closing(web.connect()) as db,
                ):
                    web.clock = clock

                    def buy(offer):
                        client.send(10668, integer(1, offer) + integer(2, 1))
                        return {
                            op: dict(scalar_fields(body)) for op, body in self.replies(client) if op in (12432, 12204)
                        }

                    self.take(client, 10003)
                    if restored:
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    else:
                        role = self.create(client, "StoneBuyer")
                    self.read_scene(client, role, level=55 if restored else 1)
                    client.send(10276, integer(1, 1))
                    counts = [dict(scalar_fields(body)) for op, body in self.replies(client) if op == 12204]
                    self.assertEqual(counts, [{1: 0, 2: i, 3: int(restored and i != 1)} for i in (1, 8, 102)])
                    if restored:
                        self.assertEqual(buy(102), {})
                        transaction = web.transaction

                        @contextmanager
                        def cross_reset(*, write=False):
                            """Advance to the next exchange day when the writer acquires its lock."""
                            with transaction(write=write) as connection:
                                if write:
                                    clock.return_value = 1796572800
                                yield connection

                        with patch.object(web, "transaction", cross_reset):
                            client.send(10668, integer(1, 102) + integer(2, 1))
                            updates = [(op, dict(scalar_fields(body))) for op, body in self.replies(client)]
                        self.assertIn((12432, {1: role, 80: 80}), updates)
                        self.assertEqual(
                            [body for op, body in updates if op == 12204],
                            [{1: 0, 2: i, 3: int(i == 102)} for i in (1, 8, 102)],
                        )
                        self.assertEqual(
                            {s.item_id: s.quantity for s in load_bag(db, role).values()}, {2000: 1, 2033: 2}
                        )
                        continue
                    client.send(11257, integer(1, 701))
                    self.assertIn(10482, dict(self.replies(client)))
                    client.send(12895, integer(1, 701))
                    self.assertIn(10408, dict(self.replies(client)))
                    self.assertEqual({s.item_id: s.quantity for s in load_bag(db, role).values()}, {736: 1, 1257: 4})
                    with db:
                        db.execute("UPDATE global_role_stats SET level=54")
                    client.send(10562, integer(1, 0) + integer(2, 1) + integer(3, 4) + integer(3, 8) + integer(4, 0))
                    self.replies(client)
                    self.assertEqual(buy(102), {})
                    self.assertEqual(buy(8), {12432: {1: role, 53: 0}, 12204: {1: 0, 2: 8, 3: 1}})
                    self.assertEqual(buy(8), {})
                    with db:
                        db.execute("UPDATE global_role_stats SET level=55")
                    self.assertEqual(buy(102), {12432: {1: role, 80: 440}, 12204: {1: 0, 2: 102, 3: 1}})
                    self.assertEqual(buy(1), {})

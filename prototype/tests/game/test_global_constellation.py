"""Verify Constellation upgrades over the loopback Global listener."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture

from pwm.game.global_constellation import Constellation
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import parse_bag
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

PLANET_ID = 870899
FIRST, SECOND = 870801, 870802
DUST, CHIP = 870901, 870902
BAG = {"slots": 4, "items": {str(item): {"max_stack": 2, "bound": True} for item in (DUST, CHIP)}}
PROFILE = {
    "planet_id": PLANET_ID,
    "minimum_level": 5,
    "slots": [
        {"slot_id": FIRST, "item_id": DUST, "quantity": 3},
        {"slot_id": SECOND, "item_id": CHIP, "quantity": 1},
    ],
}


class GlobalConstellationTest(unittest.TestCase):
    """Run the authored Constellation profile using the Global TCP fixture."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def slots(self, client):
        """Decode the ordered ranks and unlock flags from the planet snapshot.

        Args:
            client: Active TCP client receiving a fresh snapshot.
        Returns:
            Slot fields in profile order.
        """
        [(tag, planet)] = self.take(client, 11138, repeated=True)
        self.assertEqual(tag, 1)
        fields = list(scalar_fields(planet))
        self.assertEqual(fields[:2], [(1, PLANET_ID), (2, 1)])
        return [dict(scalar_fields(slot)) for tag, slot in fields[2:] if tag == 3]

    def test_upgrades_require_owned_materials_and_previous_slot_and_survive_restart(self):
        """Spend each configured price once and restore the awarded first ranks."""
        factory = partial(GlobalGameServer, constellation=PROFILE)
        serve = partial(self.serve, bag=BAG, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory)
        first_request = integer(1, FIRST) + integer(2, 0)
        second_request = integer(1, SECOND) + integer(2, 0)
        initial = [{1: FIRST, 2: 0, 3: 0}, {1: SECOND, 2: 0, 3: 0}]
        first_upgraded = [{1: FIRST, 2: 1, 3: 1}, {1: SECOND, 2: 0, 3: 1}]
        both_upgraded = [{1: FIRST, 2: 1, 3: 1}, {1: SECOND, 2: 1, 3: 1}]

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "LanternOrbit")
                self.read_scene(client, role, config={587: 0, 1463: 1})
                self.assertTrue(game.grant_item("local", role, DUST, 4))
                self.assertTrue(game.grant_item("local", role, CHIP, 1))
                client.send(12411, first_request)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                stacks = [dict(scalar_fields(self.take(client, 10408)[3])) for _ in range(3)]
                self.assertEqual([(stack[1], stack[4]) for stack in stacks], [(DUST, 2), (DUST, 2), (CHIP, 1)])
                self.assertEqual(self.slots(client), initial)
                self.take(client, 12432)

                before = tuple(database.iterdump())
                client.send(12411, first_request)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: FIRST})
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)
                with database:
                    database.execute("UPDATE global_role_stats SET level = 5 WHERE character_id = ?", (role,))
                funded = tuple(database.iterdump())
                client.send(12411, second_request)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: SECOND})
                for payload in (
                    b"",
                    integer(1, FIRST),
                    first_request + integer(2, 0),
                    integer(1, FIRST) + integer(2, 1),
                    b"\x08\x80",
                    integer(1, 111) + integer(2, 0),
                ):
                    with self.subTest(payload=payload.hex()):
                        client.send(12411, payload)
                        self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), funded)

                with database:
                    database.execute("""
                        CREATE TRIGGER reject_constellation BEFORE INSERT ON global_constellation_slots
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before_refused_write = tuple(database.iterdump())
                client.send(12411, first_request)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: FIRST})
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before_refused_write)
                with database:
                    database.execute("DROP TRIGGER reject_constellation")

                client.send(12411, first_request)
                depleted, remainder = (self.take(client, 10408) for _ in range(2))
                self.assertEqual((depleted[2], dict(scalar_fields(depleted[3]))[4]), (0, 0))
                self.assertEqual((remainder[2], dict(scalar_fields(remainder[3]))), (1, stacks[1] | {4: 1}))
                self.assertEqual(self.slots(client), first_upgraded)
                self.assertEqual(self.take(client, 10444), {1: 1, 2: FIRST})
                committed = tuple(database.iterdump())
                client.send(12411, first_request)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: FIRST})
                self.assertEqual(tuple(database.iterdump()), committed)

                client.send(12411, second_request)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 0)
                self.assertEqual(self.slots(client), both_upgraded)
                self.assertEqual(self.take(client, 10444), {1: 1, 2: SECOND})

            _, ticket = self.ticket(web, fixture.OTHER_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 1})
                other = self.create(client, "OtherOrbit")
                self.read_scene(client, other, config={587: 0, 1463: 1})
                with database:
                    database.execute("UPDATE global_role_stats SET level = 5 WHERE character_id = ?", (other,))
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(self.slots(client), [{1: FIRST, 2: 0, 3: 1}, initial[1]])
                self.take(client, 12432)
                before = tuple(database.iterdump())
                client.send(12411, first_request)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: FIRST})
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=5, config={587: 0, 1463: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), stacks[1] | {4: 1})
                self.assertEqual(self.slots(client), both_upgraded)
                self.take(client, 12432)

    def test_second_rank_unlocks_its_successor_and_survives_legacy_database_upgrade(self):
        """Restore a legacy first rank and charge each newly earned rank once."""
        third, fourth = 870803, 870804
        profile = PROFILE | {
            "slots": [
                PROFILE["slots"][0],
                {"slot_id": SECOND, "item_id": DUST, "quantity": 1, "max_rank": 2},
                {"slot_id": third, "item_id": DUST, "quantity": 1, "previous_min_rank": 2},
                {"slot_id": fourth, "item_id": DUST, "quantity": 1, "previous_min_rank": 6},
            ]
        }
        with self.serve(bag=BAG, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            role = game.create_role("local", "RankedOrbit", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, DUST, 4))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 5 WHERE character_id = ?", (role,))
                database.execute("""
                    CREATE TABLE global_constellation_slots (
                        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
                        planet_id INTEGER NOT NULL,
                        slot_id INTEGER NOT NULL,
                        PRIMARY KEY (character_id, planet_id, slot_id)
                    )
                """)
                database.execute("INSERT INTO global_constellation_slots VALUES (?, ?, ?)", (role, PLANET_ID, FIRST))

        serve = partial(
            self.serve,
            bag=BAG,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, constellation=profile),
        )
        expected = [{1: FIRST, 2: 1, 3: 1}, {1: SECOND, 2: 0, 3: 1}, {1: third, 2: 0, 3: 0}, {1: fourth, 2: 0, 3: 0}]
        steps = [(SECOND, 1, 1), (third, 0, 0), (SECOND, 2, 1), (SECOND, 2, 0), (third, 1, 1), (fourth, 0, 0)]
        remaining = 4
        for restart in (False, True):
            with serve() as (web, game):
                _, ticket = self.ticket(web, fixture.TEST_KEY)
                with self.connect(game, ticket) as client, closing(web.connect()) as database:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    self.read_scene(client, role, level=5, config={587: 0, 1463: 1})
                    client.send(10276, integer(1, 1))
                    self.take(client, 11606)
                    initial_stacks = 1 if restart else 2
                    observed = sum(dict(scalar_fields(self.take(client, 10408)[3]))[4] for _ in range(initial_stacks))
                    self.assertEqual(observed, remaining)
                    self.assertEqual(self.slots(client), expected)
                    self.take(client, 12432)
                    if restart:
                        break
                    for slot, rank, success in steps:
                        with self.subTest(slot=slot, rank=rank, success=success):
                            payload = integer(1, slot) + integer(2, 0)
                            sequence = client.sequence
                            client.send(12411, payload)
                            if success:
                                self.take(client, 10408)
                                remaining -= 1
                                row = next(row for row in expected if row[1] == slot)
                                row[2] = rank
                                if rank == 2:
                                    expected[2][3] = 1
                                self.assertEqual(self.slots(client), expected)
                            self.assertEqual(self.take(client, 10444), {1: success, 2: slot})
                            replay = slot == SECOND and rank == 1
                            if replay:
                                client.sequence = sequence
                                client.send(12411, payload)
                            self.flush_commands(client)
                            if replay:
                                self.assertEqual(
                                    database.execute(
                                        "SELECT rank FROM global_constellation_slots WHERE character_id = ? AND slot_id = ?",
                                        (role, slot),
                                    ).fetchone()[0],
                                    1,
                                )
                            self.assertEqual(
                                database.execute(
                                    "SELECT SUM(quantity) FROM global_bag WHERE character_id = ? AND item_id = ?",
                                    (role, DUST),
                                ).fetchone()[0],
                                remaining,
                            )

    def test_invalid_rank_settings_are_rejected(self):
        """Reject ranks outside the profile contract without starting a server."""
        cases = [("max_rank", value) for value in (0, 3, True)]
        cases += [("previous_min_rank", value) for value in (0, -1, True)]
        for key, value in cases:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                Constellation.parse(
                    PROFILE | {"slots": [PROFILE["slots"][0], PROFILE["slots"][1] | {key: value}]}, parse_bag(BAG)
                )

    def test_paid_shimmer_spends_silver_and_material_with_the_rank(self):
        """Reject insufficient silver and roll back all writes on a rank failure."""
        slot = {"slot_id": FIRST, "item_id": DUST, "quantity": 1, "max_rank": 2, "silver_cost": 2000}
        profile = PROFILE | {"slots": [slot]}
        factory = partial(GlobalGameServer, constellation=profile)
        payload = integer(1, FIRST) + integer(2, 0)
        with self.serve(bag=BAG, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (web, game):
            role = game.create_role("local", "PaidOrbit", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, DUST, 2))
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                with database:
                    database.execute("UPDATE global_role_stats SET level = 5 WHERE character_id = ?", (role,))
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.read_scene(client, role, level=5, config={587: 0, 1463: 1})
                client.send(10276, integer(1, 1))
                self.take(client, 11606)
                initial_stack = dict(scalar_fields(self.take(client, 10408)[3]))
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.assertEqual(self.slots(client), [{1: FIRST, 2: 0, 3: 1}])
                self.take(client, 12432)

                before = tuple(database.iterdump())
                client.send(12411, payload)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: FIRST})
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)
                with database:
                    save_wallet_balance(database, role, SILVER_COIN, 4000)

                client.send(12411, payload)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3])), initial_stack | {4: 1})
                self.assertEqual(self.take(client, 12432), {1: role, 10: 2000})
                self.assertEqual(self.slots(client), [{1: FIRST, 2: 1, 3: 1}])
                self.assertEqual(self.take(client, 10444), {1: 1, 2: FIRST})
                self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), 2000)

                with database:
                    database.execute("""
                        CREATE TRIGGER reject_paid_rank BEFORE UPDATE ON global_constellation_slots
                        BEGIN SELECT RAISE(IGNORE); END
                    """)
                before = tuple(database.iterdump())
                client.send(12411, payload)
                self.assertEqual(self.take(client, 10444), {1: 0, 2: FIRST})
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)
                with database:
                    database.execute("DROP TRIGGER reject_paid_rank")

                client.send(12411, payload)
                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 0)
                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                self.assertEqual(self.slots(client), [{1: FIRST, 2: 2, 3: 1}])
                self.assertEqual(self.take(client, 10444), {1: 1, 2: FIRST})
                self.assertEqual(wallet_balance(database, role, SILVER_COIN, None), 0)

    def test_paid_hn2_requires_saved_hn1_rank_six(self):
        """Keep HN2 closed at HN1 +5 and persist its paid first rank at +6."""
        profile = PROFILE | {
            "slots": [
                PROFILE["slots"][0],
                {"slot_id": SECOND, "item_id": CHIP, "quantity": 1, "previous_min_rank": 6, "silver_cost": 2000},
            ]
        }
        serve = partial(
            self.serve,
            bag=BAG,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, constellation=profile),
        )
        cases = {}
        for reentry in (False, True):
            with serve() as (web, game):
                if not reentry:
                    for previous_rank, name in ((5, "OrbitFive"), (6, "OrbitSix")):
                        role = game.create_role("local", name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                        cases[previous_rank] = role
                        self.assertTrue(game.grant_item("local", role, CHIP, 1))
                        with closing(web.connect()) as database, database:
                            database.execute("UPDATE global_role_stats SET level = 5 WHERE character_id = ?", (role,))
                            database.execute(
                                "INSERT INTO global_constellation_slots VALUES (?, ?, ?, ?)",
                                (role, PLANET_ID, FIRST, previous_rank),
                            )
                            save_wallet_balance(database, role, SILVER_COIN, 2000)

                for previous_rank, role in cases.items():
                    with self.subTest(previous_rank=previous_rank, reentry=reentry):
                        unlocked = int(previous_rank == 6)
                        bought = reentry and unlocked
                        _, ticket = self.ticket(web, fixture.TEST_KEY)
                        with self.connect(game, ticket) as client, closing(web.connect()) as database:
                            self.take(client, 10003)
                            client.send(11271, integer(1, role))
                            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                            self.read_scene(client, role, level=5, config={587: 0, 1463: 1})
                            client.send(10276, integer(1, 1))
                            self.take(client, 11606)
                            if not bought:
                                stack = dict(scalar_fields(self.take(client, 10408)[3]))
                                self.assertEqual((stack[1], stack[4]), (CHIP, 1))
                            self.assertEqual(self.take(client, 12432), {1: role, 10: 0 if bought else 2000})
                            expected = [{1: FIRST, 2: previous_rank, 3: 1}, {1: SECOND, 2: int(bought), 3: unlocked}]
                            self.assertEqual(self.slots(client), expected)
                            self.take(client, 12432)
                            if reentry:
                                continue
                            before = tuple(database.iterdump())
                            client.send(12411, integer(1, SECOND) + integer(2, 0))
                            if unlocked:
                                self.assertEqual(dict(scalar_fields(self.take(client, 10408)[3]))[4], 0)
                                self.assertEqual(self.take(client, 12432), {1: role, 10: 0})
                                expected[1][2] = 1
                                self.assertEqual(self.slots(client), expected)
                            self.assertEqual(self.take(client, 10444), {1: unlocked, 2: SECOND})
                            self.flush_commands(client)
                            if not unlocked:
                                self.assertEqual(tuple(database.iterdump()), before)

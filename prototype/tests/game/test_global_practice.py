"""Exercise the authored Practice profile over the local Global TCP listener."""

import json
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path
from unittest.mock import patch

import test_global_game as fixture
from loopback_client import assert_game_config
from protocol.fixture_fields import blob, integer, scalar_fields

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_practice import Breakthrough, ensure_practice_schema, node_rank, parse_nodes

NODE = 70123
PROFILE = {"node_id": NODE, "min_level": 4, "silver_cost": 37, "luck_bonus": 13}
STATS = fixture.LAB_STARTING_STATS
UPGRADE = integer(1, NODE)
PROMOTED = UPGRADE + integer(2, 1)


class GlobalPracticeTest(unittest.TestCase):
    """Run isolated Practice scenarios using the existing game fixture."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    def replies(self, client):
        """Collect application responses until the server confirms the heartbeat.

        Args:
            client: Active game client.

        Returns:
            Ordered pairs of command ID and payload bytes.
        """
        client.send(1)
        packets = []
        while (packet := client.receive()) is not None:
            if packet == (2, b""):
                return packets
            if packet[0] == 1:
                client.send(2)
            else:
                packets.append(packet)
        self.fail("TCP listener disconnected before acknowledging the heartbeat")

    def check_balance_and_luck(self, packets, role, silver, luck):
        """Check the changed live attributes by wire number.

        Args:
            packets: Application responses collected over TCP.
            role: Character receiving the balance and luck changes.
            silver: Expected silver balance.
            luck: Expected luck attribute.
        """
        attrs = {}
        for message, payload in packets:
            if message == 12432:
                fields = dict(scalar_fields(payload))
                self.assertEqual(fields[1], role)
                attrs.update(fields)
        self.assertEqual((attrs[10], attrs[55]), (silver, luck))

    def test_xiu_zhen_field_is_scoped_to_authored_role_and_survives_reentry(self):
        """Publish field 43 only for the configured role, including empty stats."""
        profile = {"xiu_zhen": {"role_id": 1, "level": 1}, "nodes": [PROFILE]}
        factory = partial(GlobalGameServer, practice=profile)
        with self.serve(starting_stats=STATS, game_factory=factory) as (web, game):
            _, target_ticket = self.ticket(web, fixture.TEST_KEY)
            _, other_ticket = self.ticket(web, fixture.OTHER_KEY)
            with (
                self.connect(game, target_ticket) as target,
                self.connect(game, other_ticket) as other,
                closing(web.connect()) as database,
            ):
                self.take(target, 10003)
                target_role = self.create(target, "TargetPractice")
                self.take(target, 12035)
                self.take_body(target, 11515)
                self.read_scene(target, target_role, include_config=False)
                self.take(other, 10003)
                other_role = self.create(other, "OtherPractice")
                self.take(other, 12035)
                self.take_body(other, 11515)
                self.read_scene(other, other_role, include_config=False)
                self.assertEqual((target_role, other_role), (1, 2))
                database.execute("DELETE FROM global_role_stats WHERE character_id = ?", (target_role,))

                target.send(10276, integer(1, 1))
                target_packets = self.replies(target)
                self.assertNotIn(12713, dict(target_packets))
                target_fields = [dict(scalar_fields(body)) for message, body in target_packets if message == 12432]
                self.assertIn({1: target_role, 43: 1}, target_fields)

                other.send(10276, integer(1, 1))
                other_packets = self.replies(other)
                other_fields = [dict(scalar_fields(body)) for message, body in other_packets if message == 12432]
                self.assertTrue(any(fields.get(1) == other_role for fields in other_fields))
                self.assertFalse(any(43 in fields for fields in other_fields))

            _, target_ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, target_ticket) as target:
                self.take(target, 10003)
                target.send(11271, integer(1, target_role))
                self.assertEqual(self.take(target, 12354), {1: 0, 2: target_role})
                self.take(target, 12035)
                self.take_body(target, 11515)
                self.read_scene(target, target_role, include_config=False)
                target.send(10276, integer(1, 1))
                packets = self.replies(target)
                self.assertIn(
                    {1: target_role, 43: 1},
                    [dict(scalar_fields(body)) for message, body in packets if message == 12432],
                )

    def test_xiu_zhen_cleared_scenes_precede_breakthrough_and_stay_scoped_to_the_role(self):
        """Publish configured completions on entry and re-entry without changing any progress."""
        profile = {
            "xiu_zhen": {"role_id": 1, "level": 19, "cleared_scenes": [139, 379]},
            "nodes": [PROFILE | {"breakthrough": {"stage": 19, "silver_cost": 7}}],
        }
        quest = {
            "mission_id": 4212,
            "scene_class": 11,
            "npc": {"data_id": 123, "position": list(fixture.SPAWN), "radius": 2},
            "action": {"complete_on_accept": True},
            "unlock_function": 130,
        }
        factory = partial(GlobalGameServer, practice=profile)
        cleared = b"".join(blob(1, integer(1, scene) + integer(2, 0)) for scene in (139, 379))

        def snapshots(client):
            """Read the authored scene completions and the breakthrough snapshot in wire order."""
            return [(message, body) for message, body in self.replies(client) if message in (12713, 10698)]

        with self.serve(starting_stats=STATS, game_factory=factory, quest=quest) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as target:
                self.take(target, 10003)
                target_role = self.create(target, "ClearedPractice")
                self.assertEqual(target_role, 1)
                first = snapshots(target)
                self.assertEqual([message for message, _ in first], [12713, 10698])
                self.assertEqual(first[0], (12713, cleared))

            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as other:
                self.take(other, 10003)
                self.assertEqual(self.create(other, "UnclearedPractice"), 2)
                self.assertEqual(snapshots(other), first[1:])

            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as target:
                self.take(target, 10003)
                target.send(11271, integer(1, target_role))
                self.take(target, 12354)
                self.assertEqual(snapshots(target), first)
                target.send(10276, integer(1, 1))
                self.assertEqual(dict(self.replies(target))[10433], integer(2, 1))
                target.send(10393, integer(1, 19))
                self.assertNotIn(12955, dict(self.replies(target)))
                with closing(web.connect()) as database:
                    for table in (
                        "global_practice_ranks",
                        "global_practice_breakthroughs",
                        "global_missions",
                        "global_wallet",
                    ):
                        self.assertEqual(database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_xiu_zhen_cleared_scene_ids_must_be_unique_positive_integers(self):
        """Reject invalid scene lists before enabling the Practice profile."""
        from pwm.game.global_practice import parse_profile

        unchanged = {"role_id": 1, "level": 19}
        self.assertEqual(
            parse_profile({"xiu_zhen": unchanged | {"cleared_scenes": []}, "nodes": [PROFILE]})[1], (1, 19)
        )
        for invalid in (None, {}, "139", [True], [0], [-1], [2**31], [139.0], [139, 139]):
            with self.subTest(cleared_scenes=invalid), self.assertRaises(ValueError):
                parse_profile(
                    {
                        "xiu_zhen": {"role_id": 1, "level": 19, "cleared_scenes": invalid},
                        "nodes": [PROFILE],
                    }
                )

    def test_practice_rejects_invalid_upgrades_and_restores_committed_rank(self):
        """Verify the Practice packets, atomic purchase, and re-entry state."""
        factory = partial(GlobalGameServer, practice=PROFILE)
        with self.serve(starting_stats=STATS, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "PracticeFixture")
                assert_game_config(self, client)
                self.assertEqual(self.take_body(client, 11515), b"")
                self.read_scene(client, role, include_config=False)

                database.execute("INSERT INTO global_wallet VALUES (?, 0, 100)", (role,))
                database.execute("UPDATE global_role_stats SET luck = 7 WHERE character_id = ?", (role,))
                before = tuple(database.iterdump())
                client.send(11710, UPGRADE)
                self.assertEqual(self.replies(client), [(10615, b""), (12261, b"")])
                self.assertEqual(tuple(database.iterdump()), before)

                client.send(10276, integer(1, 1))
                packets = self.replies(client)
                self.check_balance_and_luck(packets, role, 100, 7)
                self.assertFalse(any(43 in dict(scalar_fields(body)) for message, body in packets if message == 12432))
                client.send(11710, UPGRADE)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                database.execute("UPDATE global_role_stats SET level = 4, hp = 0 WHERE character_id = ?", (role,))
                denied = tuple(database.iterdump())
                client.send(11710, UPGRADE)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), denied)
                database.execute("UPDATE global_role_stats SET hp = max_hp WHERE character_id = ?", (role,))

                database.execute("UPDATE global_wallet SET balance = 36 WHERE character_id = ?", (role,))
                denied = tuple(database.iterdump())
                client.send(11710, UPGRADE)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), denied)
                database.execute("UPDATE global_wallet SET balance = 100 WHERE character_id = ?", (role,))
                funded = tuple(database.iterdump())
                for payload in (integer(1, NODE + 1), UPGRADE * 2, b"\x08", blob(1, b"x"), integer(1, 2**31)):
                    with self.subTest(payload=payload):
                        client.send(11710, payload)
                        self.assertEqual(self.replies(client), [])
                        self.assertEqual(tuple(database.iterdump()), funded)
                database.execute("""
                    CREATE TRIGGER reject_practice BEFORE INSERT ON global_practice_ranks
                    BEGIN SELECT RAISE(ABORT, 'fixture rejects rank'); END
                """)
                denied = tuple(database.iterdump())
                client.send(11710, UPGRADE)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), denied)
                database.execute("DROP TRIGGER reject_practice")

                client.send(11710, UPGRADE)
                packets = self.replies(client)
                self.assertEqual([body for message, body in packets if message == 10377], [PROMOTED])
                self.check_balance_and_luck(packets, role, 63, 20)
                self.assertEqual(tuple(database.execute("SELECT balance FROM global_wallet").fetchone()), (63,))
                self.assertEqual(tuple(database.execute("SELECT luck FROM global_role_stats").fetchone()), (7,))
                committed = tuple(database.iterdump())
                client.send(11710, UPGRADE)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), committed)

            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                assert_game_config(self, client)
                self.assertEqual(self.take_body(client, 11515), blob(1, PROMOTED))
                self.read_scene(client, role, level=4, include_config=False)
                client.send(10276, integer(1, 1))
                client.send(12356)
                packets = self.replies(client)
                self.check_balance_and_luck(packets, role, 63, 20)
                role_view = next(body for message, body in packets if message == 10333)
                self.assertEqual(dict(scalar_fields(dict(scalar_fields(role_view))[1]))[104], 20)

    def test_inspired_nodes_enforce_gates_charge_once_and_restore_snapshot(self):
        """Buy the three source nodes once and restore their 11515 snapshot.

        Prepare the earlier story turn-in independently so the wire test can
        exercise both sides of the purchase gate without the trial renderer.
        """
        path = (
            Path(__file__).resolve().parents[3]
            / "experiments"
            / "progression_profiles"
            / "global-17990-inspired-blademaster.json"
        )
        factory = partial(GlobalGameServer, practice=json.loads(path.read_text(encoding="utf-8")))
        snapshot = b"".join(blob(1, integer(1, node_id) + integer(2, 1)) for node_id in (5020, 5021, 5022))
        bag = BagProfile(4, {}, physical_attack_base=(42, 59))
        with self.serve(starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS, bag=bag, game_factory=factory) as (
            web,
            game,
        ):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "InspiredPractice", profession=4)
                self.take(client, 12035)
                self.assertEqual(self.take_body(client, 11515), b"")
                self.read_scene(client, role, include_config=False)
                database.execute("UPDATE global_role_stats SET level = 9 WHERE character_id = ?", (role,))
                database.execute("INSERT INTO global_wallet VALUES (?, 0, 17858)", (role,))
                client.send(10276, integer(1, 1))
                self.replies(client)

                client.send(11710, integer(1, 5020))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(
                    database.execute("SELECT balance FROM global_wallet WHERE character_id = ?", (role,)).fetchone()[0],
                    17858,
                )

                database.execute(
                    "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 2273, 3)", (role,)
                )
                database.execute("UPDATE global_roles SET profession = 2 WHERE character_id = ?", (role,))
                client.send(11710, integer(1, 5020))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(
                    database.execute("SELECT balance FROM global_wallet WHERE character_id = ?", (role,)).fetchone()[0],
                    17858,
                )
                database.execute("UPDATE global_roles SET profession = 4 WHERE character_id = ?", (role,))
                for node_id in (5021, 5022):
                    client.send(11710, integer(1, node_id))
                    self.assertEqual(self.replies(client), [])

                database.execute("""
                    CREATE TRIGGER ignore_practice_health BEFORE UPDATE OF max_hp ON global_role_stats
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                prior = tuple(database.iterdump())
                client.send(11710, integer(1, 5020))
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), prior)
                database.execute("DROP TRIGGER ignore_practice_health")

                for node_id, expected_balance, expected_attack in (
                    (5020, 16358, (42, 59)),
                    (5021, 14858, (42, 74)),
                    (5022, 13358, (57, 74)),
                ):
                    client.send(11710, integer(1, node_id))
                    packets = self.replies(client)
                    self.assertIn((10377, integer(1, node_id) + integer(2, 1)), packets)
                    self.assertEqual(
                        database.execute(
                            "SELECT balance FROM global_wallet WHERE character_id = ?", (role,)
                        ).fetchone()[0],
                        expected_balance,
                    )
                    self.assertEqual(game.physical_attack_report(role)["effective"], expected_attack)
                    maximum_hp = dict(
                        scalar_fields(
                            next(
                                body
                                for message, body in reversed(packets)
                                if message == 12432 and 5 in dict(scalar_fields(body))
                            )
                        )
                    )
                    self.assertEqual((maximum_hp[2], maximum_hp[5]), (328, 357))

                committed = tuple(database.iterdump())
                for node_id in (5020, 5021, 5022):
                    client.send(11710, integer(1, node_id))
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), committed)

            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.take(client, 12035)
                self.assertEqual(self.take_body(client, 11515), snapshot)
                self.read_scene(client, role, level=9, include_config=False)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(12356)
                properties = dict(scalar_fields(self.take(client, 10333)[1]))
                self.assertEqual((properties[6], properties[7], properties[67], properties[68]), (328, 357, 57, 74))
                client.send(11710, integer(1, 5021))
                self.assertEqual(self.replies(client), [])

    def test_practice_breakthrough_is_separate_atomic_and_restored(self):
        """Check breakthrough eligibility, wire state and persistence over TCP."""
        stage, cost = 67, 19
        requested = integer(1, stage)
        closed = blob(1, requested + integer(2, 0) + integer(3, 0) + integer(4, 0))
        opened = blob(1, requested + integer(2, 1) + integer(3, 0) + integer(4, 100))
        completed = blob(1, requested + integer(2, 1) + integer(3, 1) + integer(4, 0))
        success = requested + integer(2, 2) + integer(3, 0) + integer(4, NODE)
        profile = PROFILE | {"breakthrough": {"stage": stage, "silver_cost": cost, "luck_bonus": 9}}
        serve = partial(self.serve, starting_stats=STATS, game_factory=partial(GlobalGameServer, practice=profile))

        def displayed_luck(client):
            """Read luck through the existing self-role attribute response.

            Args:
                client: Connected TCP client reading its selected character.

            Returns:
                The luck value published by the server.
            """
            client.send(12356)
            packets = self.replies(client)
            (view,) = [payload for message, payload in packets if message == 10333]
            return dict(scalar_fields(dict(scalar_fields(view))[1])).get(104)

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "PracticeThreshold")
                self.take(client, 12035)
                self.assertEqual(self.take_body(client, 11515), b"")
                self.assertEqual(self.take_body(client, 10698), closed)
                self.read_scene(client, role, include_config=False)
                database.execute("INSERT INTO global_wallet VALUES (?, 0, 100)", (role,))
                database.execute("UPDATE global_role_stats SET level = 4, luck = 7 WHERE character_id = ?", (role,))
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [(10615, b""), (12261, b"")])
                client.send(10276, integer(1, 1))
                self.check_balance_and_luck(self.replies(client), role, 100, 7)
                self.assertEqual(displayed_luck(client), 7)

                before = tuple(database.iterdump())
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                client.send(11710, UPGRADE)
                replies = self.replies(client)
                self.assertEqual(
                    [(message, body) for message, body in replies if message in (10377, 10481, 12955)],
                    [(10377, PROMOTED), (10481, opened)],
                )
                self.check_balance_and_luck(replies, role, 63, 20)
                self.assertEqual(displayed_luck(client), 20)

                database.execute("UPDATE global_wallet SET balance = ? WHERE character_id = ?", (cost - 1, role))
                before = tuple(database.iterdump())
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                self.assertEqual(displayed_luck(client), 20)
                database.execute("UPDATE global_wallet SET balance = 63 WHERE character_id = ?", (role,))
                before = tuple(database.iterdump())
                for bad_request in (UPGRADE, integer(1, stage + 1), requested * 2, b"\x08", blob(1, b"x")):
                    with self.subTest(payload=bad_request):
                        client.send(10393, bad_request)
                        self.assertEqual(self.replies(client), [])
                        self.assertEqual(tuple(database.iterdump()), before)

                database.execute("""
                    CREATE TRIGGER reject_breakthrough BEFORE INSERT ON global_practice_breakthroughs
                    BEGIN SELECT RAISE(IGNORE); END
                """)
                before = tuple(database.iterdump())
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), before)
                self.assertEqual(displayed_luck(client), 20)
                database.execute("DROP TRIGGER reject_breakthrough")

                client.send(10393, requested)
                self.assertEqual(
                    self.replies(client),
                    [
                        (12432, integer(1, role) + integer(10, 63 - cost)),
                        (10481, completed),
                        (12955, success),
                    ],
                )
                self.assertEqual(tuple(database.execute("SELECT balance FROM global_wallet").fetchone()), (44,))
                self.assertEqual(displayed_luck(client), 29)
                self.assertEqual(
                    [tuple(row) for row in database.execute("SELECT character_id, node_id FROM global_practice_ranks")],
                    [(role, NODE)],
                )
                committed = tuple(database.iterdump())
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(tuple(database.iterdump()), committed)
                self.assertEqual(displayed_luck(client), 29)

        with serve() as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.take(client, 12035)
                self.assertEqual(self.take_body(client, 11515), blob(1, PROMOTED))
                self.assertEqual(self.take_body(client, 10698), completed)
                self.read_scene(client, role, level=4, include_config=False)
                client.send(10276, integer(1, 1))
                self.check_balance_and_luck(self.replies(client), role, 44, 29)
                self.assertEqual(displayed_luck(client), 29)
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [])

            _, ticket = self.ticket(web, fixture.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                other = self.create(client, "PracticeVisitor")
                self.take(client, 12035)
                self.assertEqual(self.take_body(client, 11515), b"")
                self.assertEqual(self.take_body(client, 10698), closed)
                self.read_scene(client, other, include_config=False)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(10393, requested)
                self.assertEqual(self.replies(client), [])
                self.assertIsNone(displayed_luck(client))

    def test_pill_rule_defaults_to_full_charge_and_rejects_conflicting_effects(self):
        rule = {"stage": 2, "pill_id": 2075}
        self.assertEqual(Breakthrough.parse(rule).chance_per_pill, 100)
        for setting in (
            {"silver_cost": 3},
            {"chance_per_pill": 0},
            {"chance_per_pill": 101},
            {"chance_per_pill": True},
            {"pill_id": 0},
            {"required_mission": 8192},
        ):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                Breakthrough.parse(rule | setting)
        factory = partial(GlobalGameServer, practice=PROFILE | {"breakthrough": rule})
        bag = BagProfile(2, {2075: BagItem(10, True, wallet_credit=(0, 100))})
        with self.assertRaisesRegex(ValueError, "pill"):
            with self.serve(game_factory=factory, bag=bag, starting_stats=STATS):
                pass

    def test_charge_uses_one_pill_and_restores_the_configured_chance(self):
        stage = integer(1, 2)
        profile = PROFILE | {
            "breakthrough": {"stage": 2, "pill_id": 2075, "chance_per_pill": 60, "required_mission": 4212}
        }
        factory = partial(GlobalGameServer, practice=profile)
        bag = {"slots": 2, "items": {"2075": {"max_stack": 10, "bound": True}}}

        def state(chance, completed=False):
            return blob(1, stage + integer(2, 1) + integer(3, completed) + integer(4, chance))

        for phase in ("charge", "retry", "done"):
            with (
                self.serve(game_factory=factory, bag=bag, starting_stats=STATS) as (web, game),
                closing(web.connect()) as db,
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                if phase == "charge":
                    role = game.create_role("local", "PillPractice", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    self.assertTrue(game.grant_item("local", role, 2075, 4))
                    use = integer(1, 0) + integer(2, load_bag(db, role)[0].guid) + integer(3, 1)
                    with db:
                        db.execute("UPDATE global_role_stats SET level = 178")
                        db.execute(
                            "INSERT INTO global_practice_ranks (character_id, node_id) VALUES (?, ?)", (role, NODE)
                        )
                        db.execute(
                            "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 4212, 3)", (role,)
                        )
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                replies = dict(self.replies(client))
                self.assertEqual(replies[10698], state(60 if phase == "retry" else 0, phase == "done"))
                client.send(10276, integer(1, 1))
                self.replies(client)

                def charge():
                    client.send(10894, use)
                    return dict(self.replies(client)).get(10481)

                if phase == "charge":
                    self.assertIsNone(charge())
                    with db:
                        db.execute("UPDATE global_role_stats SET level = 179")
                        db.execute(
                            "UPDATE global_missions SET stage=2 WHERE character_id=? AND mission_id=4212", (role,)
                        )
                    self.assertIsNone(charge())
                    self.assertEqual(load_bag(db, role)[0].quantity, 4)
                    with db:
                        db.execute(
                            "UPDATE global_missions SET stage=3 WHERE character_id=? AND mission_id=4212", (role,)
                        )
                    client.send(10393, stage)
                    self.assertFalse(self.replies(client))
                    db.execute("""CREATE TRIGGER reject_pill BEFORE UPDATE ON global_bag
                                  BEGIN SELECT RAISE(IGNORE); END""")
                    before = tuple(db.iterdump())
                    self.assertIsNone(charge())
                    self.assertEqual(tuple(db.iterdump()), before)
                    db.execute("DROP TRIGGER reject_pill")
                    self.assertEqual(charge(), state(60))
                    self.assertEqual(load_bag(db, role)[0].quantity, 3)
                elif phase == "retry":
                    with db:
                        db.execute(
                            "UPDATE global_missions SET stage=2 WHERE character_id=? AND mission_id=4212", (role,)
                        )
                    before = tuple(db.iterdump())
                    client.send(10393, stage)
                    self.assertFalse(self.replies(client))
                    self.assertEqual(tuple(db.iterdump()), before)
                    with db:
                        db.execute(
                            "UPDATE global_missions SET stage=3 WHERE character_id=? AND mission_id=4212", (role,)
                        )
                    with patch("pwm.game.global_practice.randrange", return_value=60):
                        client.send(10393, stage)
                        self.assertEqual(self.replies(client), [(10481, state(0))])
                    self.assertEqual(charge(), state(60))
                    self.assertEqual(charge(), state(100))
                    self.assertIsNone(charge())
                    db.execute("""CREATE TRIGGER reject_win BEFORE INSERT ON global_practice_breakthroughs
                                  BEGIN SELECT RAISE(IGNORE); END""")
                    before = tuple(db.iterdump())
                    client.send(10393, stage)
                    self.assertFalse(self.replies(client))
                    self.assertEqual(tuple(db.iterdump()), before)
                    db.execute("DROP TRIGGER reject_win")
                    client.send(10393, stage)
                    packets = dict(self.replies(client))
                    self.assertEqual(packets[10481], state(0, True))
                    self.assertIn(12955, packets)
                    self.assertNotIn(12432, packets)
                else:
                    self.assertIsNone(charge())
                    client.send(10393, stage)
                    self.assertFalse(self.replies(client))
                    self.assertEqual(load_bag(db, role)[0].quantity, 1)
                    self.assertIsNone(
                        db.execute("SELECT 1 FROM global_wallet WHERE character_id=?", (role,)).fetchone()
                    )

    def test_native_first_breakthrough_opens_charges_and_restores_its_result(self):
        """Exercise Open, Charge Power and Promote with their separate packets."""
        stage = integer(1, 19)
        charge = stage + integer(2, 0)
        previous = PROFILE | {
            "node_id": NODE - 1,
            "breakthrough": {"stage": 17, "pill_id": 2075, "required_mission": 4212, "native": True},
        }
        oneness = PROFILE | {
            "breakthrough": {
                "stage": 19,
                "pill_id": 2075,
                "required_mission": 4212,
                "native": True,
                "previous_stage": 17,
            },
        }
        quest = {
            "mission_id": 4212,
            "scene_class": 11,
            "npc": {"data_id": 123, "position": list(fixture.SPAWN), "radius": 2},
            "action": {"complete_on_accept": True},
            "unlock_function": 130,
            "unlock_function_min_level": 179,
        }
        bag = {"slots": 2, "items": {"2075": {"max_stack": 10, "bound": True}}}
        serve = partial(
            self.serve,
            game_factory=partial(GlobalGameServer, practice=[previous, oneness]),
            bag=bag,
            quest=quest,
            starting_stats=STATS,
        )

        def state(opened, level, chance):
            """Encode the expected Open flag, breakthrough level and chance."""
            return blob(1, stage + integer(2, opened) + integer(3, level) + integer(4, chance))

        previous_state = blob(1, integer(1, 17) + integer(2, 1) + integer(3, 2) + integer(4, 0))

        def setup_role(game, database):
            """Prepare the branch after the ordinary rank and the feature quest."""
            role = game.create_role("local", "NativeBreak", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            self.assertTrue(game.grant_item("local", role, 2075, 2))
            with database:
                database.execute("UPDATE global_role_stats SET level=179 WHERE character_id=?", (role,))
                database.executemany(
                    "INSERT INTO global_practice_ranks (character_id, node_id) VALUES (?, ?)",
                    ((role, NODE - 1), (role, NODE)),
                )
                database.execute("INSERT INTO global_practice_breakthroughs VALUES (?, ?, 17)", (role, NODE - 1))
                database.execute(
                    "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 4212, 3)", (role,)
                )
            return role

        for expected in (state(0, 0, 0), state(1, 1, 0), state(1, 2, 0)):
            with (
                serve() as (web, game),
                closing(web.connect()) as db,
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                if expected == state(0, 0, 0):
                    role = setup_role(game, db)
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(dict(self.replies(client))[10698], previous_state + expected)
                client.send(10276, integer(1, 1))
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10433])), {1: 130, 2: 1})
                if expected == state(0, 0, 0):
                    with db:
                        db.execute(
                            "UPDATE global_missions SET stage=2 WHERE character_id=? AND mission_id=4212", (role,)
                        )
                    client.send(12018, stage)
                    self.assertEqual(self.replies(client), [])
                    with db:
                        db.execute(
                            "UPDATE global_missions SET stage=3 WHERE character_id=? AND mission_id=4212", (role,)
                        )
                        db.execute(
                            "DELETE FROM global_practice_breakthroughs WHERE character_id=? AND stage=17", (role,)
                        )
                    client.send(12018, stage)
                    self.assertEqual(self.replies(client), [])
                    with db:
                        db.execute("INSERT INTO global_practice_breakthroughs VALUES (?, ?, 17)", (role, NODE - 1))
                    client.send(10508, charge)
                    self.assertEqual(self.replies(client), [])
                    client.send(12018, stage)
                    self.assertEqual(dict(self.replies(client))[10481], state(1, 1, 0))
                    self.assertEqual(load_bag(db, role)[0].quantity, 2)
                elif expected == state(1, 1, 0):
                    use = integer(1, 0) + integer(2, load_bag(db, role)[0].guid) + integer(3, 1)
                    client.send(10894, use)
                    self.assertEqual(self.replies(client), [])
                    with db:
                        db.execute(
                            "CREATE TRIGGER reject_native_charge BEFORE UPDATE ON global_bag "
                            "BEGIN SELECT RAISE(IGNORE); END"
                        )
                    client.send(10508, charge)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(load_bag(db, role)[0].quantity, 2)
                    with db:
                        db.execute("DROP TRIGGER reject_native_charge")
                    client.send(10508, stage + integer(2, 99))
                    packets = dict(self.replies(client))
                    self.assertEqual(packets[10481], state(1, 1, 100))
                    self.assertEqual(dict(scalar_fields(packets[12955])), {1: 19, 2: 1, 3: 0})
                    client.send(10393, stage)
                    packets = dict(self.replies(client))
                    self.assertEqual(packets[10481], state(1, 2, 0))
                    self.assertEqual(dict(scalar_fields(packets[12955])), {1: 19, 2: 2, 3: 0, 4: NODE})
                else:
                    client.send(10393, stage)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(load_bag(db, role)[0].quantity, 1)

    def test_pill_breakthrough_selects_a_configured_node_and_opens_next_stage(self):
        """Keep ordered stage completion and its selected node across entry."""
        other = NODE + 1
        config = [
            PROFILE,
            (
                PROFILE
                | {
                    "node_id": other,
                    "breakthroughs": [
                        {"stage": 2, "pill_id": 2075, "candidate_node_ids": [other, NODE], "luck_bonus": 5},
                        {"stage": 3, "pill_id": 2076, "candidate_node_ids": [NODE], "luck_bonus": 7},
                    ],
                }
            ),
        ]
        factory = partial(GlobalGameServer, practice=config)
        bag = {"slots": 2, "items": {str(pill): {"max_stack": 10, "bound": True} for pill in (2075, 2076)}}

        def state(stage, *, learned=True, completed=False, chance=0):
            """Encode the stage and its independently expected snapshot values."""
            return blob(1, integer(1, stage) + integer(2, learned) + integer(3, completed) + integer(4, chance))

        for phase in ("first stage", "next stage", "completed"):
            with (
                self.serve(game_factory=factory, bag=bag, starting_stats=STATS) as (web, game),
                closing(web.connect()) as db,
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                if phase == "first stage":
                    role = game.create_role("local", "PillSequence", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
                    for pill in (2075, 2076):
                        self.assertTrue(game.grant_item("local", role, pill, 2))
                    uses = {
                        stack.item_id: integer(1, 0) + integer(2, stack.guid) + integer(3, 1)
                        for stack in load_bag(db, role).values()
                    }
                    with db:
                        db.execute("UPDATE global_role_stats SET level=179, luck=7 WHERE character_id=?", (role,))
                        db.execute("INSERT INTO global_wallet VALUES (?, 0, 100)", (role,))
                        db.execute(
                            "INSERT INTO global_practice_ranks (character_id, node_id) VALUES (?, ?)", (role, other)
                        )
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                expected = {
                    "first stage": state(2, learned=False) + state(3, learned=False),
                    "next stage": state(2, completed=True) + state(3),
                    "completed": state(2, completed=True) + state(3, completed=True),
                }
                self.assertEqual(dict(self.replies(client))[10698], expected[phase])
                client.send(10276, integer(1, 1))
                self.replies(client)

                def send(message, payload):
                    """Collect post-action packets for the selected role."""
                    client.send(message, payload)
                    return dict(self.replies(client))

                if phase == "first stage":
                    self.assertEqual(send(10894, uses[2075]), {})
                    self.assertEqual(send(11710, UPGRADE)[10481], state(2))
                    self.assertEqual(send(10894, uses[2076]), {})
                    self.assertEqual(send(10393, integer(1, 3)), {})
                    self.assertEqual(send(10894, uses[2075])[10481], state(2, chance=100))
                    with patch("pwm.game.global_practice.choice", side_effect=lambda candidates: candidates[-1]):
                        result = send(10393, integer(1, 2))
                    self.assertEqual(result[10481], state(2, completed=True) + state(3))
                    self.assertEqual(result[12955], integer(1, 2) + integer(2, 2) + integer(3, 0) + integer(4, NODE))
                elif phase == "next stage":
                    self.assertEqual(send(10894, uses[2075]), {})
                    self.assertEqual(send(10393, integer(1, 2)), {})
                    self.assertEqual(send(10894, uses[2076])[10481], state(3, chance=100))
                    result = send(10393, integer(1, 3))
                    self.assertEqual(result[10481], state(3, completed=True))
                    self.assertEqual(result[12955], integer(1, 3) + integer(2, 2) + integer(3, 0) + integer(4, NODE))
                else:
                    for stage, pill in ((2, 2075), (3, 2076)):
                        self.assertEqual(send(10894, uses[pill]), {})
                        self.assertEqual(send(10393, integer(1, stage)), {})
                    self.assertEqual(
                        {stack.item_id: stack.quantity for stack in load_bag(db, role).values()}, {2075: 1, 2076: 1}
                    )
                    persisted = db.execute("SELECT node_id, stage FROM global_practice_breakthroughs ORDER BY stage")
                    self.assertEqual([tuple(row) for row in persisted], [(NODE, 2), (NODE, 3)])
                    stats = dict(scalar_fields(dict(scalar_fields(send(12356, b"")[10333]))[1]))
                    self.assertEqual(stats[104], 45)

    def test_sequence_recognizes_completion_from_a_single_node_profile(self):
        """Keep legacy progress when the owner is absent from the new candidate list."""
        other = NODE + 1
        config = [
            PROFILE
            | {
                "breakthroughs": [
                    {"stage": 2, "silver_cost": 10, "candidate_node_ids": [other]},
                    {"stage": 3, "silver_cost": 10},
                ]
            },
            PROFILE | {"node_id": other},
        ]
        factory = partial(GlobalGameServer, practice=config)
        with (
            self.serve(game_factory=factory, starting_stats=STATS) as (web, game),
            closing(web.connect()) as db,
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            role = game.create_role("local", "LegacyPractice", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with db:
                db.execute("UPDATE global_role_stats SET level=179 WHERE character_id=?", (role,))
                db.execute("INSERT INTO global_wallet VALUES (?, 0, 100)", (role,))
                db.executemany(
                    "INSERT INTO global_practice_ranks (character_id, node_id) VALUES (?, ?)",
                    [(role, NODE), (role, other)],
                )
                db.execute("INSERT INTO global_practice_breakthroughs VALUES (?, ?, 2)", (role, NODE))
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            snapshot = dict(self.replies(client))[10698]
            self.assertEqual(
                snapshot,
                blob(1, integer(1, 2) + integer(2, 1) + integer(3, 1) + integer(4, 0))
                + blob(1, integer(1, 3) + integer(2, 1) + integer(3, 0) + integer(4, 100)),
            )
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(10393, integer(1, 2))
            self.assertEqual(self.replies(client), [])
            (balance,) = db.execute("SELECT balance FROM global_wallet WHERE character_id=?", (role,)).fetchone()
            self.assertEqual(balance, 100)

    def test_unconfigured_server_ignores_practice_packet(self):
        """Verify the same wire request leaves an ordinary profile unchanged."""
        with self.serve(starting_stats=STATS) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "OrdinaryFixture")
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                startup = self.replies(client)
                self.assertNotIn(11515, [message for message, _ in startup])
                self.assertNotIn(10698, [message for message, _ in startup])
                before = tuple(database.iterdump())
                for message, payload in ((11710, UPGRADE), (10393, integer(1, 67))):
                    client.send(message, payload)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)

    def test_multi_rank_prerequisites_and_breakthrough_require_full_rank(self):
        """Check next-rank costs, full prerequisites, repeat and entry persistence."""
        first, second = NODE, NODE + 1
        nodes = [
            {
                "node_id": first,
                "min_level": 4,
                "ranks": [{"silver_cost": 10, "bonus": {"max_hp": 2}}, {"silver_cost": 20, "bonus": {"max_hp": 3}}],
                "breakthrough": {"stage": 1, "silver_cost": 5},
            },
            {"node_id": second, "min_level": 4, "silver_cost": 7, "prerequisite_id": first, "prerequisite_rank": 2},
        ]
        parsed = parse_nodes(nodes)
        self.assertEqual(parsed[first].bonus_for_rank(2), {"max_hp": 5})
        factory = partial(GlobalGameServer, practice=nodes)
        with self.serve(starting_stats=STATS, game_factory=factory) as (web, game):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as db:
                self.take(client, 10003)
                role = self.create(client, "PracticeRanks")
                self.take(client, 12035)
                self.take_body(client, 11515)
                self.take_body(client, 10698)
                self.read_scene(client, role, include_config=False)
                db.execute("UPDATE global_role_stats SET level=4 WHERE character_id=?", (role,))
                db.execute("INSERT INTO global_wallet VALUES (?, 0, 100)", (role,))
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(11710, integer(1, first))
                packets = self.replies(client)
                self.assertIn((10377, integer(1, first) + integer(2, 1)), packets)
                self.assertEqual(node_rank(db, role, first), 1)
                self.assertEqual(
                    db.execute("SELECT balance FROM global_wallet WHERE character_id=?", (role,)).fetchone()[0], 90
                )
                self.assertFalse(parsed[first].breakthroughs[0].eligible(db, {"id": role, "hp": 1, "level": 4}))
                client.send(11710, integer(1, second))
                self.replies(client)
                self.assertEqual(node_rank(db, role, second), 0)
                client.send(11710, integer(1, first))
                packets = self.replies(client)
                self.assertIn((10377, integer(1, first) + integer(2, 2)), packets)
                self.assertEqual(node_rank(db, role, first), 2)
                self.assertEqual(
                    db.execute("SELECT balance FROM global_wallet WHERE character_id=?", (role,)).fetchone()[0], 70
                )
                self.assertTrue(parsed[first].breakthroughs[0].eligible(db, {"id": role, "hp": 1, "level": 4}))
                client.send(11710, integer(1, first))
                self.replies(client)
                self.assertEqual(node_rank(db, role, first), 2)
                client.send(11710, integer(1, second))
                self.replies(client)
                self.assertEqual(node_rank(db, role, second), 1)
            with self.serve(starting_stats=STATS, game_factory=factory) as (web, game):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.take(client, 12035)
                    payload = self.take_body(client, 11515)
                    self.assertIn(blob(1, integer(1, first) + integer(2, 2)), payload)

    def test_migrate_legacy_rank_schema(self):
        """Preserve old purchases as rank one across repeated migration."""
        import sqlite3

        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(
                "CREATE TABLE global_practice_ranks (character_id INTEGER, node_id INTEGER, "
                "PRIMARY KEY(character_id, node_id))"
            )
            db.execute("INSERT INTO global_practice_ranks VALUES (1, 42)")
            ensure_practice_schema(db)
            ensure_practice_schema(db)
            self.assertEqual(node_rank(db, 1, 42), 1)
            self.assertEqual(node_rank(db, 1, 43), 0)

    def test_invalid_rank_profiles_are_rejected(self):
        base = {"node_id": NODE, "min_level": 4}
        for change in (
            {"ranks": []},
            {"ranks": [{"silver_cost": 0}]},
            {"ranks": [{"silver_cost": 1}], "silver_cost": 2},
            {"silver_cost": 1, "prerequisite_rank": 2},
            {"silver_cost": 1, "prerequisite_id": NODE + 1, "prerequisite_rank": 2},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_nodes([base | change, {"node_id": NODE + 1, "min_level": 4, "silver_cost": 1}])

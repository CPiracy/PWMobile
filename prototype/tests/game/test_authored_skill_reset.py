"""Verify an authored ordinary skill reset over the local TCP service."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as game_tests
from protocol.examples import example_body

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

SKILL = 875701
RANK_TWO = 875702
OTHER = 875901
BASIC = 875801
ITEM = 739501
TARGET = 227950
SCENE = Scene(739500, (3.0, 5.0, 9.0), npcs=(SceneNpc(TARGET, 739502, (4.0, 5.0, 9.0), 1, 2),))
EFFECT = {"damage": 3, "radius": 2.5, "cooldown_ms": 1000}
BAG = {"slots": 2, "items": {str(ITEM): {"max_stack": 3, "bound": True}}}
COMBAT = {
    "attacks": [dict(EFFECT, profession=1, skill_id=BASIC, min_level=1)],
    "targets": [{"scene_class": SCENE.class_id, "server_id": TARGET, "hp": 30}],
    "skill_bar": [
        {
            "profession": 1,
            "known_skills": [SKILL, OTHER],
            "editable_slots": [2],
            "default_slots": {"1": OTHER},
            "attack_skills": {str(SKILL): EFFECT},
            "practice_upgrades": {
                str(SKILL): {
                    "silver_cost": 7,
                    "spirit_cost": 5,
                    "requires_learning": True,
                    "rank_two_skill_id": RANK_TWO,
                    "effect": dict(EFFECT, damage=7),
                }
            },
            "reset_item_id": ITEM,
        }
    ],
}


class AuthoredSkillResetTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take

    def replies(self, client):
        """Return the game packets sent before a heartbeat response.

        Args:
            client: Authenticated loopback TCP client.

        Returns:
            Application messages in their arrival order.
        """
        client.send(1)
        messages = []
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet == (1, b""):
                client.send(2)
            else:
                messages.append(packet)
        return messages

    def enter(self, client, role):
        """Confirm the selected role's scene and collect its saved skill state.

        Args:
            client: Authenticated loopback client for the selected role.
            role: Character GUID.

        Returns:
            Packets published when the client acknowledges its scene.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.take(client, 12035)
        self.assertEqual(self.take(client, 10954)[1], SCENE.class_id)
        self.take(client, 12507)
        client.send(10276, integer(1, 1))
        return self.replies(client)

    def assert_skills(self, messages, skill, rank, slot):
        """Check the active skill ID, known ranks, and whole saved skill bar.

        Args:
            messages: Packets from a skill operation or scene acknowledgement.
            skill: Expected outward ID of the trained skill.
            rank: Expected level of the trained skill.
            slot: Expected skill ID or empty marker in the edited slot.
        """
        (skills,) = [payload for message, payload in messages if message == 11754]
        fields = list(scalar_fields(skills))
        self.assertEqual([value for tag, value in fields if tag == 1], [BASIC, skill, OTHER])
        self.assertEqual([value for tag, value in fields if tag == 7], [1, rank, 1])
        (slots,) = [payload for message, payload in messages if message == 12914]
        self.assertEqual(
            list(scalar_fields(slots)), [(1, value) for value in (BASIC, OTHER, slot, *([2**64 - 1] * 25))]
        )

    def assert_balances(self, game, role, *, tokens, silver, spirit):
        """Check the backing bag, silver wallet, and Spirit together after a reset attempt.

        Args:
            game: Open local game service.
            role: Selected role whose balances are checked.
            tokens: Expected count of the authored reset item.
            silver: Expected silver total.
            spirit: Expected Spirit total.
        """
        with closing(game.world.connect()) as database:
            self.assertEqual(
                sum(stack.quantity for stack in load_bag(database, role).values() if stack.item_id == ITEM), tokens
            )
            self.assertEqual(wallet_balance(database, role, SILVER_COIN, 0), silver)
            self.assertEqual(
                database.execute("SELECT skill_soul FROM global_roles WHERE character_id = ?", (role,)).fetchone()[0],
                spirit,
            )

    def test_reset_restores_first_rank_keeps_the_binding_and_spends_one_item(self):
        """Persist the first-rank binding and keep the already paid balances."""
        serve = partial(self.serve, SCENE, combat=COMBAT, bag=BAG, starting_stats=game_tests.LAB_STARTING_STATS)
        with serve() as (web, game):
            role = game.create_role("local", "MeadowCartographer", {2: 0, 3: 1}, ())["id"]
            with closing(game.world.connect()) as database:
                save_wallet_balance(database, role, SILVER_COIN, 25)
                database.execute("UPDATE global_roles SET skill_soul = 12 WHERE character_id = ?", (role,))
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assert_skills(self.enter(client, role), SKILL - 1, 0, 2**64 - 1)
                client.send(11967, integer(1, SKILL - 1) + integer(2, 0))
                self.assert_skills(self.replies(client), SKILL, 1, 2**64 - 1)
                client.send(11967, integer(1, SKILL) + integer(2, 0))
                self.assert_skills(self.replies(client), RANK_TWO, 2, 2**64 - 1)
                client.send(10579, integer(1, 2) + integer(2, RANK_TWO))
                self.assertEqual(self.take(client, 12914, repeated=True)[2], (1, RANK_TWO))
                client.send(12384, example_body(12384, "reset_request"))
                self.assertEqual(self.replies(client), [])
                self.assert_balances(game, role, tokens=0, silver=18, spirit=7)

                self.assertTrue(game.grant_item("local", role, ITEM, 2))
                self.take(client, 10408)
                client.send(12384, integer(1, RANK_TWO))
                self.assertEqual(self.replies(client), [])
                self.assert_balances(game, role, tokens=2, silver=18, spirit=7)

                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_reset BEFORE DELETE ON global_practice_skill_ranks
                        BEGIN
                            SELECT RAISE(ABORT, 'fixture interrupted reset');
                        END
                    """)
                client.send(12384, example_body(12384, "reset_request"))
                self.assertIsNone(client.receive_before_disconnect())
                self.assert_balances(game, role, tokens=2, silver=18, spirit=7)
                with closing(game.world.connect()) as database:
                    database.execute("DROP TRIGGER reject_reset")
                    database.execute("DELETE FROM global_practice_skill_learns WHERE character_id = ?", (role,))

            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assert_skills(self.enter(client, role), RANK_TWO, 2, RANK_TWO)
                client.send(12384, example_body(12384, "reset_request"))
                messages = self.replies(client)
                self.assertEqual([message for message, _ in messages], [10408, 11754, 12914])
                self.assert_skills(messages, SKILL, 1, SKILL)
                self.assert_balances(game, role, tokens=1, silver=18, spirit=7)
                client.send(12384, example_body(12384, "reset_request"))
                self.assertEqual(self.replies(client), [])
                client.send(12890, integer(1, RANK_TWO) + integer(2, TARGET))
                self.assertEqual(self.replies(client), [])
                client.send(12890, integer(1, SKILL) + integer(2, TARGET))
                self.assertEqual(self.take(client, 10639)[1], SKILL)
                self.assertEqual(self.take(client, 10672), {1: TARGET, 2: 27})
                self.assertEqual(self.take(client, 10708), {1: TARGET, 2: 7, 3: 3})

        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assert_skills(self.enter(client, role), SKILL, 1, SKILL)
                self.assert_balances(game, role, tokens=1, silver=18, spirit=7)

"""Exercise party ground loot in two public lines of the same map."""

import unittest
from contextlib import ExitStack
from functools import partial

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer, scalar_fields
from sqlalchemy import select

from pwm.db.ground_items import Drop
from pwm.db.inventory import BagStack
from pwm.db.query import execute
from pwm.game import local_party
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import BagItem, BagProfile


class PublicLineLootTest(unittest.TestCase):
    """Use ready TCP roles and committed party membership for pickup checks."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_party_loot_cannot_cross_public_lines_and_remains_when_empty(self):
        """Keep both drops in their original lines even after the last role leaves."""
        scene = Scene(851401, (23, 0, 17), instance=42, extra_lines=1, party_ground_loot=True)
        item = 8577201
        bag = BagProfile(2, {item: BagItem(5, False, pickup_bound=True)})
        factory = partial(GlobalGameServer, scene_players=True)
        accounts = tuple(fixture.ACCOUNTS)

        with (
            self.serve(
                scene,
                bag=bag,
                game_factory=factory,
                starting_stats=fixture.LAB_STARTING_STATS,
                progression={"1": {"exp_required": 41, "stat_increases": {}}},
            ) as (web, game),
            ExitStack() as stack,
        ):
            players = []
            for index, key in enumerate(fixture.ACCOUNTS.values()):
                _, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, f"LinePicker{index}")
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.replies(client)
                players.append((role, client))
                for _, other in players[:-1]:
                    self.replies(other)
            (leader_id, leader), (member_id, member) = players
            with web.transaction(write=True) as db:
                party = local_party.create(db, leader_id)
                local_party.join(db, member_id, party)
                membership = local_party.party_for(db, member_id)["membership_id"]

            def switch(index, instance, visible=()):
                """Verify assignment and ground snapshot on a confirmed new line."""
                role, client = players[index]
                self.assertTrue(game.switch_public_line(accounts[index], role, instance))
                frames = self.replies(client)
                assignment = dict(scalar_fields(dict(frames)[10954]))
                self.assertEqual((assignment[1], assignment[2]), (scene.class_id, instance))
                client.send(10276, integer(1, 1))
                received = self.replies(client)
                announced = [dict(scalar_fields(body))[1] for opcode, body in received if opcode == 11292]
                self.assertEqual(announced, list(visible))
                self.replies(players[1 - index][1])

            def rows():
                """Read the committed drop identity, scope and quantity."""
                query = select(Drop.obj_id, Drop.scene_instance, Drop.quantity).order_by(Drop.obj_id)
                with web.transaction() as db:
                    return [tuple(row) for row in execute(db, query)]

            def attempt(obj_id, expected):
                """Check native pickup outcome while the member keeps its eligibility."""
                with web.transaction() as db:
                    self.assertEqual(local_party.party_for(db, member_id)["membership_id"], membership)
                member.send(10483, integer(1, obj_id))
                frames = self.replies(member)
                result = [dict(scalar_fields(body)) for opcode, body in frames if opcode == 12749]
                self.assertEqual(result, [{1: obj_id, 2: expected}])
                self.assertEqual(any(opcode == 10408 for opcode, _ in frames), expected == 0)

            self.assertTrue(game.grant_experience(accounts[1], member_id, 16))
            self.replies(member)
            primary = game.spawn_bag_drop(accounts[0], leader_id, item, 1, party=True)
            self.assertIsNotNone(primary)
            for _, client in players:
                self.assertEqual(self.take(client, 11292)[1], primary)
            switch(1, 43)
            attempt(primary, 1)
            self.assertEqual(rows(), [(primary, 42, 1)])

            switch(0, 43)
            self.assertEqual(rows(), [(primary, 42, 1)])
            secondary = game.spawn_bag_drop(accounts[0], leader_id, item, 1, party=True)
            self.assertIsNotNone(secondary)
            for _, client in players:
                self.assertEqual(self.take(client, 11292)[1], secondary)
            self.assertCountEqual(rows(), [(primary, 42, 1), (secondary, 43, 1)])

            switch(0, 42, (primary,))
            switch(1, 42, (primary,))
            self.assertCountEqual(rows(), [(primary, 42, 1), (secondary, 43, 1)])
            attempt(secondary, 1)
            self.assertCountEqual(rows(), [(primary, 42, 1), (secondary, 43, 1)])
            attempt(primary, 0)
            self.replies(leader)
            self.assertEqual(rows(), [(secondary, 43, 1)])

            switch(1, 43, (secondary,))
            attempt(secondary, 0)
            self.assertEqual(rows(), [])
            self.assertEqual(game.role(accounts[1], member_id)["experience"], 16)
            with web.transaction() as db:
                query = select(BagStack.item_id, BagStack.quantity).where(BagStack.character_id == member_id)
                self.assertEqual([tuple(row) for row in execute(db, query)], [(item, 2)])

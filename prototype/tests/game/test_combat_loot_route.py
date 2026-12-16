"""Exercise one contested outdoor encounter and its ground loot over TCP."""

import struct
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import partial
from threading import Barrier
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.protocol.global_wire import integer, scalar_fields


class CombatLootRouteTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_contested_final_hit_creates_one_loot_object_and_restores_both_awards(self):
        scene_id, actor, template, skill, item = range(9300, 9305)
        position = (1, 0, 0)
        scene = Scene(
            scene_id,
            (0, 0, 0),
            npcs=(SceneNpc(actor, template, position, 1, 2),),
            party_ground_loot=True,
            share_experience=True,
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 3, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [
                {
                    "scene_class": scene_id,
                    "server_id": actor,
                    "hp": 7,
                    "experience": 7,
                    "shared_respawn_ms": 60_000,
                    "victory_drop": {"item_id": item, "quantity": 2},
                }
            ],
        }
        serve = partial(
            self.serve,
            scene,
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
            bag=BagProfile(2, {item: BagItem(10, False, pickup_bound=True)}),
        )
        keys = (fixture.TEST_KEY, fixture.OTHER_KEY)
        attack = integer(1, skill) + integer(2, actor)
        now = 100

        def through(client, markers, packets=()):
            frames = list(packets)
            remaining = set(markers) - dict(frames).keys()
            while remaining:
                packet = client.receive()
                self.assertIsNotNone(packet, remaining)
                message, payload = packet
                if message == 1:
                    client.send(2)
                else:
                    remaining.discard(message)
                    frames.append(packet)
            return frames

        def enter(stack, keys, roles=()):
            players = []
            for index, key in enumerate(keys):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                self.take(client, 10003)
                if roles:
                    role = roles[index]
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                else:
                    role = self.create(client, f"OutdoorRace{index}")
                self.read_scene(client, role, class_id=scene_id)
                client.send(10276, integer(1, 1))
                players.append((role, client))
            return players

        def responses(packets, opcode):
            return [dict(scalar_fields(body)) for message, body in packets if message == opcode]

        def verify_experience(packets, role, expected):
            attributes = responses(packets, 12432)
            self.assertEqual([fields[9] for fields in attributes if fields.get(1) == role and 9 in fields], [expected])

        with (
            patch("pwm.api.local_world.time", lambda: now),
            patch("pwm.game.global_game.time_ns", lambda: now * 1_000_000_000),
            serve() as (web, game),
            ExitStack() as stack,
        ):
            players = enter(stack, keys)
            roles, clients = zip(*players, strict=True)
            for client in clients:
                initial = through(client, (10870,))
                npc = dict(scalar_fields(responses(initial, 10870)[0][1]))
                self.assertEqual((npc[1], npc[2], npc[12], npc[15]), (actor, template, 7, 7))
                self.assertEqual(tuple(struct.unpack("<f", npc[field])[0] for field in (3, 4, 5)), position)
                self.assertNotIn(11292, dict(initial))
            for attacker, hp in zip(clients, (4, 1), strict=True):
                attacker.send(12890, attack)
                for client in clients:
                    hit = through(client, (10672,))
                    self.assertEqual(responses(hit, 10672), [{1: actor, 2: hp}])
                    self.assertNotIn(11292, dict(hit))
            for client in clients:
                self.replies(client)

            now += 1
            ready = Barrier(len(clients), timeout=5)

            def finish(client):
                ready.wait()
                client.send(12890, attack)
                return self.replies(client)

            with ThreadPoolExecutor(max_workers=2) as workers:
                packets = list(workers.map(finish, clients))
            self.assertCountEqual([len(responses(frames, 10708)) for frames in packets], [0, 1])
            finisher = next(index for index, frames in enumerate(packets) if 10708 in dict(frames))
            owner, other = roles
            experience = {roles[finisher]: 4, roles[1 - finisher]: 3}
            for index, (role, client) in enumerate(players):
                markers = (11468, 11292) if role == owner else (11468,)
                packets[index] = through(client, markers, packets[index]) + self.replies(client)
                self.assertEqual(responses(packets[index], 11468), [{1: experience[role]}])
            self.assertNotIn(11292, dict(packets[1]))
            (drop,) = responses(packets[0], 11292)
            drop_id = drop[1]
            self.assertEqual((drop[2], drop[3], drop[7], drop[8]), (owner, item, 1, 2))
            self.assertEqual(tuple(struct.unpack("<f", drop[field])[0] for field in (4, 5, 6)), position)

        with patch("pwm.api.local_world.time", lambda: now), serve() as (web, game), ExitStack() as stack:
            now += 1
            players = enter(stack, keys, roles)
            for role, client in players:
                restored = self.replies(client)
                verify_experience(restored, role, experience[role])
                self.assertNotIn(10870, dict(restored))
                self.assertEqual(responses(restored, 11292), [drop] if role == owner else [])
                self.assertNotIn(10408, dict(restored))
            client_by_role = dict(players)
            for client in client_by_role.values():
                client.send(10483, integer(1, drop_id))
            denied = self.replies(client_by_role[other])
            self.assertEqual(responses(denied, 12749), [{1: drop_id, 2: 1}])
            self.assertNotIn(10408, dict(denied))
            picked = self.replies(client_by_role[owner])
            self.assertEqual(responses(picked, 12749), [{1: drop_id, 2: 0}])
            (update,) = responses(picked, 10408)
            stack_item = dict(scalar_fields(update[3]))
            self.assertGreater(stack_item.pop(2), 0)
            self.assertEqual(stack_item, {1: item, 3: 1, 4: 2})

        with patch("pwm.api.local_world.time", lambda: now), serve() as (web, game), ExitStack() as stack:
            for role, client in enter(stack, keys, roles):
                restored = self.replies(client)
                verify_experience(restored, role, experience[role])
                self.assertNotIn(11292, dict(restored))
                self.assertEqual(responses(restored, 10408), [update] if role == owner else [])
                client.send(10483, integer(1, drop_id))
                repeated = self.replies(client)
                self.assertEqual(responses(repeated, 12749), [{1: drop_id, 2: 1}])
                self.assertNotIn(10408, dict(repeated))

import socket
import unittest
from unittest.mock import patch

import test_global_game as fixture
from prepare_catalog_progression import catalog_progression
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_game import Scene, SceneNpc


class CatalogTestServer(fixture.GlobalGameServer):
    """Send small loopback responses immediately during the long progression test."""

    def get_request(self):
        """Accept a local connection with Nagle buffering disabled.

        Returns:
            The accepted socket and peer address.
        """
        client, address = super().get_request()
        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return client, address


class CatalogProgressionCombatTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene

    def test_defeats_level_blade_soul_to_the_configured_cap(self):
        """Use only seven-XP target defeats to progress from level one to 755."""
        rows = {level: {"m_ExpNeed": level * 100} for level in range(1, 800)}
        policy = {
            "profession": 9,
            "server_level": 799,
            "max_auto_level": 755,
            "default_stat_increases": {"max_hp": 1, "max_mp": 1},
            "max_xp_per_level": 7,
        }
        profile = catalog_progression(rows, policy)
        target_ids = range(2000001, 2000756)
        scene = Scene(592, (0, 0, 0), npcs=tuple(SceneNpc(i, 22964, (1, 0, 0), 1, 2) for i in target_ids))
        combat = {
            "attacks": [
                {"profession": 9, "skill_id": 95101, "min_level": 1, "damage": 1, "radius": 2, "cooldown_ms": 1}
            ],
            "targets": [{"scene_class": 592, "server_id": i, "hp": 1, "experience": 7} for i in target_ids],
        }
        tick = 1_000_000_000
        with (
            patch("pwm.game.global_game.time_ns", side_effect=lambda: tick),
            self.serve(
                scene,
                game_factory=CatalogTestServer,
                combat=combat,
                progression=profile,
                starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS,
            ) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "CatalogCombat", profession=9)
            self.read_scene(client, role, class_id=592)
            client.send(10276, integer(1, 1))
            for _ in target_ids:
                self.take(client, 10870)
            self.take(client, 11754)
            self.take(client, 12914)
            info = self.take(client, 12432)
            self.assertEqual((info[8], info[9], info[79]), (755, 0, 799))

            for expected, target in enumerate(target_ids, start=2):
                client.send(12890, integer(1, 95101) + integer(2, target))
                levels = []
                while packet := client.receive():
                    message, payload = packet
                    if message == 1:
                        client.send(2)
                    elif message == 10716:
                        fields = dict(scalar_fields(payload))
                        if fields.get(1) == role and 20 in fields:
                            levels.append(fields[20])
                    elif message == 11468:
                        self.assertEqual(dict(scalar_fields(payload)), {1: 7})
                        break
                else:
                    self.fail(f"Target {target} did not award experience")
                self.assertEqual(levels, [expected] if expected <= 755 else [])
                tick += 1_000_000

            saved = game.role("local", role)
            self.assertEqual((saved["level"], saved["experience"]), (755, 7))
            self.assertEqual((saved["max_hp"], saved["max_mp"]), (342 + 42 + 43 + 752, 328 + 27 + 28 + 752))

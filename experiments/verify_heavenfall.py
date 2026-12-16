"""Check the Normal Heavenfall Tower entry on local Global POLE grids."""

import argparse
import sys
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path

from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid
from pwm.protocol.global_wire import integer, scalar_fields

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "prototype/tests/game"))
import test_global_game as fixture
import test_global_practice as practice

BOOKER = (156.49, 300.01, 205)
CATALOG_ENTRY = (50, 70.2, 30)
LOWER_ENTRY = (50, 70.06, 30)
TOWER_CONFIG = {587: 0, 499: 1}
RESET = 20_000 * 86_400 + 4 * 3_600


class HeavenfallEntry(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    create = fixture.GlobalGameTest.create
    replies = practice.GlobalPracticeTest.replies
    terrain: Path

    def test_normal_challenge_saves_lower_layer_and_returns_to_class_six(self):
        tower_ground = PoleGrid((self.terrain / "Fb_fututa01.poles").read_bytes())
        self.assertEqual(tower_ground.surfaces_at(50, 30), (70.06, 89.07))
        with self.assertRaisesRegex(ValueError, "multiple base surfaces"):
            tower_ground.resolve_entry(CATALOG_ENTRY)
        self.assertEqual(tower_ground.resolve_entry(LOWER_ENTRY), LOWER_ENTRY)
        city_ground = PoleGrid((self.terrain / "Zc_Zulongcheng.poles").read_bytes())
        city = Scene(6, BOOKER, ground=city_ground, require_ground_contact=True)
        tower = Scene(242, list(LOWER_ENTRY), ground=tower_ground, require_ground_contact=True,
                      instance=37, exit_to=6, heavenfall_start=True)
        serve = partial(self.serve, city, extra_scenes=(tower,), starting_stats=fixture.LAB_STARTING_STATS)
        challenge = integer(1, 1)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.take(client, 10003)
            role = self.create(client, "TowerWalker")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 26 WHERE character_id = ?", (role,))
            client.send(10276, integer(1, 1))
            packets = dict(self.replies(client))
            self.assertNotIn(12628, packets)
            self.assertEqual(list(scalar_fields(packets[10433])), [(2, 1)])
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 27 WHERE character_id = ?", (role,))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=6)
            self.assert_tower_window(client, attempts=10)
            for message, body in ((11385, integer(1, 299)), (12497, b""), (12497, integer(1, 2))):
                client.send(message, body)
                self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database, database:
                database.execute("""CREATE TRIGGER reject_heavenfall BEFORE UPDATE OF scene_class ON global_roles
                                  WHEN NEW.scene_class = 242 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))
            self.assertEqual(game.role("local", role)["scene_class"], 6)
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER reject_heavenfall")
            client.send(12497, challenge)
            position = self.read_scene(client, role, 27, class_id=242, include_config=False)
            self.assertAlmostEqual(position[1], LOWER_ENTRY[1], delta=0.0001)
            self.assertEqual(game.role("local", role)["scene_instance"], 37)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            step = (50.25, 70.06, 30.25)
            self.assertTrue(tower_ground.supports_grounded_move(LOWER_ENTRY, step))
            client.send(13032, fixture.position(step))
            self.replies(client)
            self.assertAlmostEqual(game.role("local", role)["x"], step[0], delta=0.0001)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            position = self.select(client, role, class_id=242)
            for actual, expected in zip(position, step, strict=True):
                self.assertAlmostEqual(actual, expected, delta=0.0001)
            self.assert_tower_window(client, attempts=9)
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))
            client.send(10449)
            returned = dict(scalar_fields(dict(self.replies(client))[10954]))
            self.assertEqual((returned[1], returned[5]), (6, role))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_heavenfall_admissions SET used = 10 WHERE character_id = ?", (role,))

        for now, attempts in ((RESET - 1, 0), (RESET, 10)):
            with (
                self.subTest(now=now),
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = partial(int, now)
                self.select(client, role, class_id=6)
                self.assert_tower_window(client, attempts=attempts)
                client.send(12497, challenge)
                packets = dict(self.replies(client))
                self.assertEqual(10954 in packets, attempts > 0)
                self.assertEqual(game.role("local", role)["scene_class"], 242 if attempts else 6)

    def select(self, client, role, *, class_id):
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.take(client, 12354)
        position = self.read_scene(client, role, 27, class_id=class_id, config=TOWER_CONFIG)
        client.send(10276, integer(1, 1))
        return position

    def assert_tower_window(self, client, *, attempts):
        packets = dict(self.replies(client))
        self.assertEqual(list(scalar_fields(packets[10433])), [(1, 83), (1, 84), (2, 1)])
        self.assertEqual(dict(scalar_fields(packets[12628])), {1: 1, 2: attempts})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", type=Path, required=True, help="Local Map directory containing the POLE files")
    HeavenfallEntry.terrain = parser.parse_args().terrain
    unittest.main(argv=[__file__], verbosity=2)

"""Exercise an authored mission portal over the ordinary Global TCP listener."""

from contextlib import closing
import json
import struct
import unittest

from global_game import load_scene
from global_wire import blob, integer
import test_global_game as fixture
import test_global_practice as practice_fixture


class SceneMissionPortalTest(unittest.TestCase):
    """Verify normal request dispatch, persistence, and scope of a scene portal."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_mission_portal_gates_transfer_and_restores_destination(self):
        """A valid request keeps the active mission and saves the new position."""
        scene_class, mission_id, portal_id = 9011, 7622, 17
        start, far, destination = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25), (1.25, 2.5, 0.25)
        request = integer(1, portal_id)
        mission = integer(1, mission_id)
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        (self.directory / "fixture.poles").write_bytes(
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        profile_path = self.directory / "scene.json"
        ground_scene = {"class_id": scene_class, "spawn": start,
                        "ground_poles": "fixture.poles", "require_ground_contact": True}
        route = {"portal_id": portal_id, "mission_id": mission_id, "source": start,
                 "radius": 0.2, "destination": destination}
        quest = {"scene_class": scene_class, "mission_id": mission_id,
                 "npc": {"data_id": 602, "position": list(start), "radius": 0.2},
                 "action": {"position": list(destination), "radius": 0.2, "requires_interaction": True},
                 "turn_in_on_interaction": True, "silver": 11}

        def verify_no_transfer(client, database, cases):
            """Check that the rejected frames leave both the stream and SQLite unchanged."""
            before = tuple(database.iterdump())
            for label, payload in cases:
                with self.subTest(rejected=label):
                    client.send(11800, payload)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)

        for configured in (False, True):
            with self.subTest(configured=configured):
                settings = ground_scene | ({"mission_portal": route} if configured else {})
                profile_path.write_text(json.dumps(settings), encoding="utf-8")
                scene = load_scene(profile_path)
                with (self.serve(scene, quest=quest) as (web, game),
                      self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                      closing(web.connect()) as database):
                    self.take(client, 10003)
                    verify_no_transfer(client, database, (("no selected role", request),))
                    role_id = self.create(client, f"Portal{configured}")
                    self.assertEqual(self.read_scene(client, role_id, class_id=scene_class), start)
                    self.replies(client)
                    verify_no_transfer(client, database, (("scene unconfirmed", request),))
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    verify_no_transfer(client, database, (("mission absent", request),))
                    client.send(11257, mission)
                    self.assertIn(10482, [message for message, _ in self.replies(client)])
                    if not configured:
                        verify_no_transfer(client, database, (("no profile", request),))
                        continue

                    database.execute("UPDATE global_missions SET stage = 2 WHERE character_id = ?", (role_id,))
                    verify_no_transfer(client, database, (("objective already complete", request),))
                    database.execute("UPDATE global_missions SET stage = 1 WHERE character_id = ?", (role_id,))
                    verify_no_transfer(client, database, (
                        ("unknown portal", integer(1, portal_id + 1)),
                        ("missing field", b""),
                        ("truncated varint", b"\x08"),
                        ("duplicate portal", request + request),
                        ("extra field", request + integer(2, 0)),
                        ("wrong wire type", blob(1, b"\x11")),
                    ))
                    client.send(13032, fixture.position(far))
                    self.assertEqual(self.replies(client), [])
                    verify_no_transfer(client, database, (("outside source", request),))
                    client.send(13032, fixture.position(start))
                    self.assertEqual(self.replies(client), [])

                    database.execute("CREATE TRIGGER reject_portal_write BEFORE UPDATE OF x ON global_roles "
                                     "BEGIN SELECT RAISE(ABORT, 'fixture rejected position'); END")
                    verify_no_transfer(client, database, (("failed position write", request),))
                    database.execute("DROP TRIGGER reject_portal_write")
                    client.send(11800, request)
                    forced = integer(1, role_id) + fixture.position(destination, 2) + integer(5, 0) + integer(6, -1)
                    self.assertEqual(self.replies(client), [(12856, forced), (11804, integer(1, 2))])
                    saved = database.execute(
                        "SELECT scene_class, scene_instance, x, y, z FROM global_roles WHERE character_id = ?",
                        (role_id,),
                    ).fetchone()
                    self.assertEqual(tuple(saved), (scene_class, 1, *destination))
                    self.assertEqual(database.execute(
                        "SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?",
                        (role_id, mission_id),
                    ).fetchone()[0], 1)
                    self.assertIsNone(database.execute(
                        "SELECT balance FROM global_wallet WHERE character_id = ?", (role_id,),
                    ).fetchone())
                    verify_no_transfer(client, database, (("repeat at destination", request),))

                with (self.serve(scene, quest=quest) as (web, game),
                      self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client):
                    self.take(client, 10003)
                    client.send(11271, integer(1, role_id))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role_id})
                    self.assertEqual(self.read_scene(client, role_id, class_id=scene_class), destination)

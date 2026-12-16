"""Verify native interaction turn-in and follow-up for First Jump."""

import unittest
from contextlib import closing

import test_global_game as fixture

from pwm.game.global_game import Scene
from pwm.protocol.global_wire import integer, scalar_fields

MISSION = 311
FOLLOW_UP = 312
PREDECESSOR = 1977
BOX = (93.76, 350.65, 201.33)
DORIAN = {"data_id": 5790, "position": [162.93, 325.26, 259.12], "radius": 2}
INTERACTION = integer(1, MISSION) + integer(2, 0) + integer(3, 2)

QUESTS = [
    {
        "scene_class": 11,
        "mission_id": PREDECESSOR,
        "npc": {"data_id": 5658, "position": [80.29, 323.63, 168.15], "radius": 2},
        "action": {"complete_on_accept": True},
    },
    {
        "scene_class": 11,
        "mission_id": MISSION,
        "npc": None,
        "prerequisite_id": PREDECESSOR,
        "client_accept": {"logic_id": 865, "min_level": 1, "profession": 4},
        "turn_in_on_interaction": True,
        "action": {"position": list(BOX), "radius": 2, "requires_interaction": True},
        "experience": 94,
        "silver": 122,
        "skill_soul": 10,
        "auto_accept_next": FOLLOW_UP,
    },
    {
        "scene_class": 11,
        "mission_id": FOLLOW_UP,
        "npc": None,
        "turn_in_npc": DORIAN,
        "prerequisite_id": MISSION,
        "action": {"complete_on_accept": True},
        "experience": 94,
        "silver": 122,
        "skill_soul": 10,
        "items": [{"item_id": 2080, "quantity": 1}],
    },
]


class FirstJumpInteractionTest(unittest.TestCase):
    """Exercise the two native mission states and their one-time rewards over TCP."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def replies(self, client):
        """Collect application replies through the heartbeat acknowledgement."""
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

    def test_interaction_commits_the_destination_with_the_quest(self):
        """Keep the original quest retryable until its returnable scene assignment commits."""
        source = Scene(734, fixture.SPAWN)
        target = Scene(735, (202.26, 265.78, 216.96), instance=37, exit_to=734)
        quest = {
            "mission_id": 2174,
            "scene_class": 734,
            "start_professions": [1],
            "npc": None,
            "action": {"position": list(fixture.SPAWN), "radius": 2, "requires_interaction": True},
            "turn_in_on_interaction": True,
            "enter_scene_on_turn_in": 735,
        }
        interaction = integer(1, 2174) + integer(2, 0) + integer(3, 2)
        for destination in (734, True, 736, None):
            with self.subTest(destination=destination), self.assertRaisesRegex(ValueError, "scene"):
                with self.serve(source, extra_scenes=(target,), quest=dict(quest, enter_scene_on_turn_in=destination)):
                    self.fail("Unexpected scene route")
        with self.serve(source, extra_scenes=(target,), quest=quest) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client, closing(web.connect()) as db:
                self.take(client, 10003)
                role = self.create(client, "FateGate")
                initial = dict(self.replies(client))
                self.assertEqual(dict(scalar_fields(initial[10954]))[1], 734)
                client.send(10276, integer(1, 1))
                self.replies(client)
                db.execute("""CREATE TRIGGER blocked BEFORE UPDATE OF scene_class ON global_roles
                              WHEN NEW.scene_class = 735 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
                client.send(12040, interaction)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(db.execute("SELECT stage FROM global_missions WHERE mission_id=2174").fetchone()[0], 1)
                db.execute("DROP TRIGGER blocked")
                client.send(12040, interaction)
                reply = dict(self.replies(client))
                fields = dict(scalar_fields(reply[10954]))
                self.assertEqual((fields[1], fields[2], fields[5]), (735, 37, role))
                self.assertEqual(db.execute("SELECT stage FROM global_missions WHERE mission_id=2174").fetchone()[0], 3)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(12040, interaction)
                self.assertEqual(self.replies(client), [])
        with self.serve(source, extra_scenes=(target,), quest=quest) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                restored = dict(scalar_fields(dict(self.replies(client))[10954]))
                self.assertEqual((restored[1], restored[2], restored[5]), (735, 37, role))
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(10449, b"")
                self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 734)

    def test_native_interaction_turns_in_311_accepts_312_and_awards_once(self):
        """Apply 311 at the box, restore 312, and prevent duplicate rewards."""
        scene = Scene(11, fixture.SPAWN)
        bag = {"slots": 2, "items": {"2080": {"max_stack": 12, "bound": True}}}
        with self.serve(scene, starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS, bag=bag, quest=QUESTS) as (
            web,
            game,
        ):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client, closing(web.connect()) as database:
                self.take(client, 10003)
                role = self.create(client, "FirstJump311", profession=4)
                self.read_scene(client, role, class_id=scene.class_id)
                client.send(10276, integer(1, 1))
                self.replies(client)

                database.execute(
                    "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, ?, 3)",
                    (role, PREDECESSOR),
                )
                client.send(11257, integer(1, MISSION))
                accepted = dict(scalar_fields(self.take_body(client, 10482)))
                self.assertEqual(accepted[2], 1)
                self.assert_mission_entry(accepted[1], MISSION, 1)
                self.replies(client)

                client.send(12040, INTERACTION)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(
                    database.execute(
                        "SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?",
                        (role, MISSION),
                    ).fetchone()[0],
                    1,
                )

                client.send(13032, fixture.position(BOX))
                self.replies(client)
                database.execute("""
                    CREATE TRIGGER reject_first_jump_follow_up BEFORE INSERT ON global_missions
                    WHEN NEW.mission_id = 312 BEGIN SELECT RAISE(IGNORE); END
                """)
                client.send(12040, INTERACTION)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(
                    database.execute(
                        "SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?",
                        (role, MISSION),
                    ).fetchone()[0],
                    1,
                )
                self.assertIsNone(
                    database.execute(
                        "SELECT 1 FROM global_missions WHERE character_id = ? AND mission_id = ?",
                        (role, FOLLOW_UP),
                    ).fetchone()
                )
                self.assertEqual(
                    database.execute(
                        "SELECT COALESCE((SELECT balance FROM global_wallet WHERE character_id = ?), 0)",
                        (role,),
                    ).fetchone()[0],
                    0,
                )
                self.assertEqual(
                    database.execute(
                        "SELECT COALESCE(skill_soul, 0) FROM global_roles WHERE character_id = ?",
                        (role,),
                    ).fetchone()[0],
                    0,
                )
                self.assertEqual(
                    database.execute(
                        "SELECT experience FROM global_role_stats WHERE character_id = ?",
                        (role,),
                    ).fetchone()[0],
                    0,
                )
                database.execute("DROP TRIGGER reject_first_jump_follow_up")

                client.send(12040, INTERACTION)
                packets = self.replies(client)
                milestones = [(message, body) for message, body in packets if message in (11827, 10482, 12550)]
                self.assertEqual([message for message, _ in milestones], [11827, 10482, 11827, 11827, 12550])
                self.assertEqual(dict(scalar_fields(milestones[0][1])), {1: MISSION, 2: 0, 3: 2})
                follow_up = dict(scalar_fields(milestones[1][1]))
                self.assertEqual(follow_up[2], 1)
                self.assert_mission_entry(follow_up[1], FOLLOW_UP, 1)
                self.assertEqual(dict(scalar_fields(milestones[2][1])), {1: FOLLOW_UP, 2: 0, 3: 1})
                self.assertEqual(dict(scalar_fields(milestones[3][1])), {1: FOLLOW_UP, 2: 0, 3: 2})
                self.assertEqual(dict(scalar_fields(milestones[4][1])), {1: MISSION, 2: 1})
                self.assertEqual(
                    database.execute(
                        "SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?",
                        (role, MISSION),
                    ).fetchone()[0],
                    3,
                )
                self.assertEqual(
                    database.execute(
                        "SELECT balance FROM global_wallet WHERE character_id = ?",
                        (role,),
                    ).fetchone()[0],
                    122,
                )

                client.send(12040, INTERACTION)
                self.assertEqual(self.replies(client), [])
                self.assertEqual(
                    database.execute(
                        "SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?",
                        (role, MISSION),
                    ).fetchone()[0],
                    3,
                )
                self.assertEqual(
                    database.execute(
                        "SELECT balance FROM global_wallet WHERE character_id = ?",
                        (role,),
                    ).fetchone()[0],
                    122,
                )

                client.send(13032, fixture.position(DORIAN["position"]))
                self.replies(client)
                client.send(12895, integer(1, FOLLOW_UP))
                self.assertEqual(self.take(client, 12550), {1: FOLLOW_UP, 2: 1})
                self.replies(client)
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT item_id, quantity FROM global_bag WHERE character_id = ?",
                            (role,),
                        ).fetchone()
                    ),
                    (2080, 1),
                )
                before_repeat = tuple(database.iterdump())
                client.send(12895, integer(1, FOLLOW_UP))
                self.assertEqual(self.take(client, 12550), {1: FOLLOW_UP, 2: 0})
                self.assertEqual(tuple(database.iterdump()), before_repeat)
                current = (
                    tuple(
                        database.execute(
                            "SELECT balance FROM global_wallet WHERE character_id = ?",
                            (role,),
                        ).fetchone()
                    )
                    + (
                        database.execute(
                            "SELECT COALESCE(skill_soul, 0) FROM global_roles WHERE character_id = ?",
                            (role,),
                        ).fetchone()[0],
                    )
                    + (
                        database.execute(
                            "SELECT experience FROM global_role_stats WHERE character_id = ?",
                            (role,),
                        ).fetchone()[0],
                    )
                )
                self.assertEqual(current, (244, 20, 188))
                self.assertEqual(
                    tuple(
                        database.execute(
                            "SELECT item_id, quantity FROM global_bag WHERE character_id = ?",
                            (role,),
                        ).fetchone()
                    ),
                    (2080, 1),
                )

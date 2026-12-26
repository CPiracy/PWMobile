"""Exercise a contact-free survey and its delayed personal encounter."""

from dataclasses import replace
from unittest import TestCase

import test_global_game as fixture
import test_global_practice as practice
from acceptance_late_progression import fields
from loopback_client import position
from protocol.fixture_fields import integer
from sqlalchemy import text
from test_acceptance_reach_navigation import flat_scene

from pwm.db import missions
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_SPECIAL_OPERATE

SURVEY, FOLLOW_UP = 2231, 2232
ROOM, HOST, FOE = 702205, 702206, 702207
AREA = (1.25, 2.5, 0.25)
HOST_POINT = (3.25, 2.5, 0.25)
BASE = flat_scene(9)
PUBLIC = replace(BASE, npcs=(SceneNpc(HOST, HOST, HOST_POINT, 1, 1),))
COPY = replace(
    BASE,
    class_id=ROOM,
    exit_to=PUBLIC.class_id,
    personal_copy=True,
    npcs=(SceneNpc(FOE, FOE, (0.75, 2.5, 0.25), 1, 2),),
)
CONTACT = {"data_id": HOST, "position": list(HOST_POINT), "radius": 0.2}
QUESTS = [
    {
        "mission_id": SURVEY,
        "scene_class": PUBLIC.class_id,
        "npc": None,
        "action": {"survey": {"position": list(AREA), "radius": 0.25}},
        "access": {"min_level": 5},
        "silver": 11,
        "auto_accept_next": FOLLOW_UP,
    },
    {
        "mission_id": FOLLOW_UP,
        "scene_class": PUBLIC.class_id,
        "npc": CONTACT,
        "prerequisite_id": SURVEY,
        "action": {
            "copy_scene": {
                "scene_class": ROOM,
                "min_level": 5,
                "profession": 1,
                "excluded_missions": [],
                "defeat_targets": [FOE],
                "return_position": list(HOST_POINT),
            }
        },
    },
]
COMBAT = {
    "attacks": [{"profession": 1, "skill_id": 42001, "min_level": 1, "damage": 5, "radius": 2.5, "cooldown_ms": 1}],
    "targets": [{"scene_class": ROOM, "server_id": FOE, "hp": 5, "requires_mission": FOLLOW_UP, "experience": 0}],
}


class SurveyTest(TestCase):
    """Prove that a real boundary crossing earns exactly one survey receipt."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    @staticmethod
    def stages(game, role):
        """Read the recorded quest stages without changing the world."""
        with game.world.transaction() as db:
            return {key: stage for key, stage, _ in missions.snapshot(db, role)}

    def test_survey_rejects_early_teleport_manual_submission_and_low_level(self):
        with self.serve(
            PUBLIC, extra_scenes=(COPY,), quest=QUESTS, combat=COMBAT, starting_stats=fixture.LAB_STARTING_STATS
        ) as (web, game):
            role = game.create_role("local", "SurveyRoute", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(13032, position(AREA))
                self.replies(client)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(MISSION_ACCEPT, integer(1, SURVEY))
                self.assertEqual(fields(self.replies(client), 10482)[0][2], 0)
                client.send(13032, position(AREA))
                self.replies(client)
                self.assertEqual(self.stages(game, role), {})
                with game.world.transaction(write=True) as db:
                    db.execute(
                        text("UPDATE global_role_stats SET level = 5 WHERE character_id = :role"), {"role": role}
                    )
                for point in (AREA, PUBLIC.spawn, AREA):
                    client.send(13032, position(point))
                    self.replies(client)
                self.assertEqual(self.stages(game, role), {SURVEY: missions.TURNED_IN, FOLLOW_UP: missions.ACCEPTED})
                client.send(MISSION_COMMIT, integer(1, SURVEY))
                self.assertEqual(fields(self.replies(client), 12550)[0][2], 0)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, FOLLOW_UP))
                self.assertEqual(fields(self.replies(client), 10954), [])
                client.send(13032, position(HOST_POINT))
                self.replies(client)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, FOLLOW_UP))
                self.assertEqual(fields(self.replies(client), 10954)[0][1], ROOM)

    def test_strict_preflight_checks_terrain_with_the_same_flight_policy_as_runtime(self):
        """Only authorize an airborne center with actual clearance and a flight controller."""
        from pwm.config.acceptance import acceptance_gaps

        for enabled, airborne, height, valid in (
            (True, True, 3.5, True),
            (True, True, 8.5, True),
            (True, True, 8.51, False),
            (True, True, 2.4, False),
            (False, True, 3.5, False),
            (True, False, 3.5, False),
            (False, False, 2.5, True),
        ):
            with self.subTest(flight=enabled, airborne=airborne, height=height):
                flight = {"aircraft_id": 100, "profession": 1} if enabled else None
                scene = replace(PUBLIC, practice_flight=flight)
                area = {"position": [1.25, height, 0.25], "radius": 0.2, "airborne": airborne}
                quest = {"mission_id": SURVEY, "scene_class": scene.class_id, "npc": None, "action": {"survey": area}}
                gaps = [entry for entry in acceptance_gaps(scene, {"quest": [quest]}) if f"Mission {SURVEY}:" in entry]
                self.assertEqual(
                    gaps, [] if valid else [f"Mission {SURVEY}: unsupported objective center in scene {scene.class_id}"]
                )

    def test_airborne_survey_requires_native_takeoff_and_an_actual_flight_step(self):
        aircraft = 100
        waypoint = (1.25, 3.5, 0.25)
        scene = replace(PUBLIC, practice_flight={"aircraft_id": aircraft, "profession": 1})
        survey = {
            "mission_id": SURVEY,
            "scene_class": scene.class_id,
            "npc": None,
            "action": {"survey": {"position": list(waypoint), "radius": 0.2, "airborne": True}},
        }
        with self.serve(scene, quest=[survey], starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            role = game.create_role("local", "FlightSurvey", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(13032, position(waypoint))
                self.replies(client)
                self.assertEqual(self.stages(game, role), {})
                client.send(10285, position(scene.spawn) + integer(4, aircraft))
                self.assertTrue(fields(self.replies(client), 10721))
                client.send(13032, position(waypoint))
                self.replies(client)
                self.assertEqual(self.stages(game, role), {SURVEY: missions.TURNED_IN})

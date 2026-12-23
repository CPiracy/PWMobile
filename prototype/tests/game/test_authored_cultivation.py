"""Exercise authored cultivation trials and their rewards over TCP."""

import struct
import tomllib
import unittest
from contextlib import closing
from functools import partial
from pathlib import Path

import pytest
import test_global_game as fixture
from protocol.fixture_fields import blob, integer

from pwm.config.quests import Quest
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game.global_game import GlobalGameServer, Scene, parse_cultivation
from pwm.game.global_missions import parse_mission
from pwm.game.navigation import PoleGrid


class AuthoredCultivationTest(unittest.TestCase):
    """Use a separate game database for each cultivation route fixture."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    def test_trial_completion_promotes_before_the_single_reward_and_survives_restart(self):
        """Keep trial entry, promotion and the one-time hand-in separate."""
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
        source = Scene(9011, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        trial = Scene(
            9012,
            (0.75, 2.5, 0.25),
            ground=ground,
            require_ground_contact=True,
            exit_to=source.class_id,
            environment_id=-1,
        )
        mission = 7623
        request = integer(1, mission)
        event = integer(1, 1) + integer(2, 763)
        profile = {"target_level": 2, "mission_id": mission}
        quest = {
            "mission_id": mission,
            "scene_class": source.class_id,
            "silver": 2000,
            "npc": {"data_id": 96091, "position": list(source.spawn), "radius": 3},
            "action": {
                "copy_scene": {
                    "scene_class": trial.class_id,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                    "return_position": list(source.spawn),
                    "events": [{"trigger": [1, 763]}],
                }
            },
        }
        path = Path(__file__).with_name("fixtures") / "authored_cultivation_reports.toml"
        reports = tomllib.loads(path.read_text(encoding="utf-8"))["quest"]
        root = dict(quest, mission_id=7621, silver=0, action={"complete_on_accept": True})
        serve = partial(
            self.serve,
            source,
            extra_scenes=(trial,),
            quest=[root, quest, *reports],
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, cultivation=profile),
        )
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            role = self.create(client, "StageReward")
            self.read_scene(client, role, class_id=source.class_id)
            client.send(10276, integer(1, 1))
            self.assertEqual(self.take(client, 12432)[10], 0)
            self.assertNotIn(43, self.take(client, 12432))
            self.take(client, 11306)
            self.assertTrue(game.change_mission("local", role, game.missions[7621], commit=False))
            self.assertTrue(game.change_mission("local", role, game.missions[7621], commit=True))
            for report in reports:
                target = report["mission_id"]
                client.send(11257, integer(1, target))
                self.assertEqual(self.take(client, 10482)[2], 1)
                self.assertEqual(self.take(client, 11827), {1: target, 2: 0, 3: 1})
                client.send(12895, integer(1, target))
                self.assertEqual(self.take(client, 12550), {1: target, 2: 0})
            game.practice_xiu_zhen = (role, 2)
            self.assertEqual(game.cultivation_level(role), 2)
            self.assertEqual(game.earned_cultivation_level(role), 0)
            for report in reports:
                target = report["mission_id"]
                client.send(12895, integer(1, target))
                self.assertEqual(self.take(client, 12550), {1: target, 2: 0})
                with web.transaction() as database:
                    self.assertEqual(mission_stage(database, role, target), ACCEPTED)
            game.practice_xiu_zhen = None
            client.send(11257, request)
            self.assertEqual(self.take(client, 10482)[2], 1)
            client.send(12895, request)
            self.assertEqual(self.take(client, 12550), {1: mission, 2: 0})
            client.send(12692, integer(1, 2))
            self.read_scene(client, role, class_id=trial.class_id, include_config=False)
            self.assertEqual(self.take(client, 11827)[3], 1)
            client.send(10276, integer(1, 1))
            self.take(client, 12908)
            self.assertEqual(self.take(client, 12432)[10], 0)
            self.assertNotIn(43, self.take(client, 12432))
            client.send(11637, event)
            self.assertEqual(self.take(client, 11827), {1: mission, 2: 0, 3: 2})
            self.take(client, 10167)
            self.read_scene(client, role, class_id=source.class_id, include_config=False)
            client.send(10276, integer(1, 1))
            self.assertEqual(self.take(client, 12432)[10], 0)
            self.assertEqual(self.take(client, 12432).get(43), 2)
            for report in reports:
                self.assertEqual(self.take(client, 11827), {1: report["mission_id"], 2: 0, 3: 2})
            with web.transaction() as database:
                for report in reports:
                    self.assertEqual(mission_stage(database, role, report["mission_id"]), COMPLETED)
            self.assertEqual(game.cultivation_level(role + 1), 0)
            client.send(12692, integer(1, 2))
            self.flush_commands(client)
            client.send(12895, request)
            self.assertEqual(self.take(client, 12550), {1: mission, 2: 1})
            self.assertEqual(self.take(client, 12432)[10], 2000)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, class_id=source.class_id)
            client.send(10276, integer(1, 1))
            self.assertEqual(self.take(client, 12432)[10], 2000)
            self.assertEqual(self.take(client, 12432).get(43), 2)
            with web.transaction() as database:
                for report in reports:
                    self.assertEqual(mission_stage(database, role, report["mission_id"]), COMPLETED)
            self.take(client, 11306)
            for report in reports:
                target = report["mission_id"]
                self.assertIsNone(game.change_mission("second", role, game.missions[target], commit=True))
                client.send(12895, integer(1, target))
                self.assertEqual(self.take(client, 12550), {1: target, 2: 1})
                self.take(client, 12432)
                client.send(12895, integer(1, target))
                self.assertEqual(self.take(client, 12550), {1: target, 2: 0})
                with web.transaction() as database:
                    self.assertEqual(mission_stage(database, role, target), TURNED_IN)
            client.send(12692, integer(1, 2))
            client.send(11637, event)
            client.send(12895, request)
            self.assertEqual(self.take(client, 12550), {1: mission, 2: 0})
            with closing(web.connect()) as database:
                self.assertEqual(game.cultivation_level(role, database=database), 2)
                self.assertEqual(
                    database.execute(
                        "SELECT balance FROM global_wallet WHERE character_id = ? AND currency_type = 0", (role,)
                    ).fetchone()[0],
                    2040,
                )

    def test_trial_entry_uses_the_configured_accepted_mission_and_checked_copy(self):
        """Check refusals, normal scene assignment, and the saved return."""
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1, 0.5, 10.0, 2, 1) + cell * 2)
        source = Scene(9011, (0.25, 2.5, 0.25), ground=ground, require_ground_contact=True)
        trial = Scene(9012, (0.75, 2.5, 0.25), ground=ground, require_ground_contact=True, exit_to=source.class_id)
        mission = 7622
        target = 762
        profile = {"target_level": target, "mission_id": mission}
        quest = {
            "mission_id": mission,
            "scene_class": source.class_id,
            "npc": {"data_id": 96091, "position": list(source.spawn), "radius": 3},
            "action": {
                "copy_scene": {"scene_class": trial.class_id, "min_level": 3, "profession": 1, "excluded_missions": []}
            },
        }
        request = integer(1, target)
        factory = partial(GlobalGameServer, cultivation=profile)

        with (
            self.serve(
                source,
                extra_scenes=(trial,),
                quest=quest,
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=factory,
            ) as (web, game),
            closing(web.connect()) as database,
        ):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                role = self.create(client, "CultivationTrial")
                self.assertEqual(self.read_scene(client, role, class_id=source.class_id), source.spawn)

                client.send(12692, request)
                self.flush_commands(client)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (3, role))
                client.send(12692, request)
                self.flush_commands(client)

                client.send(11257, integer(1, mission))
                self.assertEqual(self.take(client, 10482)[2], 1)
                database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (2, role))
                before = tuple(database.iterdump())
                client.send(12692, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), before)

                database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (3, role))
                before = tuple(database.iterdump())
                for invalid in (integer(1, target + 1), request * 2, b"\x08", blob(1, b"x"), integer(1, 2**31)):
                    with self.subTest(payload=invalid):
                        client.send(12692, invalid)
                        self.flush_commands(client)
                        self.assertEqual(tuple(database.iterdump()), before)

                client.send(12692, request)
                client.send(1)
                self.assertEqual(self.take(client, 11827), {1: mission, 2: 0, 3: 1})
                self.assertEqual(
                    self.read_scene(client, role, level=3, class_id=trial.class_id, include_config=False), trial.spawn
                )
                self.take(client, 2)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.assertEqual(game.role("local", role)["scene_class"], trial.class_id)
                stored = tuple(database.iterdump())
                client.send(12692, request)
                self.flush_commands(client)
                self.assertEqual(tuple(database.iterdump()), stored)

                client.send(10449)
                waiting = {1: mission, 2: 0, 3: 3}
                self.assertEqual(self.take(client, 11827), waiting)
                self.assertEqual(self.take(client, 11827), waiting)
                self.assertEqual(self.take(client, 10167), {})
                self.assertEqual(
                    self.read_scene(client, role, level=3, class_id=source.class_id, include_config=False), source.spawn
                )

            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                self.assertEqual(self.read_scene(client, role, level=3, class_id=source.class_id), source.spawn)
                client.send(10276, integer(1, 1))
                self.take(client, 12432)
                self.take(client, 11306)
                self.flush_commands(client)


@pytest.mark.parametrize("rank", [0, -1, True, "2"])
def test_cultivation_objective_requires_positive_numeric_rank(rank):
    """Reject nonpositive and ill-typed cultivation targets.

    Args:
        rank: Invalid rank in a local advancement objective.
    """
    profile = dict(fixture.LAB_QUEST, action={"reach_cultivation": rank}, experience=0)
    with pytest.raises(ValueError):
        parse_mission(profile, None)


def test_cultivation_report_config_requires_trial():
    """Load a typed report profile and reject unearned ranks without an advancement route."""
    profile = dict(fixture.LAB_QUEST, action={"reach_cultivation": 2}, experience=0)
    assert Quest.model_validate(profile).action.reach_cultivation == 2
    report = parse_mission(profile, None)
    with pytest.raises(ValueError):
        parse_cultivation(None, {report.mission_id: report})
    trial = parse_mission(
        dict(
            fixture.LAB_QUEST,
            mission_id=7623,
            action={
                "copy_scene": {
                    "scene_class": 12,
                    "min_level": 1,
                    "profession": 1,
                    "excluded_missions": [],
                }
            },
        ),
        None,
    )
    missions = {report.mission_id: report, trial.mission_id: trial}
    with pytest.raises(ValueError):
        parse_cultivation({"mission_id": trial.mission_id, "target_level": 3}, missions)
    assert parse_cultivation({"mission_id": trial.mission_id, "target_level": 2}, missions) == (trial.mission_id, 2)


def test_bound_rank_report_requires_its_exact_trial_even_at_same_stage():
    """Reject moving an already generated rank objective to another advancement trial."""
    profile = dict(fixture.LAB_QUEST, action={"reach_cultivation": 2, "cultivation_trial_id": 7623}, experience=0)
    assert Quest.model_validate(profile).action.cultivation_trial_id == 7623
    report = parse_mission(profile, None)
    trials = {
        mission_id: parse_mission(
            dict(
                fixture.LAB_QUEST,
                mission_id=mission_id,
                action={"copy_scene": {"scene_class": 12, "min_level": 1, "profession": 1, "excluded_missions": []}},
            ),
            None,
        )
        for mission_id in (7623, 7624)
    }
    missions = trials | {report.mission_id: report}
    with pytest.raises(ValueError):
        parse_cultivation({"mission_id": 7624, "target_level": 2}, missions)
    assert parse_cultivation({"mission_id": 7623, "target_level": 2}, missions) == (7623, 2)

import sqlite3
import unittest
from contextlib import closing

from pwm.game.global_missions import ACCEPTED, COMPLETED, TURNED_IN, initialize_missions, parse_missions

GUIDE = {
    "scene_class": 11,
    "npc": {"data_id": 5657, "position": [120, 299, 72], "radius": 4},
    "action": {"position": [123, 299, 72], "radius": 2},
}
LOST_SWORD = dict(
    GUIDE,
    mission_id=2447,
    prerequisite_id=None,
    npc={"data_id": 6386, "position": [256.69, 295.65, 46.39], "radius": 2},
)


class MissionPrerequisiteTest(unittest.TestCase):
    def test_interaction_turn_in_requires_an_interaction_objective(self):
        profiles = (
            dict(GUIDE, mission_id=311, turn_in_on_interaction=True),
            dict(
                GUIDE,
                mission_id=311,
                turn_in_on_interaction="yes",
                action=dict(GUIDE["action"], requires_interaction=True),
            ),
        )
        for profile in profiles:
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, "turn_in_on_interaction"):
                parse_missions(profile)

    def test_accepts_independent_branch_and_checks_configured_turn_in_on_the_same_role(self):
        missions = parse_missions(
            [
                dict(GUIDE, mission_id=105),
                dict(GUIDE, mission_id=254),
                LOST_SWORD,
                dict(
                    GUIDE,
                    mission_id=321,
                    prerequisite_id=254,
                    action={"loot": {"npc_data_id": 6191, "count": 4, "per_defeat": 2}},
                ),
            ]
        )
        with closing(sqlite3.connect(":memory:")) as database:
            database.execute("PRAGMA foreign_keys = ON")
            database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
            database.execute("INSERT INTO global_roles VALUES (1), (2)")
            initialize_missions(database)

            self.assertTrue(missions[2447].accept(database, 1))
            self.assertFalse(missions[254].accept(database, 1))
            self.assertFalse(missions[321].accept(database, 1))

            self.assertTrue(missions[105].accept(database, 1))
            self.assertTrue(missions[105].advance(database, 1, ACCEPTED, COMPLETED))
            self.assertTrue(missions[105].advance(database, 1, COMPLETED, TURNED_IN))
            self.assertTrue(missions[254].accept(database, 1))
            self.assertTrue(missions[254].advance(database, 1, ACCEPTED, COMPLETED))
            self.assertFalse(missions[321].accept(database, 1))

            self.assertTrue(missions[254].advance(database, 1, COMPLETED, TURNED_IN))
            self.assertFalse(missions[321].accept(database, 2))
            self.assertTrue(missions[321].accept(database, 1))
            self.assertFalse(missions[321].accept(database, 1))

    def test_rejects_invalid_or_unavailable_prerequisites(self):
        for prerequisite in (True, "105", 0, -1, 8192, 2447, 2448, 999):
            with self.subTest(prerequisite=prerequisite), self.assertRaisesRegex(ValueError, "prerequisite"):
                parse_missions(
                    [
                        dict(GUIDE, mission_id=105),
                        dict(LOST_SWORD, prerequisite_id=prerequisite),
                        dict(GUIDE, mission_id=2448),
                    ]
                )

    def test_excluded_ancestors_must_leave_an_open_prerequisite_route(self):
        """Detect exclusion conflicts through earlier stages while permitting an independent branch."""
        first, second, left, right, goal = range(7000, 7005)
        entries = [
            dict(GUIDE, mission_id=first),
            dict(GUIDE, mission_id=second, prerequisite_id=None),
            dict(GUIDE, mission_id=left, prerequisite_id=first),
            dict(GUIDE, mission_id=right, prerequisite_id=second),
        ]
        target = dict(GUIDE, mission_id=goal, prerequisite_any_of=[left, right])
        with self.assertRaises(ValueError):
            parse_missions([*entries, dict(target, excluded_missions=[first, second])])

        missions = parse_missions([*entries, dict(target, excluded_missions=[first])])
        self.assertEqual(missions[goal].prerequisites, (left, right))

        target = dict(GUIDE, mission_id=goal, prerequisite_id=left, excluded_missions=[first])
        with self.assertRaises(ValueError):
            parse_missions([*entries, target])

    def test_instance_and_mission_exclusions_must_leave_the_same_route_open(self):
        """Check that the character can enter the instance after satisfying the mission."""
        first, second, left, right, goal = 7010, 7011, 7020, 7021, 7030
        entries = [
            dict(GUIDE, mission_id=first),
            dict(GUIDE, mission_id=second, prerequisite_id=None),
            dict(GUIDE, mission_id=left, prerequisite_id=first),
            dict(GUIDE, mission_id=right, prerequisite_id=second),
        ]
        portal = {"scene_class": 185, "min_level": 2, "profession": 4, "excluded_missions": [first]}
        target = dict(GUIDE, mission_id=goal, action={"copy_scene": portal})
        for rule in (
            {"prerequisite_id": left},
            {"prerequisite_any_of": [left, right], "excluded_missions": [second]},
        ):
            with self.subTest(rule=rule), self.assertRaisesRegex(ValueError, "excludes every prerequisite route"):
                parse_missions([*entries, target | rule])

        missions = parse_missions([*entries, dict(target, prerequisite_any_of=[left, right])])
        self.assertEqual(missions[goal].prerequisites, (left, right))

    def test_exclusions_on_intermediate_steps_stay_on_their_own_branch(self):
        """Keep the same history through successive choices that share an earlier fork."""
        path = [
            dict(GUIDE, mission_id=1),
            dict(GUIDE, mission_id=2, prerequisite_id=None),
            dict(GUIDE, mission_id=3, prerequisite_any_of=[1, 2]),
            dict(GUIDE, mission_id=4, prerequisite_id=3, excluded_missions=[1]),
            dict(GUIDE, mission_id=5, prerequisite_id=3, excluded_missions=[2]),
        ]
        target = dict(GUIDE, mission_id=6, excluded_missions=[2])
        with self.assertRaisesRegex(ValueError, "excludes every prerequisite route"):
            parse_missions([*path, dict(target, prerequisite_id=4)])

        for choices in ([4, 5], [5, 4]):
            with self.subTest(choices=choices):
                missions = parse_missions([*path, dict(target, prerequisite_any_of=choices)])
                self.assertEqual(missions[6].prerequisites, tuple(choices))

    def test_exclusion_order_follows_the_profile_instead_of_numeric_ids(self):
        """Keep old restrictions across repeated forks with decreasing identifiers."""
        root = 5000
        path = [dict(GUIDE, mission_id=root)]
        for parent in range(root, root - 36, -3):
            left, right = parent - 1, parent - 2
            path.extend(
                [
                    dict(GUIDE, mission_id=left, prerequisite_id=parent, excluded_missions=[right]),
                    dict(GUIDE, mission_id=right, prerequisite_id=parent, excluded_missions=[left]),
                    dict(GUIDE, mission_id=parent - 3, prerequisite_any_of=[left, right]),
                ]
            )
        with self.assertRaisesRegex(ValueError, "excludes every prerequisite route"):
            parse_missions([*path, dict(GUIDE, mission_id=1, excluded_missions=[root])])

    def test_auto_only_follow_up_requires_a_route_from_each_alternative(self):
        """Reject unreachable branches while preserving explicit NPC acceptance."""
        first, second, follow_up = 7010, 7011, 7020
        first_branch = dict(GUIDE, mission_id=first, auto_accept_next=follow_up)
        second_branch = dict(GUIDE, mission_id=second, prerequisite_id=None)
        target = dict(
            GUIDE, mission_id=follow_up, npc=None, turn_in_npc=GUIDE["npc"], prerequisite_any_of=[first, second]
        )

        with self.assertRaisesRegex(ValueError, "automatic predecessor"):
            parse_missions([first_branch, second_branch, target])

        with self.assertRaisesRegex(ValueError, "automatic predecessor"):
            parse_missions([dict(GUIDE, mission_id=follow_up, npc=None, turn_in_npc=GUIDE["npc"])])

        missions = parse_missions([first_branch, dict(second_branch, auto_accept_next=follow_up), target])
        self.assertEqual(missions[follow_up].prerequisites, (first, second))
        missions = parse_missions([first_branch, second_branch, dict(target, npc=GUIDE["npc"])])
        self.assertIsNotNone(missions[follow_up].npc)

    def test_story_time_limit_only_applies_to_timed_event_routes(self):
        """Reject ambiguous deadline profiles before serving a character."""
        route = {
            "scene_class": 185,
            "min_level": 2,
            "profession": 4,
            "excluded_missions": [],
            "events": [{"story": 293}],
            "return_position": [120, 299, 72],
            "time_limit_seconds": 1200,
        }
        invalid = [{"time_limit_seconds": value} for value in (0, -1, True, 1.5, None)]
        for change in [*invalid, {"defeat_targets": [999]}, {"announce_first_event_on_assignment": True}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_missions(dict(GUIDE, mission_id=713, action={"copy_scene": route | change}))

    def test_older_story_progress_survives_the_deadline_migration(self):
        """Keep existing characters on the same phase without assigning a timer."""
        with closing(sqlite3.connect(":memory:")) as database:
            database.execute("CREATE TABLE global_missions (character_id, mission_id, stage, copy_event)")
            database.execute("INSERT INTO global_missions VALUES (1, 713, 1, 2)")
            initialize_missions(database)
            initialize_missions(database)
            self.assertEqual(
                database.execute(
                    "SELECT character_id, mission_id, stage, copy_event, copy_deadline FROM global_missions"
                ).fetchall(),
                [(1, 713, 1, 2, None)],
            )

    def test_copy_scene_admission_checks_level_and_excluded_mission_on_the_same_role(self):
        portal = {"scene_class": 185, "min_level": 2, "profession": 4, "excluded_missions": [1982]}
        alternate = dict(GUIDE, mission_id=1982)
        main = dict(GUIDE, mission_id=713, prerequisite_id=None, action={"copy_scene": portal})
        missions = parse_missions([alternate, main])
        copy_scene = missions[713].copy_scene
        role = {"id": 1, "level": 2, "profession": 4}
        with closing(sqlite3.connect(":memory:")) as database:
            initialize_missions(database)
            self.assertTrue(copy_scene.admits(database, role))
            self.assertFalse(copy_scene.admits(database, dict(role, level=1)))
            self.assertFalse(copy_scene.admits(database, dict(role, profession=1)))
            self.assertTrue(missions[1982].accept(database, 2))
            self.assertTrue(copy_scene.admits(database, role))
            self.assertTrue(missions[1982].accept(database, 1))
            self.assertFalse(copy_scene.admits(database, role))
            self.assertTrue(missions[1982].advance(database, 1, ACCEPTED, COMPLETED))
            self.assertTrue(missions[1982].advance(database, 1, COMPLETED, TURNED_IN))
            self.assertFalse(copy_scene.admits(database, role))

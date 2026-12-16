"""Check cumulative standings across practice matches."""

import sqlite3
import unittest
from contextlib import closing

from pwm.game import global_battle_standings as standings
from pwm.game.global_game import PracticeArmy, PracticeBattle, Scene
from pwm.game.local_round import configure_seasons


class ArmyStandingsTest(unittest.TestCase):
    def test_guild_identity_survives_reused_armies_and_switching_sides(self):
        seasons = configure_seasons([{"starts_at": 100, "ends_at": 200}, {"starts_at": 200, "ends_at": 300}])
        first, second = (PracticeArmy(i, str(i), (0, 0, 0)) for i in (2, 1))
        scene = Scene(147, (0, 0, 0), instance=2)
        with closing(sqlite3.connect(":memory:")) as database:
            database.row_factory = sqlite3.Row
            database.execute(standings.SCHEMA)
            standings.record(database, scene, PracticeBattle(101, (first, second)), first)
            self.assertEqual(standings.season_guilds(database, seasons, 110), {})
            database.execute(standings.GUILD_SCHEMA)
            with database:
                for start, guilds, winner in (
                    (110, (10, 20), first),
                    (115, (30, 40), first),
                    (120, (20, 10), second),
                    (200, (30, 10), None),
                ):
                    battle = PracticeBattle(start, (first, second))
                    self.assertTrue(standings.record(database, scene, battle, winner, guild_ids=guilds))
                    self.assertFalse(standings.record(database, scene, battle, winner, guild_ids=guilds))
            board = standings.season_guilds(database, seasons, 199)["147"]
            self.assertEqual(
                [(r["guild_id"], r["rank"], r["wins"], r["losses"]) for r in board],
                [(10, 1, 2, 0), (30, 2, 1, 0), (20, 3, 0, 2), (40, 3, 0, 1)],
            )
            current = standings.season_guilds(database, seasons, 200)["147"]
            self.assertEqual([(r["guild_id"], r["draws"]) for r in current], [(10, 1), (30, 1)])
            self.assertEqual(standings.season_guilds(database, seasons, 300), {})
            with self.assertRaises(sqlite3.IntegrityError):
                standings.record(database, scene, battle, None, guild_ids=(10, 30))

    def test_season_uses_match_start_and_never_falls_back_to_all_time_in_a_gap(self):
        seasons = configure_seasons(
            [{"starts_at": 200, "ends_at": 300}, {"starts_at": 100, "ends_at": 200}, {"starts_at": 400, "ends_at": 500}]
        )
        first, second = (PracticeArmy(index, name, (0, 0, 0)) for index, name in enumerate(("A", "B"), 1))
        scene = Scene(147, (0, 0, 0), instance=2)
        with closing(sqlite3.connect(":memory:")) as database:
            database.row_factory = sqlite3.Row
            database.execute(standings.SCHEMA)
            with database:
                recorded = []
                for start, winner in (
                    (99, second),
                    (100, first),
                    (199, first),
                    (200, second),
                    (299, None),
                    (300, first),
                    (200, second),
                ):
                    recorded.append(standings.record(database, scene, PracticeBattle(start, (first, second)), winner))
                self.assertEqual(recorded, [True] * 6 + [False])
            for now, expected in (
                (99, []),
                (100, [(1, 1), (2, 0)]),
                (199, [(1, 2), (2, 0)]),
                (200, [(2, 1), (1, 0)]),
                (299, [(2, 1), (1, 0)]),
                (300, []),
                (400, []),
            ):
                with self.subTest(now=now):
                    board = standings.leaders(database, scene_class=147, seasons=seasons, at=now)
                    self.assertEqual([(row["army_id"], row["wins"]) for row in board], expected)
            self.assertEqual(sum(row["wins"] for row in standings.leaders(database, scene_class=147)), 5)
            with self.assertRaises(ValueError):
                standings.leaders(database, scene_class=147, seasons=seasons)

    def test_distinct_instances_and_rematches_count_once_with_separate_modes(self):
        cedar, ash, elm = (
            PracticeArmy(index, name, (0, 0, 0)) for index, name in enumerate(("Cedar", "Ash", "Elm"), start=1)
        )
        first = Scene(147, (0, 0, 0), instance=1)
        second = Scene(147, (0, 0, 0), instance=2)
        other = Scene(800, (0, 0, 0), instance=1)
        with closing(sqlite3.connect(":memory:")) as database:
            database.row_factory = sqlite3.Row
            database.execute(standings.SCHEMA)
            battle = PracticeBattle(100, (cedar, ash))
            with database:
                standings.record(database, first, battle, cedar)
                standings.record(database, first, PracticeBattle(100, (ash, cedar)), cedar)
                standings.record(database, second, PracticeBattle(100, (ash, elm)), ash)
                standings.record(database, first, PracticeBattle(1200, (cedar, elm)), None)
                standings.record(database, other, battle, ash)
            with self.assertRaises(sqlite3.IntegrityError), database:
                standings.record(database, first, battle, ash)
            self.assertEqual(
                standings.leaders(database, scene_class=147),
                [
                    {"army_id": 1, "rank": 1, "wins": 1, "losses": 0, "draws": 1},
                    {"army_id": 2, "rank": 1, "wins": 1, "losses": 1, "draws": 0},
                    {"army_id": 3, "rank": 2, "wins": 0, "losses": 1, "draws": 1},
                ],
            )
            self.assertEqual(standings.leaders(database, scene_class=800)[0]["army_id"], 2)

"""Check cumulative standings across practice matches."""

from contextlib import closing
import sqlite3
import unittest

import global_battle_standings as standings
from global_game import PracticeArmy, PracticeBattle, Scene


class ArmyStandingsTest(unittest.TestCase):
    def test_distinct_instances_and_rematches_count_once_with_separate_modes(self):
        cedar, ash, elm = (PracticeArmy(index, name, (0, 0, 0))
                           for index, name in enumerate(("Cedar", "Ash", "Elm"), start=1))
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
            self.assertEqual(standings.leaders(database, scene_class=147), [
                {"army_id": 1, "rank": 1, "wins": 1, "losses": 0, "draws": 1},
                {"army_id": 2, "rank": 1, "wins": 1, "losses": 1, "draws": 0},
                {"army_id": 3, "rank": 2, "wins": 0, "losses": 1, "draws": 1},
            ])
            self.assertEqual(standings.leaders(database, scene_class=800)[0]["army_id"], 2)

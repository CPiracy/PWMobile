"""Exercise multiple independently owned practice pets across storage upgrades."""

import sqlite3
import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
from test_global_game import TEST_KEY, integer, position, scalar_fields

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc


class PracticeRosterTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    ticket = fixture.GlobalGameTest.ticket
    flush_commands = fixture.GlobalGameTest.flush_commands

    def test_select_and_replace_after_migrating_one_owned_pet(self):
        """Keep old identity, reject duplicates and persist the chosen companion."""
        spawn = (6.0, 3.0, 15.0)

        def habitat(species, name):
            return Scene(
                9000 + species,
                spawn,
                npcs=(SceneNpc(88, species, spawn, 1, 0),),
                practice_pet={"role_id": 1, "data_id": species, "name": name, "tame_target_id": 88},
            )

        first, second = habitat(73, "Basil"), habitat(51, "Moss")
        serve = partial(
            self.serve, first, extra_scenes=(second,), game_factory=partial(GlobalGameServer, scene_players=True)
        )

        def enter(client, active):
            self.take(client, 10003)
            client.send(11271, integer(1, 1))
            for message in (12354, 12035, 10954, 12507):
                self.take(client, message)
            roster = self.take(client, 12852, repeated=True)
            self.assertEqual(dict(roster)[2], active)
            records = [dict(scalar_fields(entry)) for tag, entry in roster if tag == 1]
            self.assertEqual([(r[1], r[2], r[4]) for r in records], [(73, 65, b"Basil"), (51, 0, b"Moss")])
            self.assertEqual(records[0][5], 1)
            self.assertGreater(records[1][5], 2147483647)
            client.send(10276, integer(1, 1))
            self.take(client, 10870)
            return records[1][5]

        def summon(client, species):
            cast = integer(1, 51101) + position((*spawn, -1.5, *([0.0] * 6)), start=3)
            client.send(12890, cast)
            actor = dict(scalar_fields(self.take(client, 11851)[1]))
            self.assertEqual(actor[2], species)
            self.assertEqual(self.take(client, 11872), {1: 1, 2: actor[1]})
            return actor[1]

        with serve() as (web, game):
            game.create_role("local", "Caretaker", {2: 0, 3: 1}, ())
            with closing(web.connect()) as database:
                database.executescript("""
                    DROP TABLE global_practice_tames;
                    CREATE TABLE global_practice_tames (
                        character_id INTEGER PRIMARY KEY, data_id INTEGER, name TEXT, hunger INTEGER,
                        battle_selected INTEGER, skill_id TEXT, skill_slot TEXT
                    );
                    INSERT INTO global_practice_tames VALUES (1, 73, 'Basil', 65, 1, 'light', 'aid');
                """)

        with serve() as (web, game):
            self.assertFalse(game.grant_practice_tame("second", second.practice_pet))
            self.assertTrue(game.grant_practice_tame("local", second.practice_pet))
            self.assertFalse(game.grant_practice_tame("local", first.practice_pet))
            game.create_role("second", "Watcher", {2: 0, 3: 1}, ())
            with (
                self.connect(game, self.ticket(web, TEST_KEY)[1]) as client,
                self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as watcher,
            ):
                guid = enter(client, 1)
                self.take(watcher, 10003)
                watcher.send(11271, integer(1, 2))
                for message in (12354, 12035, 10954, 12507):
                    self.take(watcher, message)
                self.assertEqual(self.take(watcher, 12852), {2: 0, 3: 1})
                watcher.send(10276, integer(1, 1))
                self.take(watcher, 10870)
                self.take(watcher, 12507)
                self.take(client, 12507)
                watcher.send(13022, integer(1, guid))
                self.flush_commands(watcher)
                actor = summon(client, 73)
                self.assertEqual(dict(scalar_fields(self.take(watcher, 11851)[1]))[2], 73)
                client.send(13022, integer(1, guid + 1))
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_selection BEFORE UPDATE OF battle_selected ON global_practice_tames
                        WHEN NEW.battle_selected = 1 BEGIN SELECT RAISE(ABORT, 'selection unavailable'); END
                    """)
                    client.send(13022, integer(1, guid))
                    self.flush_commands(client)
                    self.flush_commands(watcher)
                    self.assertEqual(
                        [
                            row[0]
                            for row in database.execute(
                                "SELECT pet_guid FROM global_practice_tames WHERE battle_selected = 1"
                            )
                        ],
                        [1],
                    )
                    database.execute("DROP TRIGGER reject_selection")
                client.send(13022, integer(1, guid))
                self.assertEqual(self.take(client, 12044), {1: guid})
                self.assertEqual(self.take(client, 10528), {1: actor})
                self.assertEqual(self.take(client, 11872), {1: 0, 2: actor})
                self.flush_commands(client)
                self.assertEqual(self.take(watcher, 10528), {1: actor})
                summon(client, 51)
                self.assertEqual(dict(scalar_fields(self.take(watcher, 11851)[1]))[2], 51)

        with serve() as (web, game), self.connect(game, self.ticket(web, TEST_KEY)[1]) as client:
            self.assertEqual(enter(client, guid), guid)
            summon(client, 51)
            with closing(sqlite3.connect(self.database)) as database:
                rows = database.execute("""
                    SELECT data_id, battle_selected, skill_id, skill_slot
                    FROM global_practice_tames ORDER BY pet_guid
                """).fetchall()
                self.assertEqual(rows, [(73, 0, "light", "aid"), (51, 1, None, None)])

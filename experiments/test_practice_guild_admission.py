"""Distinguish operator observation from native Guild League admission."""

from contextlib import closing
from functools import partial
import unittest

from global_game import GlobalGameServer, Scene, SceneNpc
from global_wire import integer, scalar_fields
import local_guild
import test_global_game as fixture
import test_practice_admission as practice_fixture


class PracticeGuildAdmissionTest(unittest.TestCase):
    """Use a guild-bound authored match and the existing observation route."""

    setUp = practice_fixture.PracticeAdmissionTest.setUp
    serve = practice_fixture.PracticeAdmissionTest.serve
    ticket = practice_fixture.PracticeAdmissionTest.ticket
    connect = practice_fixture.PracticeAdmissionTest.connect
    take_body = practice_fixture.PracticeAdmissionTest.take_body
    take = practice_fixture.PracticeAdmissionTest.take
    create = practice_fixture.PracticeAdmissionTest.create
    read_scene = practice_fixture.PracticeAdmissionTest.read_scene
    replies = practice_fixture.PracticeAdmissionTest.replies

    def test_operator_observation_does_not_make_an_invited_role_a_player(self):
        """Keep observing separate from accepted membership and native entry."""
        lobby_id, target, skill, reward = range(9760, 9764)
        arena = Scene(147, (0, 0, 0), instance=46, exit_to=lobby_id,
                      npcs=(SceneNpc(target, 9764, (1, 0, 0), 1, 2),))
        accounts = fixture.ACCOUNTS | {"founder": "synthetic-guild-league-founder-key"}
        combat = {"attacks": [{"profession": 1, "skill_id": skill, "min_level": 1,
                               "damage": 1, "radius": 3, "cooldown_ms": 1000}],
                  "targets": [{"scene_class": arena.class_id, "server_id": target, "hp": 1}]}

        def serve(start):
            """Start a new match with the same arena, roles and assigned guilds."""
            lobby = Scene(lobby_id, (3, 0, 0), practice_admission={
                "scene_class": arena.class_id, "role_ids": [1, 2], "guild_ids": [1, 2],
                "battle": {"start_at": start, "score_target": target, "finish_on_target": True,
                           "reward": {"item_id": reward, "quantity": 1},
                           "armies": [{"id": 9765, "name": "Cedar", "home": (0, 0, 0)},
                                      {"id": 9766, "name": "Birch", "home": (1, 0, 0)}]},
            })
            return self.serve(lobby, accounts=accounts, extra_scenes=(arena,), combat=combat,
                              bag={"slots": 2, "items": {str(reward): {"max_stack": 10, "bound": True}}},
                              starting_stats=fixture.LAB_STARTING_STATS,
                              game_factory=partial(GlobalGameServer, scene_players=True))

        def acknowledge(client):
            """Return the ordinary replies to scene acknowledgment."""
            client.send(10276, integer(1, 1))
            return dict(self.replies(client))

        def select(client, scene):
            """Select the listed role and check its saved scene on a new socket."""
            self.take(client, 10003)
            client.send(11271, integer(1, 1))
            self.take(client, 12354)
            self.take(client, 12035)
            assignment = self.take(client, 10954)
            self.assertEqual((assignment[1], assignment[5]), (scene, 1))
            self.take(client, 12507)
            return acknowledge(client)

        def observer(client, packets):
            """Check that the observation assignment never grants scoring."""
            board = sorted({11155, 13057, 10943} & packets.keys())
            client.send(12890, integer(1, skill) + integer(2, target))
            combat = sorted({10672, 13057, 10943, 10408} & dict(self.replies(client)).keys())
            self.assertEqual((board, combat), ([], []))

        def assigned(packets, scene):
            """Check the target scene for an explicit entry or exit."""
            fields = dict(scalar_fields(packets[10954]))
            self.assertEqual((fields[1], fields[5]), (scene, 1))

        with serve(1000) as (web, game):
            web.clock = lambda: 1000
            for role, account in enumerate(accounts, start=1):
                self.assertEqual(game.create_role(account, f"GuildLeagueRole{role}", {2: 0, 3: 1}, ())["id"], role)
            with closing(web.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                local_guild.create(database, 3, "Cedar")
                local_guild.create(database, 2, "Birch")
                local_guild.invite(database, local_guild.membership(database, 2), "second", 1)
                local_guild.accept(database, 1, 2)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                select(client, lobby_id)
                client.send(11449)
                self.assertNotIn(10954, dict(self.replies(client)))
                self.assertTrue(game.transfer_role("local", 1, arena.class_id))
                assigned(dict(self.replies(client)), arena.class_id)
                observer(client, acknowledge(client))
            with closing(web.connect()) as database:
                database.execute("ALTER TABLE global_practice_match_entries DROP COLUMN is_observer")

        with serve(1000) as (web, game):
            web.clock = lambda: 1000
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                observer(client, select(client, arena.class_id))
            with closing(web.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                local_guild.leave(database, local_guild.membership(database, 1), 1)
                local_guild.invite(database, local_guild.membership(database, 3), "founder", 1)
                local_guild.accept(database, 1, 1)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                observer(client, select(client, arena.class_id))
                with closing(web.connect()) as database:
                    observer_flag, = database.execute("""
                        SELECT is_observer FROM global_practice_match_entries WHERE character_id = 1
                    """).fetchone()
                    self.assertEqual(observer_flag, 1)
                client.send(10449)
                assigned(dict(self.replies(client)), lobby_id)
                acknowledge(client)
                self.assertTrue(game.transfer_role("local", 1, arena.class_id))
                assigned(dict(self.replies(client)), arena.class_id)
                observer(client, acknowledge(client))
                client.send(10449)
                assigned(dict(self.replies(client)), lobby_id)
                acknowledge(client)
                client.send(11449)
                assigned(dict(self.replies(client)), arena.class_id)
                self.assertTrue({11155, 13057}.issubset(acknowledge(client)))
                with closing(web.connect()) as database, database:
                    database.execute("BEGIN IMMEDIATE")
                    local_guild.leave(database, local_guild.membership(database, 1), 1)
                self.assertNotIn(10954, dict(self.replies(client)))

        with (serve(1000) as (web, game),
              self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client):
            web.clock = lambda: 1000
            self.assertTrue({11155, 13057}.issubset(select(client, arena.class_id)))

        with (serve(2000) as (web, game),
              self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client):
            web.clock = lambda: 2000
            select(client, lobby_id)
            client.send(11449)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_practice_battle_reward_receipts")
                                 .fetchone()[0], 0)

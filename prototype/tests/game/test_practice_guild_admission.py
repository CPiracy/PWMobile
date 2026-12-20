"""Distinguish operator observation from native Guild League admission."""

import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from functools import partial

import test_global_game as fixture
import test_practice_admission as practice_fixture
from loopback_client import assert_game_config
from protocol.fixture_fields import integer, scalar_fields

from pwm.game import global_battle_standings, local_guild
from pwm.game.global_game import GlobalGameServer, PracticeArmy, PracticeBattle, Scene, SceneNpc
from pwm.game.local_round import configure_seasons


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

    def test_native_supreme_season_config_spans_the_server_boundary(self):
        """Publish the same client calendar on both sides of an authored boundary."""
        origin = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(hours=8)
        start = int(origin.timestamp())
        span = int(timedelta(days=56).total_seconds())
        boundary = start + span
        city = Scene(9750, (0, 0, 0))
        game_factory = partial(GlobalGameServer, league_ranking_ui=True)
        with self.serve(city, game_factory=game_factory) as (web, game):
            web.round_seasons = configure_seasons(
                [
                    {"starts_at": start, "ends_at": boundary},
                    {"starts_at": boundary, "ends_at": boundary + span},
                ]
            )
            fields = {1095: 20261201000000, 1096: 56, 1097: 20261201000000, 1098: 56}
            cleared = {1096: 0, 1098: 0}
            for now, expected in (
                (start - 1, cleared),
                (boundary - 1, fields),
                (boundary, fields),
                (boundary + span, cleared),
            ):
                with self.subTest(now=now), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    web.clock = lambda: now
                    self.take(client, 10003)
                    if now == start - 1:
                        role = self.create(client, "SeasonPilot")
                    else:
                        client.send(11271, integer(1, role))
                        self.take(client, 12354)
                    self.read_scene(
                        client,
                        role,
                        class_id=city.class_id,
                        config={
                            8: 1,
                            40: 1,
                            215: 17,
                            300: 1,
                            587: 0,
                            **expected,
                        },
                    )
                    if expected is fields:
                        days = (now - start) // 86_400
                        labels = 1 + days // 56, 1 + days % 56 // 14
                        self.assertEqual(labels, (1, 4) if now < boundary else (2, 1))
                    if now == boundary:
                        client.send(10276, integer(1, 1))
                        self.replies(client)
                        with game.connections_lock:
                            handler = next(
                                connection for connection in game.connections if connection.scene_acknowledged
                            )
                        now = boundary + span
                        handler.periodic_update()
                        assert_game_config(
                            self,
                            client,
                            {
                                8: 1,
                                40: 1,
                                215: 17,
                                300: 1,
                                587: 0,
                                **cleared,
                            },
                        )

    def test_native_league_tables_and_weekly_history_follow_the_server_calendar(self):
        """Check ranking selectors and both history tabs before and after the weekly reset."""
        boundary = 605_000
        windows = [{"starts_at": 100, "ends_at": boundary}, {"starts_at": boundary, "ends_at": 700_000}]
        city = Scene(9750, (0, 0, 0))
        now = boundary - 1
        game_factory = partial(GlobalGameServer, league_ranking_ui=True)
        with (
            self.serve(city, game_factory=game_factory) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as first,
            self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as second,
        ):
            web.round_seasons = configure_seasons(windows)
            web.clock = lambda: now
            for client, role, name in ((first, 1, "CedarRole"), (second, 2, "RiverRole")):
                self.take(client, 10003)
                self.assertEqual(self.create(client, name), role)
                self.read_scene(client, role, class_id=city.class_id, config={8: 1, 40: 1, 215: 17, 300: 1, 587: 0})
                client.send(10276, integer(1, 1))
                self.replies(client)
            armies = (PracticeArmy(1, "A", (0, 0, 0)), PracticeArmy(2, "B", (0, 0, 0)))
            with closing(web.connect()) as database, database:
                database.execute(global_battle_standings.SCHEMA)
                database.execute(global_battle_standings.GUILD_SCHEMA)
                local_guild.create(database, 1, "Cedar")
                local_guild.create(database, 2, "River")
                for mode, start, winner in (
                    (147, boundary - 1, 0),
                    (3542, 100, 1),
                    (3542, boundary - 1, 1),
                    (800, boundary - 1, 1),
                    (147, boundary, 1),
                    (516, boundary, 0),
                ):
                    global_battle_standings.record(
                        database,
                        Scene(mode, (0, 0, 0)),
                        PracticeBattle(start, armies),
                        armies[winner],
                        guild_ids=(1, 2),
                    )

            def read(client, request, response, body):
                """Query one standings table and require a matching response."""
                client.send(request, body)
                packets = dict(self.replies(client))
                self.assertIn(response, packets)
                return list(scalar_fields(packets[response]))

            def table(client, kind):
                """Extract names, points and ranks from a single table."""
                fields = read(client, 12802, 11156, integer(1, kind) + integer(2, 0))
                self.assertEqual([value for field, value in fields if field == 1], [kind])
                return [[value for field, value in fields if field == key] for key in (103, 106, 117)]

            self.assertEqual(read(first, 11369, 11279, b""), [(1, 1), (2, b"Cedar"), (3, 1)])
            self.assertEqual(read(second, 11369, 11279, b""), [(1, 2), (2, b"River"), (3, 2)])
            for instant, guild_first, supreme_first, result, score, history_indices in (
                (boundary - 1, b"Cedar", b"River", 0, 1, [0]),
                (boundary, b"River", b"Cedar", 2, 0, [1, 0]),
            ):
                now = instant
                self.assertEqual(table(first, 16), [[guild_first, supreme_first], [1, 0], [1, 2]])
                self.assertEqual(table(second, 120), [[supreme_first, guild_first], [1, 0], [1, 2]])
                season_wins = 2 if instant < boundary else 1
                self.assertEqual(table(second, 121), [[supreme_first, guild_first], [season_wins, 0], [1, 2]])
                battles = read(first, 10361, 12666, integer(1, 0))
                self.assertIn((1, score), battles)
                self.assertIn((2, b"RiverRole"), battles)
                self.assertIn((4, result), battles)
                ranks = read(first, 11600, 10378, integer(1, 0))
                self.assertEqual([value for field, value in ranks if field == 2], history_indices)

            self.assertEqual(read(first, 10361, 12666, integer(1, 0) * 2), battles)
            self.assertEqual(read(first, 11600, 10378, integer(1, 0) * 2), ranks)
            for original, final in ((16, 120), (120, 16)):
                with self.subTest(original=original, final=final):
                    query = integer(1, original) + integer(2, 1) + integer(1, final) + integer(2, 0)
                    canonical = read(first, 12802, 11156, integer(1, final) + integer(2, 0))
                    self.assertEqual(read(first, 12802, 11156, query), canonical)

    def test_season_calendar_gates_only_new_guild_league_entries(self):
        """Keep new entries in the match's season while old participants receive their result."""
        boundary = 1100
        adjacent = [{"starts_at": 900, "ends_at": boundary}, {"starts_at": boundary, "ends_at": 3000}]
        gap = [{"starts_at": 800, "ends_at": 900}, {"starts_at": boundary, "ends_at": 3000}]
        cases = (
            ("old match", 147, 1000, adjacent, boundary - 1, True),
            ("new match", 147, boundary, adjacent, boundary - 1, False),
            ("calendar gap", 147, 1000, gap, 1000, False),
            ("no calendar", 147, 1000, None, boundary, True),
            ("other arena", 800, 1000, gap, 1000, True),
        )
        for name, arena_id, start, calendar, now, allowed in cases:
            with self.subTest(case=name):
                self.database = self.directory / f"league-season-{name}.sqlite3"
                lobby_id, target = 9750, 9751
                arena = Scene(
                    arena_id, (0, 0, 0), instance=46, exit_to=lobby_id, npcs=(SceneNpc(target, 9752, (1, 0, 0), 1, 2),)
                )
                lobby = Scene(
                    lobby_id,
                    (3, 0, 0),
                    practice_admission={
                        "scene_class": arena_id,
                        "role_ids": [1, 2],
                        "battle": {
                            "start_at": start,
                            "score_target": target,
                            "armies": [
                                {"id": 9753, "name": "Cedar", "home": (0, 0, 0)},
                                {"id": 9754, "name": "Birch", "home": (1, 0, 0)},
                            ],
                        },
                    },
                )
                combat = {
                    "attacks": [
                        {
                            "profession": 1,
                            "skill_id": 9755,
                            "min_level": 1,
                            "damage": 1,
                            "radius": 3,
                            "cooldown_ms": 1000,
                        }
                    ],
                    "targets": [{"scene_class": arena_id, "server_id": target, "hp": 1}],
                }
                factory = partial(GlobalGameServer, scene_players=True)
                with (
                    self.serve(
                        lobby,
                        extra_scenes=(arena,),
                        combat=combat,
                        game_factory=factory,
                        starting_stats=fixture.LAB_STARTING_STATS,
                    ) as (web, game),
                    self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as first,
                    self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as second,
                ):
                    web.round_seasons = configure_seasons(calendar)
                    web.clock = lambda: now
                    for client, role, role_name in ((first, 1, "SeasonCedar"), (second, 2, "SeasonBirch")):
                        self.take(client, 10003)
                        self.assertEqual(self.create(client, role_name), role)
                        self.read_scene(client, role, class_id=lobby_id)
                        client.send(10276, integer(1, 1))
                        self.replies(client)

                    def enter(client, expected):
                        """Check the new assignment and acknowledge it when admitted."""
                        client.send(11449)
                        packets = dict(self.replies(client))
                        self.assertEqual(10954 in packets, expected)
                        if expected:
                            self.assertEqual(dict(scalar_fields(packets[10954]))[1], arena_id)
                            client.send(10276, integer(1, 1))
                            self.assertIn(11155, dict(self.replies(client)))

                    enter(first, allowed)
                    if name == "new match":
                        now = boundary
                        enter(first, True)
                    elif name == "old match":
                        now = boundary
                        enter(second, False)
                        now = start + 900
                        game.service_actions()
                        self.assertEqual({self.take(first, 12487)[1] for _ in range(2)}, {1, 2})
                        self.assertEqual(self.take(first, 10943), {1: 2**64 - 1})
                        self.assertNotIn(10943, dict(self.replies(second)))
                        with closing(web.connect()) as database:
                            result = database.execute("SELECT start_at, winner FROM global_battle_standings").fetchone()
                            self.assertEqual(tuple(result), (start, None))

    def test_operator_observation_does_not_make_an_invited_role_a_player(self):
        """Keep observing separate from accepted membership and native entry."""
        lobby_id, target, skill, reward = range(9760, 9764)
        arena = Scene(147, (0, 0, 0), instance=46, exit_to=lobby_id, npcs=(SceneNpc(target, 9764, (1, 0, 0), 1, 2),))
        accounts = fixture.ACCOUNTS | {"founder": "synthetic-guild-league-founder-key"}
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": arena.class_id, "server_id": target, "hp": 1}],
        }

        def serve(start):
            """Start a new match with the same arena, roles and assigned guilds."""
            lobby = Scene(
                lobby_id,
                (3, 0, 0),
                practice_admission={
                    "scene_class": arena.class_id,
                    "role_ids": [1, 2],
                    "guild_ids": [1, 2],
                    "battle": {
                        "start_at": start,
                        "score_target": target,
                        "finish_on_target": True,
                        "reward": {"item_id": reward, "quantity": 1},
                        "armies": [
                            {"id": 9765, "name": "Cedar", "home": (0, 0, 0)},
                            {"id": 9766, "name": "Birch", "home": (1, 0, 0)},
                        ],
                    },
                },
            )
            return self.serve(
                lobby,
                accounts=accounts,
                extra_scenes=(arena,),
                combat=combat,
                bag={"slots": 2, "items": {str(reward): {"max_stack": 10, "bound": True}}},
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            )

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
                    (observer_flag,) = database.execute("""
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

        with serve(1000) as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: 1000
            self.assertTrue({11155, 13057}.issubset(select(client, arena.class_id)))

        with serve(2000) as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: 2000
            select(client, lobby_id)
            client.send(11449)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database:
                self.assertEqual(
                    database.execute("SELECT COUNT(*) FROM global_practice_battle_reward_receipts").fetchone()[0], 0
                )

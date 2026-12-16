"""Verify personal guild rank spending in an authored TCP profile."""

import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial
from unittest.mock import patch

import test_global_game as game_tests
from protocol.examples import example_body

from pwm.game import local_guild
from pwm.game.global_combat import SHOW_DAMAGE, TARGET_DAMAGE_FROM_PLAYER, TARGET_HP, USE_SKILL
from pwm.game.global_craft import contribution_balance, save_craft_contribution
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_guild_training import parse_training
from pwm.game.global_inventory import MAX_ITEM_INTEGER, BagItem, BagProfile
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.global_wire import integer, scalar_fields

SCENE = Scene(739090, (5.0, 9.0, 14.0))
INDEX = 4
GUILD = 1
TOKEN = 739091
PROFILE = {
    "attribute_index": INDEX,
    "guild_limits": {str(GUILD): 2},
    "rank_costs": [
        {"contribution": 3, "silver": 7},
        {"contribution": 9, "silver": 11},
        {"contribution": 1, "silver": 1},
    ],
}
BAG = {
    "slots": 2,
    "items": {
        str(TOKEN): {
            "max_stack": 1,
            "bound": True,
            "can_batch_use": False,
            "grant_contribution": 2,
        }
    },
}


class AuthoredGuildTrainingTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take

    def replies(self, client):
        """Return the application packets queued before a heartbeat response.

        Args:
            client: Authenticated loopback test client.

        Returns:
            Prior application packets in order.
        """
        client.send(1)
        messages = []
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet == (1, b""):
                client.send(2)
            else:
                messages.append(packet)
        return messages

    def enter(self, client, role):
        """Select a saved role's authored scene and confirm its arrival.

        Args:
            client: Authenticated loopback client for the selected role.
            role: Character GUID.

        Returns:
            Application packets sent for the scene acknowledgement.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        config = self.take(client, 12035)
        self.assertEqual({tag: config.get(tag) for tag in (40, 319)}, {40: 1, 319: 1})
        self.assertEqual(self.take(client, 10954)[1], SCENE.class_id)
        self.take(client, 12507)
        client.send(10276, integer(1, 1))
        return self.replies(client)

    def assert_snapshot(self, messages, rank, *, guild=GUILD, hall_level=2, opened=1):
        """Verify the current hall and all indexed training lists.

        Args:
            messages: Packets received during scene confirmation or refresh.
            rank: Expected personal rank in the configured attribute.
            guild: Expected guild GUID.
            hall_level: Expected authored guild hall level.
            opened: Expected configured direction state.
        """
        (payload,) = [payload for message, payload in messages if message == 11279]
        fields = list(scalar_fields(payload))
        self.assertEqual(dict(fields)[1], guild)
        self.assertEqual(dict(fields)[26], hall_level)
        for field, selected in ((28, opened), (29, rank), (30, 0)):
            self.assertEqual(
                [value for tag, value in fields if tag == field],
                [selected if index == INDEX else 0 for index in range(45)],
            )

    def seed_role(self, game, account_id, name, *, contribution, silver):
        """Create a role funded through the shared Contribution and silver stores.

        Args:
            game: Open authored game service.
            account_id: Owning account ID.
            name: Synthetic role name.
            contribution: Fixture's starting Contribution.
            silver: Fixture's starting silver.

        Returns:
            The saved role GUID.
        """
        role = game.create_role(account_id, name, {2: 0, 3: 1}, ())["id"]
        with closing(game.world.connect()) as database, database:
            database.execute("BEGIN IMMEDIATE")
            save_craft_contribution(database, role, contribution)
            save_wallet_balance(database, role, SILVER_COIN, silver)
        return role

    def test_sort_redeems_contribution_and_silver_as_one_change(self):
        """Keep both stacks at the contribution cap and publish only committed totals."""
        factory = partial(GlobalGameServer, guild_training=PROFILE)
        bag = BagProfile(
            4,
            {
                802: BagItem(99, True, wallet_credit=(SILVER_COIN, 10000), can_batch_use=True),
                858: BagItem(99, True, restore_resource="contribution", restore_amount=10, can_batch_use=True),
            },
        )
        serve = partial(self.serve, SCENE, bag=bag, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        request = example_body(10562, "sort_silver_and_contribution")
        with serve() as (web, game):
            role = self.seed_role(game, "local", "PineMint", contribution=MAX_ITEM_INTEGER - 19, silver=7)
            with self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
                self.enter(client, role)
                for item, count in ((802, 1), (858, 2)):
                    self.assertTrue(game.grant_item("local", role, item, count))
                    self.take(client, 10408)
                client.send(10562, request)
                self.assertEqual(self.replies(client), [])
                with closing(web.connect()) as db, db:
                    self.assertEqual(wallet_balance(db, role, SILVER_COIN, 0), 7)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0], 2)
                    save_craft_contribution(db, role, MAX_ITEM_INTEGER - 20)
                client.send(10562, request)
                packets = self.replies(client)
                self.assertEqual([code for code, _ in packets], [10408, 10408, 12432])
                self.assertEqual(packets[-1][1], example_body(12432, "sort_contribution_cap"))
                self.assertEqual(dict(scalar_fields(packets[-1][1])), {1: role, 10: 10007, 32: MAX_ITEM_INTEGER})
                client.send(10562, request)
                self.assertEqual(self.replies(client), [])
        with serve() as (web, game), self.connect(game, self.ticket(web, game_tests.TEST_KEY)[1]) as client:
            packets = self.enter(client, role)
            totals = [dict(scalar_fields(body)) for code, body in packets if code == 12432]
            self.assertIn((10007, MAX_ITEM_INTEGER), [(row.get(10), row.get(32)) for row in totals])

    def test_member_pays_both_balances_and_restores_rank_up_to_hall_limit(self):
        """Keep refusals invisible to ranks and wallets, including after restart."""
        factory = partial(GlobalGameServer, guild_training=PROFILE)
        serve = partial(self.serve, SCENE, bag=BAG, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        request = integer(1, INDEX) + integer(2, GUILD) + integer(3, 0)
        with serve() as (web, game):
            chief = game.create_role("local", "PineKeeper", {2: 0, 3: 1}, ())["id"]
            member = self.seed_role(game, "second", "ReedMarker", contribution=11, silver=6)
            outsider = self.seed_role(game, "local", "FallowMap", contribution=30, silver=30)
            with closing(game.world.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                local_guild.create(database, chief, "Daystone Crew")
                self.assertEqual(local_guild.membership(database, chief)["id"], GUILD)
                local_guild.apply(database, chief, "local", {"action": "invite", "target": member})
                local_guild.accept(database, member, GUILD)
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.assertFalse(any(message == 11279 for message, _ in self.enter(client, outsider)))
                client.send(12639, request)
                self.assertEqual(self.replies(client), [])

            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.assert_snapshot(self.enter(client, member), 0)
                client.send(12639, request)
                self.assertEqual(self.replies(client), [])
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0)

                with closing(game.world.connect()) as database:
                    save_wallet_balance(database, member, SILVER_COIN, 30)
                for wrong in (
                    integer(1, INDEX) + integer(2, GUILD + 1) + integer(3, 0),
                    integer(1, INDEX + 1) + integer(2, GUILD) + integer(3, 0),
                    integer(1, INDEX) + integer(2, GUILD) + integer(3, 1),
                    request + integer(3, 0),
                    request[:-1],
                ):
                    with self.subTest(payload=wrong.hex()):
                        client.send(12639, wrong)
                        self.assertEqual(self.replies(client), [])
                client.send(12639, request)
                self.assertEqual(self.take(client, 10152), {1: INDEX, 2: 1, 3: 0, 4: 8, 5: 23})
                client.send(12639, request)
                self.assertEqual(self.replies(client), [])

                self.assertTrue(game.grant_item("second", member, TOKEN, 1))
                stack = dict(scalar_fields(self.take(client, 10408)[3]))
                client.send(10894, integer(1, 0) + integer(2, stack[2]) + integer(3, 1))
                self.take(client, 10408)
                self.assertEqual(self.take(client, 12432), {1: member, 32: 10})

                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_training BEFORE UPDATE ON global_guild_training
                        BEGIN
                            SELECT RAISE(ABORT, 'fixture interrupted training');
                        END
                    """)
                client.send(12639, request)
                self.assertIsNone(client.receive_before_disconnect())
                with closing(game.world.connect()) as database:
                    self.assertEqual(contribution_balance(database, member, 0), 10)
                    self.assertEqual(wallet_balance(database, member, SILVER_COIN, 0), 23)
                    database.execute("DROP TRIGGER reject_training")

            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.assert_snapshot(self.enter(client, member), 1)
                client.send(12639, request)
                self.assertEqual(self.take(client, 10152), {1: INDEX, 2: 2, 3: 0, 4: 1, 5: 12})
                client.send(12639, request)
                self.assertEqual(self.replies(client), [])

        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                messages = self.enter(client, member)
                self.assert_snapshot(messages, 2)
                self.assertIn(
                    {1: member, 10: 12, 32: 1},
                    [dict(scalar_fields(payload)) for msg, payload in messages if msg == 12432],
                )
                client.send(12639, request)
                self.assertEqual(self.replies(client), [])

            with closing(game.world.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_guild_training").fetchone()[0], 1)
                self.assertEqual(
                    [
                        tuple(row)
                        for row in database.execute("""
                    SELECT role_id, contribution FROM global_craft_contribution ORDER BY role_id
                """)
                    ],
                    [(member, 1), (outsider, 30)],
                )
                self.assertEqual(
                    [
                        tuple(row)
                        for row in database.execute("""
                    SELECT character_id, balance FROM global_wallet WHERE currency_type = 0 ORDER BY character_id
                """)
                    ],
                    [(member, 12), (outsider, 30)],
                )

    def test_move_to_lower_hall_preserves_rank_and_uses_current_cap(self):
        """Retain the role's attack bonus across hall changes and restarts."""
        high, low = 1, 2
        profile = PROFILE | {
            "guild_limits": {str(high): 4, str(low): 2},
            "guild_hall_levels": {str(high): 2, str(low): 1},
            "rank_costs": [*PROFILE["rank_costs"], {"contribution": 1, "silver": 1}],
        }
        target, legacy_target = 739092, 739093
        skill, followup = 739094, 739095
        scene = replace(
            SCENE, npcs=tuple(SceneNpc(actor_id, actor_id, SCENE.spawn, 1, 0) for actor_id in (target, legacy_target))
        )
        combat = {
            "attacks": [
                {
                    "profession": 1,
                    "skill_id": skill,
                    "followup_skill_ids": [followup],
                    "min_level": 1,
                    "damage": 10,
                    "radius": 2,
                    "cooldown_ms": 1000,
                }
            ],
            "targets": [
                {"scene_class": scene.class_id, "server_id": actor_id, "hp": hp}
                for actor_id, hp in ((target, 64), (legacy_target, 20))
            ],
        }
        factory = partial(GlobalGameServer, guild_training=profile | {"basic_damage_per_rank": 2})
        serve = partial(
            self.serve, scene, game_factory=factory, combat=combat, starting_stats=game_tests.LAB_STARTING_STATS
        )
        now = 1_000_000_000
        self.enterContext(patch("pwm.game.global_game.time_ns", side_effect=lambda: now))

        def attack(client, hp, damage, *, actor=target, attack_skill=skill):
            """Assert the target health and damage from one committed attack.

            Args:
                client: Attacking role's local TCP connection.
                hp: Expected target health, or None for a cooldown refusal.
                damage: Expected applied damage when the attack commits.
                actor: Target object GUID.
                attack_skill: Basic skill or its follow-up.
            """
            client.send(USE_SKILL, integer(1, attack_skill) + integer(2, actor))
            impacts = [
                (message, dict(scalar_fields(body)))
                for message, body in self.replies(client)
                if message in (TARGET_HP, SHOW_DAMAGE)
            ]
            self.assertEqual(
                impacts,
                []
                if hp is None
                else [
                    (TARGET_HP, {1: actor, 2: hp}),
                    (SHOW_DAMAGE, {1: actor, 2: TARGET_DAMAGE_FROM_PLAYER, 3: damage}),
                ],
            )

        high_request = integer(1, INDEX) + integer(2, high) + integer(3, 0)
        low_request = integer(1, INDEX) + integer(2, low) + integer(3, 0)
        with serve() as (web, game):
            high_chief = game.create_role("local", "PineKeeper", {2: 0, 3: 1}, ())["id"]
            low_chief = game.create_role("local", "LinenCompass", {2: 0, 3: 1}, ())["id"]
            member = self.seed_role(game, "second", "ReedMarker", contribution=15, silver=30)
            untrained = self.seed_role(game, "second", "SedgeMarker", contribution=15, silver=30)
            with closing(game.world.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                local_guild.create(database, high_chief, "Daystone Crew")
                local_guild.create(database, low_chief, "Wind Lanterns")
                self.assertEqual(local_guild.membership(database, high_chief)["id"], high)
                self.assertEqual(local_guild.membership(database, low_chief)["id"], low)
                local_guild.apply(database, high_chief, "local", {"action": "invite", "target": member})
                local_guild.accept(database, member, high)
                local_guild.apply(database, low_chief, "local", {"action": "invite", "target": untrained})
                local_guild.accept(database, untrained, low)

            chief_token, _ = self.ticket(web, game_tests.TEST_KEY)
            member_token, ticket = self.ticket(web, game_tests.OTHER_KEY)
            for token, role in ((chief_token, low_chief), (member_token, member)):
                self.assertEqual(
                    game_tests.request(
                        web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                    )[0],
                    200,
                )
            with self.connect(game, ticket) as client:
                self.assert_snapshot(self.enter(client, member), 0, guild=high, hall_level=2)
                attack(client, 54, 10)
                for rank, contribution, silver, hp in ((1, 12, 23, 42), (2, 3, 12, 28)):
                    client.send(12639, high_request)
                    self.assertEqual(self.take(client, 10152), {1: INDEX, 2: rank, 3: 0, 4: contribution, 5: silver})
                    now += 1_000_000_000
                    attack(client, hp, 10 + 2 * rank)
                    attack(client, None, None)

                self.assertEqual(
                    game_tests.request(web.server_port, "POST", "/world/guild", member_token, {"action": "leave"})[0],
                    200,
                )
                self.assertEqual(self.replies(client), [(11279, integer(1, 2**64 - 1))])
                self.assertEqual(
                    game_tests.request(
                        web.server_port, "POST", "/world/guild", chief_token, {"action": "invite", "target": member}
                    )[0],
                    200,
                )
                self.assertEqual(
                    game_tests.request(
                        web.server_port, "POST", "/world/guild", member_token, {"action": "accept", "guild_id": low}
                    )[0],
                    200,
                )
                self.assert_snapshot(self.replies(client), 2, guild=low, hall_level=1)
                for payload in (high_request, low_request):
                    client.send(12639, payload)
                    self.assertEqual(self.replies(client), [])
                now += 1_000_000_000
                attack(client, 14, 14, attack_skill=followup)

            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.assert_snapshot(self.enter(client, untrained), 0, guild=low, hall_level=1)
                attack(client, 54, 10)
                for rank, contribution, silver in ((1, 12, 23), (2, 3, 12)):
                    client.send(12639, low_request)
                    self.assertEqual(self.take(client, 10152), {1: INDEX, 2: rank, 3: 0, 4: contribution, 5: silver})
                client.send(12639, low_request)
                self.assertEqual(self.replies(client), [])

        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                messages = self.enter(client, member)
                self.assert_snapshot(messages, 2, guild=low, hall_level=1)
                self.assertIn(
                    {1: member, 10: 12, 32: 3},
                    [dict(scalar_fields(payload)) for msg, payload in messages if msg == 12432],
                )
                client.send(12639, low_request)
                self.assertEqual(self.replies(client), [])
                now += 1_000_000_000
                attack(client, 0, 14)

        legacy_factory = partial(GlobalGameServer, guild_training=profile)
        with serve(game_factory=legacy_factory) as (web, game):
            _, ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client:
                self.assert_snapshot(self.enter(client, member), 2, guild=low, hall_level=1)
                now += 1_000_000_000
                attack(client, 10, 10, actor=legacy_target)

    def test_basic_damage_per_rank_accepts_only_positive_damage_integers(self):
        """Accept explicit damage bonuses only within the authored damage range."""
        for value in (1, MAX_ITEM_INTEGER):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_training(PROFILE | {"basic_damage_per_rank": value}).basic_damage_per_rank, value
                )
        for value in (None, True, 0, -1, 1.5, "2", MAX_ITEM_INTEGER + 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_training(PROFILE | {"basic_damage_per_rank": value})

    def test_explicit_hall_levels_only_accept_configured_guilds_and_positive_levels(self):
        """Validate authored hall overrides independently from training costs and caps."""
        valid = {"1": MAX_ITEM_INTEGER}
        self.assertEqual(
            parse_training(PROFILE | {"guild_hall_levels": valid}).guild_hall_levels, {GUILD: MAX_ITEM_INTEGER}
        )
        for levels in (
            None,
            [],
            {"2": 1},
            {"01": 1},
            {GUILD: 1},
            {"1": True},
            {"1": 0},
            {"1": -1},
            {"1": "2"},
            {"1": MAX_ITEM_INTEGER + 1},
        ):
            with self.subTest(levels=levels), self.assertRaises(ValueError):
                parse_training(PROFILE | {"guild_hall_levels": levels})

    def test_chief_controls_guild_scoped_direction_and_closed_rank_refuses(self):
        """Keep the authored direction chief-controlled, guild-scoped and persistent."""
        profile = PROFILE | {"guild_limits": {"1": 2, "2": 2}}
        factory = partial(GlobalGameServer, guild_training=profile)
        serve = partial(self.serve, SCENE, bag=BAG, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        close_request = integer(1, GUILD)
        open_request = close_request + integer(2, INDEX)
        duplicate_request = open_request + integer(2, INDEX)
        rank_request = integer(1, INDEX) + integer(2, GUILD) + integer(3, 0)

        with serve() as (web, game):
            chief = game.create_role("local", "PineKeeper", {2: 0, 3: 1}, ())["id"]
            second_chief = game.create_role("local", "LinenCompass", {2: 0, 3: 1}, ())["id"]
            member = self.seed_role(game, "second", "ReedMarker", contribution=11, silver=30)
            with closing(game.world.connect()) as database, database:
                database.execute("BEGIN IMMEDIATE")
                local_guild.create(database, chief, "Daystone Crew")
                local_guild.create(database, second_chief, "Wind Lanterns")
                local_guild.apply(database, chief, "local", {"action": "invite", "target": member})
                local_guild.accept(database, member, GUILD)

            _, chief_ticket = self.ticket(web, game_tests.TEST_KEY)
            _, member_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, chief_ticket) as client:
                self.assert_snapshot(self.enter(client, chief), 0)
                client.send(11291, close_request)
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0, opened=0)

                client.send(11291, duplicate_request)
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0, opened=0)
                client.send(11291, integer(1, GUILD + 1) + integer(2, INDEX))
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0, opened=0)

            with self.connect(game, member_ticket) as client:
                self.assert_snapshot(self.enter(client, member), 0, opened=0)
                client.send(11291, open_request)
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0, opened=0)
                with closing(game.world.connect()) as database:
                    before = (
                        contribution_balance(database, member, 0),
                        wallet_balance(database, member, SILVER_COIN, 0),
                    )
                client.send(12639, rank_request)
                self.assertEqual(self.replies(client), [])
                with closing(game.world.connect()) as database:
                    self.assertEqual(
                        (contribution_balance(database, member, 0), wallet_balance(database, member, SILVER_COIN, 0)),
                        before,
                    )

            _, chief_ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, chief_ticket) as client:
                self.enter(client, chief)
                client.send(11291, open_request)
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0)

            _, member_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, member_ticket) as client:
                self.enter(client, member)
                client.send(12639, rank_request)
                self.assertEqual(self.take(client, 10152), {1: INDEX, 2: 1, 3: 0, 4: 8, 5: 23})

            _, chief_ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, chief_ticket) as client:
                self.enter(client, chief)
                client.send(11291, close_request)
                client.send(11369)
                self.assert_snapshot(self.replies(client), 0, opened=0)

        with serve() as (web, game):
            _, chief_ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, chief_ticket) as client:
                self.assert_snapshot(self.enter(client, chief), 0, opened=0)
                with closing(game.world.connect()) as database:
                    before = (
                        contribution_balance(database, member, 0),
                        wallet_balance(database, member, SILVER_COIN, 0),
                    )
            _, member_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, member_ticket) as client:
                self.assert_snapshot(self.enter(client, member), 1, opened=0)
                client.send(12639, rank_request)
                self.assertEqual(self.replies(client), [])
                with closing(game.world.connect()) as database:
                    self.assertEqual(
                        (contribution_balance(database, member, 0), wallet_balance(database, member, SILVER_COIN, 0)),
                        before,
                    )
            _, second_ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, second_ticket) as client:
                self.assert_snapshot(self.enter(client, second_chief), 0, guild=2)

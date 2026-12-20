"""Exercise Guild League readiness separately from the authored training match."""

import struct
import unittest
from contextlib import ExitStack, closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.examples import example_body
from protocol.fixture_fields import integer, scalar_fields

from pwm.game import global_battle_standings, local_auction_bid, local_guild, local_party
from pwm.game.global_game import GlobalGameServer, PracticeAdmission, Scene, SceneNpc
from pwm.game.global_inventory import MAX_BAG_GUID, load_bag
from pwm.game.global_shop import wallet_balance
from pwm.game.local_round import configure_seasons


class GuildSignupTest(unittest.TestCase):
    """Use real role connections, accepted memberships and the Patriot interaction."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_guild_rosters_preserve_sides_and_reject_ambiguous_assignments(self):
        battle = {
            "start_at": 1010,
            "score_target": 9761,
            "finish_on_target": True,
            "armies": [
                {"id": 9765, "name": "Cedar", "home": (0, 0, 0)},
                {"id": 9766, "name": "Birch", "home": (1, 0, 0)},
            ],
        }
        arena = Scene(147, (0, 0, 0), instance=46)
        first, second = list(range(1, 19)), list(range(19, 43))
        config = dict(scene_class=147, guild_ids=[1, 2], battle=battle, guild_rosters=[first, second])
        rule = {"item_id": 71001, "exclusive": False, "guild_duration": 300, "world_duration": 600}
        for change in ({"exclusive": 1}, {"item_id": 0}, {"guild_duration": 60}, {"world_duration": -1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                PracticeAdmission(**config, auction_reward=rule | change)
        with self.assertRaises(ValueError):
            PracticeAdmission(
                **(config | {"battle": battle | {"reward": {"item_id": 71001, "quantity": 1}}}), auction_reward=rule
            )
        match = PracticeAdmission(**config)
        self.assertFalse(match.second_side_first(18))
        self.assertTrue(match.second_side_first(19))
        self.assertTrue(match.second_side_first(42))
        self.assertTrue(match.accepts_army(1, reversed(first)))
        self.assertTrue(match.accepts_army(2, second))
        for guild, members in ((3, first), (1, second), (2, second[:-1]), (1, first + [19])):
            with self.subTest(guild=guild, members=members):
                self.assertFalse(match.accepts_army(guild, members))
        changed = PracticeAdmission(**(config | {"guild_rosters": [first + [19], second[1:]]}))
        self.assertNotEqual(match.battle_entry_key(arena), changed.battle_entry_key(arena))
        for change in (
            {"guild_rosters": [first, second + [43]]},
            {"guild_rosters": [first[1:], second]},
            {"guild_rosters": [first, [18] + second[1:]]},
            {"guild_rosters": [first, first]},
            {"guild_ids": None},
            {"scene_class": 3512},
            {"role_ids": [1, 19]},
            {"battle": battle | {"finish_on_target": False, "reward": {"item_id": 1, "quantity": 1}}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                PracticeAdmission(**(config | change))

    def test_two_confirmed_armies_route_only_their_assigned_leaders_to_the_arena(self):
        """Check a configured pair through live signup, lounge and arena entry."""
        self.check_league_route(full_rosters=False)

    def test_two_confirmed_rosters_enter_and_receive_all_member_rows(self):
        """Route both complete sides, award the event lot and settle it across logins."""
        self.check_league_route(full_rosters=True)

    def check_league_route(self, *, full_rosters):
        accounts = {f"player{i}": f"league-route-synthetic-test-player-key-{i}" for i in range(36)}
        city = Scene(6, fixture.SPAWN, npcs=(SceneNpc(99101, 3415, fixture.SPAWN, 1, 0),))
        arena = Scene(147, (0, 0, 0), instance=46, exit_to=517, npcs=(SceneNpc(9761, 9764, (1, 0, 0), 1, 2),))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 9762, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 147, "server_id": 9761, "hp": 1}],
        }
        rosters = [list(range(1, 19)), list(range(19, 37))]
        assignments = {"guild_rosters": rosters} if full_rosters else {"role_ids": [1, 19]}
        settings = {}
        bag = None
        if full_rosters:
            assignments["auction_reward"] = {
                "item_id": 71001,
                "exclusive": False,
                "guild_duration": 300,
                "world_duration": 600,
            }
            settings = {"test_guild_auction": True, "test_bid_credits": 100, "guild_storage_slots": 2}
            bag = {"slots": 2, "items": {"71001": {"max_stack": 10, "bound": False}}}
        lounge = Scene(
            517,
            fixture.SPAWN,
            instance=37,
            exit_to=6,
            practice_admission={
                "scene_class": 147,
                **assignments,
                "guild_ids": [1, 2],
                "battle": {
                    "start_at": 1010,
                    "spawn_at_home": True,
                    "score_target": 9761,
                    "home_safe_radius": 0.25,
                    "finish_on_target": True,
                    "armies": [
                        {"id": 9765, "name": "Cedar", "home": (0, 0, 0)},
                        {"id": 9766, "name": "Birch", "home": (1, 0, 0)},
                    ],
                },
            },
        )
        peers = {}
        serve = partial(
            self.serve,
            city,
            accounts=accounts,
            game_factory=partial(GlobalGameServer, scene_players=True, **settings),
            extra_scenes=(lounge, arena),
            combat=combat,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        )
        with serve() as (web, game), ExitStack() as stack:
            game.daemon_threads = False
            web.clock = lambda: 1000
            for index, key in enumerate(accounts.values()):
                token, ticket = self.ticket(web, key)
                client = stack.enter_context(self.connect(game, ticket))
                self.take(client, 10003)
                role = self.create(client, "Route" + chr(65 + index // 18) + chr(65 + index % 18))
                self.read_scene(client, role, class_id=6, config={587: 0, 484: 1} if full_rosters else None)
                client.send(10276, integer(1, 1))
                self.replies(client)
                peers[role] = client
                if full_rosters and role in (1, 19, 36):
                    status, state = fixture.request(
                        web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                    )
                    self.assertEqual(status, 200, state)
            for leader, name in ((1, "Cedar"), (19, "Birch")):
                members = range(leader, leader + 18)
                with closing(web.connect()) as db, db:
                    team = local_party.create(db, leader)
                    local_guild.create(db, leader, name)
                    founder = local_guild.membership(db, leader)
                    for role in members[1:]:
                        local_guild.invite(db, founder, f"player{leader - 1}", role)
                        local_guild.accept(db, role, founder["id"])
                        local_party.join(db, role, team)
                    db.execute("UPDATE parties SET is_group = 1 WHERE id = ?", (team,))
                    db.execute("UPDATE global_role_stats SET level = 55")
                peers[leader].send(11449, example_body(11449, "enter_battle"))
                self.assertNotIn(10954, dict(self.replies(peers[leader])))
                peers[leader].send(12674, example_body(12674, "league"))
                self.assertIn(12110, dict(self.replies(peers[leader])))
                for role in members[1:]:
                    peers[role].send(10422, example_body(10422, "confirm"))
                    frames = dict(self.replies(peers[role]))
                    if role != members[-1]:
                        self.assertNotIn(10954, frames)
                for role in members:
                    packets = frames if role == members[-1] else dict(self.replies(peers[role]))
                    self.assertIn(10954, packets, role)
                    entry = dict(scalar_fields(packets[10954]))
                    self.assertEqual((entry[1], entry[2], entry[5]), (517, 37, role))
                    peers[role].send(10276, integer(1, 1))
                    self.assertNotIn(11155, dict(self.replies(peers[role])))
                if full_rosters and leader == 1:
                    with closing(web.connect()) as db, db:
                        db.execute(
                            """INSERT INTO global_practice_match_entries
                                      (character_id, scene_class, match_key, lobby_class, is_observer)
                                      VALUES (36, 147, ?, 517, 1)""",
                            (lounge.practice_admission.battle_entry_key(arena),),
                        )
                    peers[leader].send(11449, example_body(11449, "enter_battle"))
                    self.assertNotIn(10954, dict(self.replies(peers[leader])))
                    with closing(web.connect()) as db, db:
                        db.execute("DELETE FROM global_practice_match_entries WHERE character_id=36")
            if full_rosters:
                for column, value, restored in (("scene_instance", 38, 37), ("scene_class", 6, 517)):
                    with closing(web.connect()) as db, db:
                        db.execute(f"UPDATE global_roles SET {column}=? WHERE character_id=36", (value,))
                    peers[1].send(11449, example_body(11449, "enter_battle"))
                    self.assertNotIn(10954, dict(self.replies(peers[1])))
                    with closing(web.connect()) as db, db:
                        db.execute(f"UPDATE global_roles SET {column}=? WHERE character_id=36", (restored,))
                with closing(web.connect()) as db, db:
                    db.execute("UPDATE local_guild_relationships SET accepted=0 WHERE character_id=36")
                peers[1].send(11449, example_body(11449, "enter_battle"))
                self.assertNotIn(10954, dict(self.replies(peers[1])))
                with closing(web.connect()) as db, db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM global_practice_match_entries").fetchone()[0], 0)
                    db.execute("UPDATE local_guild_relationships SET accepted=1 WHERE character_id=36")
            admitted = list(peers) if full_rosters else [1, 19]
            for role in set((2, 20)) - set(admitted):
                peers[role].send(11449, example_body(11449, "enter_battle"))
                self.assertNotIn(10954, dict(self.replies(peers[role])))
            for role in admitted:
                if full_rosters and role == 2:
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_roles SET scene_instance=38 WHERE character_id=2")
                    peers[role].send(11449, example_body(11449, "enter_battle"))
                    self.assertNotIn(10954, dict(self.replies(peers[role])))
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_roles SET scene_instance=37 WHERE character_id=2")
                peers[role].send(11449, example_body(11449, "enter_battle"))
                entry = dict(scalar_fields(dict(self.replies(peers[role]))[10954]))
                self.assertEqual((entry[1], entry[2], entry[5]), (147, 46, role))
                self.assertEqual(struct.unpack("<f", entry[6])[0], 0.0 if role in rosters[0] else 1.0)
                if full_rosters and role == 36:
                    web.clock = lambda: 1009
                peers[role].send(10276, integer(1, 1))
                packets = dict(self.replies(peers[role]))
                start = example_body(11155, "cedar" if role in rosters[0] else "birch")
                if full_rosters and role == 36:
                    expected = dict(scalar_fields(start)) | {4: 1009}
                    self.assertEqual(dict(scalar_fields(packets[11155])), expected)
                else:
                    self.assertEqual(packets[11155], start)
                side = "cedar_initial" if role in rosters[0] else "birch_initial"
                self.assertEqual(packets[13057], example_body(13057, side))
                scores = dict(scalar_fields(packets[13057]))
                self.assertEqual({scores[1], scores[3]}, {9765, 9766})
                self.assertEqual((scores[2], scores[4]), (0, 0))
            with closing(web.connect()) as db:
                rooms = db.execute("SELECT character_id, scene_class, scene_instance FROM global_roles").fetchall()
            self.assertEqual(
                {tuple(row) for row in rooms},
                {(role, 147, 46) if role in admitted else (role, 517, 37) for role in peers},
            )

            attack = integer(1, 9762) + integer(2, 9761)
            if full_rosters:
                peers[35].send(13032, fixture.position((0.5, 0, 0)))
                self.replies(peers[35])
                peers[35].send(12890, attack)
                for role in (35, 1, 36):
                    self.assertTrue({10672, 13057, 10943}.isdisjoint(dict(self.replies(peers[role]))))
                web.clock = lambda: 1010
                peers[36].send(12890, attack)
                self.assertNotIn(10943, dict(self.replies(peers[36])))
                peers[36].send(13032, fixture.position((0.5, 0, 0)))
                self.replies(peers[36])
                peers[36].send(12890, attack)
                for role in [36, *range(1, 36)]:
                    frames = self.replies(peers[role])
                    rows = [dict(scalar_fields(body)) for code, body in frames if code == 12487]
                    self.assertEqual(
                        [(row[1], row[8], row[4]) for row in rows],
                        [(member, 9765 if member <= 18 else 9766, int(member == 36)) for member in range(1, 37)],
                    )
                    self.assertEqual([body for code, body in frames if code == 10943], [integer(1, 9766)])
                    score = dict(scalar_fields(dict(frames)[13057]))
                    self.assertEqual((score[2], score[4]), (0, 1) if role <= 18 else (1, 0))
                with closing(web.connect()) as db:
                    seasons = configure_seasons([{"starts_at": 1000, "ends_at": 2000}])
                    board = global_battle_standings.season_guilds(db, seasons, 1100)["147"]
                    self.assertEqual([(r["guild_id"], r["wins"], r["losses"]) for r in board], [(2, 1, 0), (1, 0, 1)])
                    (lot,) = db.execute("SELECT lot_id, guild_id, guild_until FROM lab_auction_event_rewards")
                    self.assertEqual((lot["guild_id"], lot["guild_until"]), (2, 1310))
                    members = db.execute(
                        "SELECT role_id FROM lab_auction_event_shares WHERE lot_id = ? ORDER BY role_id",
                        (lot["lot_id"],),
                    )
                    self.assertEqual([row[0] for row in members], rosters[1])
                    self.assertFalse(db.execute("SELECT 1 FROM global_bag WHERE item_id = 71001").fetchone())
                lot_id = lot["lot_id"]
                settled = self.settle_league_reward(web, peers, lot_id)
            else:
                peers[1].send(13032, fixture.position((0.5, 0, 0)))
                self.replies(peers[1])
                peers[1].send(12890, attack)
                self.assertTrue({10672, 13057, 10943}.isdisjoint(dict(self.replies(peers[1]))))
                web.clock = lambda: 1010
                peers[19].send(12890, attack)
                self.assertTrue({10672, 13057, 10943}.isdisjoint(dict(self.replies(peers[19]))))
                peers[1].send(12890, attack)
                for role in (1, 19):
                    frames = self.replies(peers[role])
                    board = [(code, body) for code, body in frames if code in (12487, 10943)]
                    self.assertEqual(
                        board,
                        [
                            (12487, example_body(12487, "cedar")),
                            (12487, example_body(12487, "birch")),
                            (10943, example_body(10943, "cedar_wins")),
                        ],
                    )
                    score = dict(scalar_fields(dict(frames)[13057]))
                    self.assertEqual((score[2], score[4]), (1, 0) if role == 1 else (0, 1))
                for role in (2, 20):
                    self.assertTrue({11155, 13057, 12487, 10943}.isdisjoint(dict(self.replies(peers[role]))))
        if full_rosters:
            with serve() as (web, game), ExitStack() as stack:
                web.clock = lambda: 1311
                for role in (1, 20, 36):
                    token, ticket = self.ticket(web, accounts[f"player{role - 1}"])
                    client = stack.enter_context(self.connect(game, ticket))
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.take(client, 12035)
                    self.assertEqual(self.take(client, 10954)[5], role)
                    self.take(client, 12507)
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    status, state = fixture.request(
                        web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                    )
                    self.assertEqual(status, 200, state)
                    for action, expected in (
                        ("balance", {"available": settled[role][0]}),
                        ("history", {"sales": settled[role][1]}),
                    ):
                        self.assertEqual(
                            fixture.request(
                                web.server_port,
                                "POST",
                                f"/characters/{role}/auction/test-bids",
                                token,
                                {"action": action},
                            ),
                            (200, expected),
                        )
                    if role == 36:
                        client.send(11955, integer(1, 0) + integer(2, MAX_BAG_GUID + lot_id))
                        row = dict(scalar_fields(self.take(client, 10771)[2]))
                        self.assertEqual((row[1], row[2], row[5]), (MAX_BAG_GUID + lot_id, 2, 0))
                self.assertEqual(self.league_reward_state(web, lot_id), settled)

    def settle_league_reward(self, web, peers, lot_id):
        """Bid for the event reward and settle among its original winners.

        Args:
            web: Active loopback world server.
            peers: Connected match participants keyed by role ID.
            lot_id: Saved event reward's bid lot ID.

        Returns:
            Persisted balances and receipts after settlement.
        """
        guid = MAX_BAG_GUID + lot_id
        bidder = peers[36]
        bidder.send(11928, integer(1, 0))
        listing = self.take(bidder, 12862)
        row = dict(scalar_fields(listing[2]))
        self.assertEqual((row[1], row[2], row[5]), (guid, 1, 300))
        peers[1].send(11928, integer(1, 0))
        self.assertEqual(self.take(peers[1], 12862), {1: 0})

        bid = integer(1, 0) + integer(2, guid) + integer(3, 91) + integer(4, 0) + integer(5, 71001)
        web.clock = lambda: 1069
        initial = self.league_reward_state(web, lot_id, settled=False)
        bidder.send(12500, bid)
        self.assertNotIn(10771, dict(self.replies(bidder)))
        web.clock = lambda: 1070
        peers[1].send(12500, bid)
        self.assertNotIn(10771, dict(self.replies(peers[1])))
        self.assertEqual(self.league_reward_state(web, lot_id, settled=False), initial)
        bidder.send(12500, bid)
        row = dict(scalar_fields(self.take(bidder, 10771)[2]))
        self.assertEqual((row[1], row[9], row[11]), (guid, 91, 36))
        with closing(web.connect()) as database, database:
            self.assertEqual(wallet_balance(database, 36, local_auction_bid.BID_CREDIT_CURRENCY, 100), 9)
            local_guild.leave(database, local_guild.membership(database, 20), 20)

        web.clock = lambda: 1310
        refresh = integer(1, 0) + integer(2, guid)
        peers[19].send(11955, refresh)
        row = dict(scalar_fields(self.take(peers[19], 10771)[2]))
        self.assertEqual((row[1], row[2], row[5]), (guid, 2, 0))
        award = dict(scalar_fields(self.take(bidder, 10408)[3]))
        self.assertEqual((award[1], award[4]), (71001, 1))
        settled = self.league_reward_state(web, lot_id)
        peers[19].send(11955, refresh)
        self.assertEqual(dict(scalar_fields(self.take(peers[19], 10771)[2])), row)
        self.assertEqual(self.league_reward_state(web, lot_id), settled)
        return settled

    def league_reward_state(self, web, lot_id, *, settled=True):
        """Check persisted delivery, fee, roster and each participant's balance.

        Args:
            web: Loopback world server backed by the match database.
            lot_id: Saved league reward lot.
            settled: Whether the winning bid has already been paid out.

        Returns:
            Actual balances and histories keyed by role.
        """
        state = {}
        payouts = []
        with closing(web.connect()) as database:
            lot = local_auction_bid.read_bid_lot(database, lot_id)
            self.assertEqual(
                lot["delivery"],
                {
                    "item_id": 71001,
                    "recipient_id": 36 if settled else None,
                    "price": 91 if settled else None,
                },
            )
            self.assertEqual(lot["closed_at"], 1310 if settled else None)
            if not settled:
                self.assertIsNone(lot["bidder_id"])
            for role in range(1, 37):
                balance = wallet_balance(database, role, local_auction_bid.BID_CREDIT_CURRENCY, 100)
                history = local_auction_bid.sale_history(database, role)
                items = [(item.item_id, item.quantity) for item in load_bag(database, role).values()]
                self.assertEqual(items, [(71001, 1)] if settled and role == 36 else [])
                if settled and role >= 19:
                    (receipt,) = history
                    payout = receipt["payout"]
                    self.assertIn(payout, (4, 5))
                    self.assertEqual(
                        receipt,
                        {
                            "lot_id": lot_id,
                            "item_id": 71001,
                            "guild_id": 2,
                            "price": 91,
                            "closed_at": 1310,
                            "side": "buyer" if role == 36 else "participant",
                            "payout": payout,
                            "fee": 9,
                            "currency": local_auction_bid.BID_CREDIT_CURRENCY,
                        },
                    )
                    self.assertEqual(balance, 100 + payout - (91 if role == 36 else 0))
                    payouts.append(payout)
                else:
                    self.assertEqual((balance, history), (100, []))
                state[role] = balance, history
        if settled:
            self.assertEqual(sum(payouts), 82)
        return state

    def test_league_checks_every_member_and_collects_only_live_replies(self):
        """Check size, eligibility, refusal, expiry and unanimous response over TCP."""
        accounts = {f"player{i}": f"guild-league-signup-test-account-{i}" for i in range(25)}
        factory = partial(GlobalGameServer, scene_players=True)
        city = Scene(6, fixture.SPAWN, npcs=(SceneNpc(99101, 3415, fixture.SPAWN, 1, 0),))
        clients = []

        assignments = {}

        def states(peer):
            """Read all signup updates already sent to a participant."""
            packets = self.replies(peer)
            for message, body in packets:
                if message == 10954:
                    fields = dict(scalar_fields(body))
                    self.assertNotIn(peer, assignments)
                    assignments[peer] = fields[1], fields[2], fields[5]
            return [list(scalar_fields(body)) for message, body in packets if message == 12110]

        def send(role, message=12674, payload=example_body(12674, "league")):
            """Resolve a command before inspecting other participants."""
            peer = clients[role - 1]
            peer.send(message, payload)
            return states(peer)

        def expected(values, *, new=False):
            """List the actual role identifiers before their corresponding readiness states."""
            return [(1, i) for i in range(1, len(values) + 1)] + [(2, value) for value in values] + [(3, int(new))]

        lounge = Scene(517, fixture.SPAWN, instance=37, exit_to=6)
        with (
            self.serve(
                city,
                accounts=accounts,
                game_factory=factory,
                extra_scenes=(lounge,),
                starting_stats=fixture.LAB_STARTING_STATS,
            ) as (web, game),
            ExitStack() as stack,
        ):
            now = 1000
            web.clock = lambda: now
            for index, key in enumerate(accounts.values()):
                _, ticket = self.ticket(web, key)
                peer = stack.enter_context(self.connect(game, ticket))
                clients.append(peer)
                self.take(peer, 10003)
                role = self.create(peer, "League" + chr(65 + index))
                self.read_scene(peer, role, class_id=6)
                peer.send(10276, integer(1, 1))
                self.assertEqual(states(peer), [])
            with closing(web.connect()) as db, db:
                team = local_party.create(db, 1)
                local_guild.create(db, 1, "Cedar")
                founder = local_guild.membership(db, 1)
                for role in range(2, 26):
                    local_guild.invite(db, founder, "player0", role)
                    if role != 18:
                        local_guild.accept(db, role, founder["id"])
                    if role <= 17:
                        local_party.join(db, role, team)
                db.execute("UPDATE parties SET is_group = 1 WHERE id = ?", (team,))
                db.execute("UPDATE global_role_stats SET level = 55")
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                local_party.join(db, 18, team)
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                local_guild.accept(db, 18, founder["id"])
                db.execute("UPDATE global_role_stats SET level = 54 WHERE character_id = 18")
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 55 WHERE character_id = 18")
            self.assertEqual(send(2), [])
            self.assertEqual(send(1, 12674, example_body(12674, "other_mode")), [])
            initial = expected([1] + [0] * 17, new=True)
            self.assertEqual(initial, list(scalar_fields(example_body(12110, "initial_army"))))
            declined = list(scalar_fields(example_body(12110, "second_declines")))
            self.assertEqual(declined, expected([1, 2] + [0] * 16))
            self.assertEqual(send(1), [initial])
            for peer in clients[1:18]:
                self.assertEqual(states(peer), [initial])
            self.assertEqual(send(1), [])
            self.assertEqual(send(19, 10422, b""), [])
            self.assertEqual(send(2, 10422, integer(1, 1)), [])
            now += 19
            self.assertEqual(send(2, 11646, example_body(11646, "decline")), [declined])
            self.assertEqual(states(clients[0]), [declined])
            self.assertEqual(send(2, 10422, b""), [])
            self.assertEqual(send(1), [initial])
            now += 20
            self.assertEqual(send(2, 10422, b""), [initial])
            self.assertEqual(send(1), [initial])
            with closing(web.connect()) as db, db:
                local_guild.leave(db, local_guild.membership(db, 18), 18)
                local_guild.invite(db, founder, "player0", 18)
                local_guild.accept(db, 18, founder["id"])
            self.assertEqual(send(2, 10422, b""), [initial])
            with closing(web.connect()) as db, db:
                db.execute("""
                    CREATE TRIGGER reject_last BEFORE UPDATE OF scene_class ON global_roles
                    WHEN NEW.character_id = 18 AND NEW.scene_class = 517
                    BEGIN SELECT RAISE(ABORT, 'last slot unavailable'); END
                """)
            self.assertEqual(send(1), [initial])
            for role in range(2, 19):
                self.assertEqual(
                    send(role, 10422, example_body(10422, "confirm"))[-1], expected([1] * role + [0] * (18 - role))
                )
            self.assertFalse(assignments)
            with closing(web.connect()) as db, db:
                count = db.execute("SELECT COUNT(*) FROM global_roles WHERE scene_class = 6").fetchone()[0]
                self.assertEqual(count, 25)
                db.execute("DROP TRIGGER reject_last")
                for role in range(19, 26):
                    local_party.join(db, role, team)
            for peer in clients[:18]:
                states(peer)
            self.assertFalse(assignments)
            self.assertEqual(send(1), [])
            with closing(web.connect()) as db, db:
                db.execute("DELETE FROM party_members WHERE character_id = 25")
            self.assertEqual(send(1), [expected([1] + [0] * 23, new=True)])
            for peer in clients[1:24]:
                states(peer)
            for role in range(2, 25):
                self.assertEqual(
                    send(role, 10422, example_body(10422, "confirm"))[-1], expected([1] * role + [0] * (24 - role))
                )
            self.assertEqual(states(clients[0])[-1], expected([1] * 24))
            self.assertEqual(states(clients[24]), [])
            self.assertEqual(send(24, 10422, b""), [])
            for peer in clients[1:23]:
                states(peer)
            self.assertEqual(assignments, {peer: (517, 37, i) for i, peer in enumerate(clients[:24], 1)})
            with closing(web.connect()) as db, db:
                rooms = db.execute("SELECT character_id, scene_class, scene_instance FROM global_roles").fetchall()
            self.assertEqual({tuple(row) for row in rooms}, {(i, 517, 37) for i in range(1, 25)} | {(25, 6, None)})
            _, ticket = self.ticket(web, accounts["player0"])
            with self.connect(game, ticket) as returning:
                self.take(returning, 10003)
                returning.send(11271, integer(1, 1))
                states(returning)
                self.assertEqual(assignments.pop(returning), (517, 37, 1))
                returning.send(10276, integer(1, 1))
                returning.send(13059, integer(1, 1))
                self.assertEqual(states(returning), [])
                self.assertNotIn(returning, assignments)
                returning.send(13059, example_body(13059, "leave_lounge"))
                states(returning)
                self.assertEqual(assignments.pop(returning), (6, 1, 1))
                returning.send(10276, integer(1, 1))
                returning.send(13059, example_body(13059, "leave_lounge"))
                states(returning)
                self.assertNotIn(returning, assignments)
            with closing(web.connect()) as db:
                count = db.execute("SELECT COUNT(*) FROM global_roles WHERE scene_class = 517").fetchone()[0]
                self.assertEqual(count, 23)
            second = clients[1]
            assignments.pop(second)
            second.send(10276, integer(1, 1))
            second.send(10449, b"")
            states(second)
            self.assertEqual(assignments[second], (6, 1, 2))

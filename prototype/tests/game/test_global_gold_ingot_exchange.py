"""Verify the explicitly configured Gold Ingot to Silver Coin exchange."""

from contextlib import closing, contextmanager
from functools import partial
import unittest

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_shop import MAX_BALANCE
from pwm.protocol.global_wire import integer
import test_global_game as fixture
from test_local_world import request


class GoldIngotExchangeTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    @contextmanager
    def enter(self, web, game, role):
        _, ticket = self.ticket(web, fixture.TEST_KEY)
        with self.connect(game, ticket) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, config={228: 1, 229: 1, 587: 0})
            client.send(10276, integer(1, 1))
            yield client

    def test_coin_exchange_matches_two_observed_quotes_after_restart(self):
        """Check each observed settlement independently of intervening balance changes."""
        factory = partial(GlobalGameServer, currency_exchange={"rate": 10, "fee": 0})
        cases = ((1, 282724, 24, 282734, 23), (3, 283262, 23, 283292, 20))
        with self.serve(game_factory=factory) as (web, game):
            saved = {}
            for amount, silver, gold, final_silver, final_gold in cases:
                role = game.create_role("local", f"Coins{amount}", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31},
                                        (42, 131))["id"]
                with closing(web.connect()) as database, database:
                    database.executemany("INSERT INTO global_wallet VALUES (?, ?, ?)",
                                         ((role, 0, silver), (role, 1, gold)))
                with self.enter(web, game, role) as client:
                    self.assertEqual(self.take(client, 12432), {1: role, 10: silver, 11: gold})
                    client.send(12878, integer(1, 1) + integer(2, 0) + integer(3, amount) + integer(4, 1))
                    saved[role] = {1: role, 10: final_silver, 11: final_gold}
                    self.assertEqual(self.take(client, 12432), saved[role])
                    self.assertEqual(self.take(client, 11952), {1: 1, 2: 1})

        with self.serve(game_factory=factory) as (web, game):
            for role, expected in saved.items():
                with self.enter(web, game, role) as client:
                    self.assertEqual(self.take(client, 12432), expected)

    def test_three_sources_share_the_silver_limit_without_spending_bound_ingots(self):
        """Keep the synthetic refund separate from three exchanges sharing the silver limit."""
        profile = {"rate": 7, "fee": 2, "allow_silver_ingots": True, "allow_gold_ingots": True}
        factory = partial(GlobalGameServer, currency_exchange=profile, test_recharges={"trial": 17})
        limit = MAX_BALANCE
        initial = {0: limit - 6619, 1: 5, 2: 2, 3: 4}
        with self.serve(game_factory=factory) as (web, game):
            role = game.create_role("local", "MixedExchange", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31},
                                    (42, 131))["id"]
            with closing(web.connect()) as database, database:
                database.executemany("INSERT INTO global_wallet VALUES (?, ?, ?)",
                                     ((role, currency, amount) for currency, amount in initial.items()))
            path = f"/characters/{role}/wallet/test-recharges"
            order = {"order_id": "mixed"}
            token, _ = self.ticket(web, fixture.TEST_KEY)
            for action in ({"action": "start", "product": "trial"}, {"action": "confirm"}):
                status, receipt = request(web.server_port, "POST", path, token, order | action)
                self.assertEqual(status, 200)
            self.assertEqual(receipt["balance_after"], 17)
            with self.enter(web, game, role) as client:
                self.assertEqual(self.take(client, 12432),
                                 {1: role, 10: limit - 6619, 11: 5, 12: 2, 13: 4, 51: 17})
                steps = (
                    (1, 3, {10: limit - 6600, 11: 2}),
                    (3, 1, {10: limit - 6000, 13: 3}),
                    (2, 2, None),
                    (2, 1, {10: limit, 12: 1}),
                    (3, 1, None),
                    (1, 1, None),
                )
                for index, (source, amount, changes) in enumerate(steps, 1):
                    with self.subTest(source=source, amount=amount, index=index):
                        client.send(12878, integer(1, source) + integer(2, 0) + integer(3, amount) + integer(4, index))
                        if changes:
                            self.assertEqual(self.take(client, 12432), {1: role} | changes)
                        self.assertEqual(self.take(client, 11952), {1: int(changes is not None), 2: index})
                self.flush_commands(client)

        with self.serve(game_factory=factory) as (web, game):
            token, _ = self.ticket(web, fixture.TEST_KEY)
            refund = order | {"action": "refund"}
            result = request(web.server_port, "POST", path, token, refund)
            self.assertEqual(result, (200, receipt | {"state": "refunded", "balance_after_refund": 0}))
            self.assertEqual(request(web.server_port, "POST", path, token, refund), result)

        with self.serve(game_factory=factory) as (web, game), self.enter(web, game, role) as client:
            self.assertEqual(self.take(client, 12432), {1: role, 10: limit, 11: 2, 12: 1, 13: 3, 51: 0})
            self.flush_commands(client)

    def test_gold_ingot_opt_in_preserves_both_balances_and_the_other_wallet(self):
        config = {"rate": 7, "fee": 2}
        convert = bytes.fromhex("08 02 10 00 18 01 20 09")
        base = {10: 700, 11: 5, 12: 2, 51: 17}
        test_server = partial(GlobalGameServer, test_recharges={})
        with self.serve(game_factory=partial(test_server, currency_exchange=config)) as (web, game):
            role = game.create_role("local", "GoldIngotExchange", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31},
                                    (42, 131))["id"]
            with closing(web.connect()) as database, database:
                database.executemany("INSERT INTO global_wallet VALUES (?, ?, ?)",
                                     ((role, 0, 700), (role, 1, 5), (role, 2, 2), (role, 4, 17)))
            with self.enter(web, game, role) as client:
                self.assertEqual(self.take(client, 12432), {1: role, 10: 700, 11: 5, 51: 17})
                client.send(12878, convert)
                self.assertEqual(self.take(client, 11952), {1: 0, 2: 9})
                self.flush_commands(client)

        factory = partial(test_server, currency_exchange=config | {"allow_gold_ingots": True})
        with self.serve(game_factory=factory) as (web, game), self.enter(web, game, role) as client:
            self.assertEqual(self.take(client, 12432), {1: role} | base)
            client.send(12878, bytes.fromhex("08 02 10 00 18 03 20 08"))
            self.assertEqual(self.take(client, 11952), {1: 0, 2: 8})
            client.send(12878, bytes.fromhex("08 04 10 00 18 01 20 08"))
            self.assertEqual(self.take(client, 11952), {1: 0, 2: 8})
            client.send(12878, convert)
            self.assertEqual(self.take(client, 12432), {1: role, 10: 6700, 12: 1})
            self.assertEqual(self.take(client, 11952), {1: 1, 2: 9})
            client.sequence -= 1
            client.send(12878, convert)
            self.flush_commands(client)
        with self.serve(game_factory=factory) as (web, game), self.enter(web, game, role) as client:
            self.assertEqual(self.take(client, 12432), {1: role} | base | {10: 6700, 12: 1})
            self.flush_commands(client)


if __name__ == "__main__":
    unittest.main()

"""Verify the explicitly configured Gold Ingot to Silver Coin exchange."""

from contextlib import closing, contextmanager
from functools import partial
import unittest

from global_game import GlobalGameServer
from global_wire import integer
import test_global_game as fixture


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

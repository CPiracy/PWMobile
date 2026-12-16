import sqlite3
import unittest
from contextlib import closing

from pwm.game.global_auction import BUYOUT_SCHEMA, LOT_GUID_BASE, SCHEMA, buy_out, sale_history
from pwm.game.global_mail import inbox, initialize_mail
from pwm.game.global_shop import WALLET_SCHEMA, YUANBAO, save_wallet_balance, wallet_balance
from pwm.game.local_rules import RuleError


class GlobalAuctionTest(unittest.TestCase):
    def test_fixed_price_rejects_other_amounts_without_changing_lot_or_balances(self):
        """Keep the lot, wallets, history, and mail intact until exact-price settlement."""
        with closing(sqlite3.connect(":memory:")) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys = ON")
            database.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY, account_id TEXT, name TEXT)")
            database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY REFERENCES characters (id))")
            for schema in (SCHEMA, BUYOUT_SCHEMA, WALLET_SCHEMA):
                database.execute(schema)
            initialize_mail(database)
            with database:
                database.executemany(
                    "INSERT INTO characters VALUES (?, ?, ?)", ((1, "seller", "Seller"), (2, "buyer", "Buyer"))
                )
                database.executemany("INSERT INTO global_roles VALUES (?)", ((1,), (2,)))
                save_wallet_balance(database, 1, YUANBAO, 20)
                save_wallet_balance(database, 2, YUANBAO, 75)
                lot = database.execute("""
                    INSERT INTO global_auction_lots (owner_id, source_guid, item_id, quantity, base_price,
                        buyout_price, listed_at, presented_until) VALUES (1, 200, 300, 2, 10, 30, 100, 160)
                """)
            guid = LOT_GUID_BASE + lot.lastrowid
            expected_state = tuple(database.iterdump())
            for amount in (10, 29, 31):
                with self.subTest(amount=amount):
                    with self.assertRaisesRegex(RuleError, "^auction_price_changed$"), database:
                        database.execute("BEGIN IMMEDIATE")
                        buy_out(database, "buyer", 2, guid, amount, 120, 0)
                    self.assertEqual(tuple(database.iterdump()), expected_state)

            with database:
                database.execute("BEGIN IMMEDIATE")
                receipt, mail, payout = buy_out(database, "buyer", 2, guid, 30, 120, 0)
            self.assertEqual((receipt["price"], receipt["balance_after"], payout), (30, 45, ("seller", 1, 50)))
            self.assertEqual(wallet_balance(database, 1, YUANBAO, 0), 50)
            self.assertEqual(wallet_balance(database, 2, YUANBAO, 0), 45)
            self.assertEqual(inbox(database, 2, 120), [mail])
            self.assertEqual([(entry["price"], entry["side"]) for entry in sale_history(database, 2)], [(30, "buyer")])

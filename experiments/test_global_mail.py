import sqlite3
import unittest

import global_mail
from global_inventory import BAG_SCHEMA, load_bag, parse_bag
from global_shop import WALLET_SCHEMA, wallet_balance


class MailStateTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.executemany("INSERT INTO global_roles VALUES (?)", [(7,), (8,)])
        for table in (BAG_SCHEMA, WALLET_SCHEMA, global_mail.MAIL_SCHEMA):
            self.database.execute(table)
        self.bag = parse_bag({"slots": 1, "items": {"6000": {"max_stack": 10, "bound": True},
                                                   "6100": {"max_stack": 10, "bound": False}}})

    def test_attachment_ownership_capacity_and_retry(self):
        m, db = global_mail, self.database
        mail = m.Mail(100, 7, "Lab", "Test attachment", 100, 6000, 3, 5)
        self.assertTrue(m.deliver(db, mail))
        self.assertEqual(m.inbox(db, 8, 110), [])
        self.assertIsNone(m.claim(db, 8, 100, 110, self.bag, 0))

        db.execute("INSERT INTO global_bag (character_id,slot,item_id,bound,quantity) VALUES (7,0,6100,0,1)")
        self.assertIsNone(m.claim(db, 7, 100, 110, self.bag, 0))
        self.assertEqual(wallet_balance(db, 7, 0, 0), 0)
        self.assertFalse(m.inbox(db, 7, 110)[0].claimed)

        db.execute("DELETE FROM global_bag WHERE character_id=7")
        result = m.claim(db, 7, 100, 111, self.bag, 0)
        self.assertTrue(result.mail.claimed)
        self.assertEqual(m.claim(db, 7, 100, 112, self.bag, 0), None)
        self.assertEqual(load_bag(db, 7)[0].quantity, 3)
        self.assertEqual(wallet_balance(db, 7, 0, 0), 5)

    def test_read_and_delete_are_replayed_without_resurrecting_delivery(self):
        m, db = global_mail, self.database
        mail = m.Mail(101, 7, "Lab", "Read then delete", 100)
        self.assertTrue(m.deliver(db, mail))
        self.assertEqual(m.read(db, 7, 101, 111).read_at, 111)
        self.assertEqual(m.read(db, 7, 101, 120).read_at, 111)
        self.assertTrue(m.delete(db, 7, 101, 120))
        self.assertFalse(m.deliver(db, mail))
        self.assertEqual(m.inbox(db, 7, 121), [])

    def test_conflicting_import_preserves_original_recipient(self):
        m, db = global_mail, self.database
        self.assertTrue(m.deliver(db, m.Mail(101, 7, "Lab", "Original", 100)))
        with self.assertRaisesRegex(ValueError, "different delivery"):
            m.deliver(db, m.Mail(101, 8, "Lab", "Another delivery", 100))
        self.assertEqual(m.inbox(db, 8, 110), [])
        self.assertEqual(m.inbox(db, 7, 110)[0].content, "Original")

    def test_claim_rolls_back_inventory_and_balance_after_a_write_failure(self):
        m, db = global_mail, self.database
        with db:
            m.deliver(db, m.Mail(101, 7, "Lab", "Package", 100, 6000, 3, 5))
            db.execute("""
                CREATE TRIGGER fail_claim BEFORE UPDATE OF claimed ON global_mail
                BEGIN SELECT RAISE(ABORT, 'claim failed'); END
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "claim failed"), db:
            m.claim(db, 7, 101, 110, self.bag, 0)
        self.assertEqual(load_bag(db, 7), {})
        self.assertEqual(wallet_balance(db, 7, 0, 0), 0)
        self.assertFalse(m.inbox(db, 7, 110)[0].claimed)

    def test_expiry_applies_to_new_mail_at_the_client_threshold(self):
        m, db = global_mail, self.database
        for guid in range(1, 51):
            self.assertTrue(m.deliver(db, m.Mail(guid, 7, "Lab", "Initial", 100)))
        self.assertTrue(m.deliver(db, m.Mail(51, 7, "Lab", "New plain mail", 101)))
        self.assertTrue(m.deliver(db, m.Mail(52, 7, "Lab", "New attachment", 101, 6000, 1)))
        after_plain_expiry = m.inbox(db, 7, 101 + 4 * 86400)
        self.assertEqual([item.guid for item in after_plain_expiry], [52, *range(50, 0, -1)])
        self.assertIsNone(m.read(db, 7, 51, 101 + 4 * 86400))
        self.assertIsNone(m.claim(db, 7, 52, 101 + 10 * 86400, self.bag, 0))

    def test_wire_requires_the_native_unpacked_guid_list(self):
        parse = global_mail.mail_arguments
        self.assertEqual(parse(b"\x08\x01\x10\xac\x02\x10\x02"), (global_mail.CLAIM, (300, 2)))
        self.assertEqual(parse(b"\x08\x02\x10\x03\x10\x03"), (global_mail.READ, (3,)))
        for malformed in (b"\x10\x01", b"\x08\x01\x12\x01\x01",
                          b"\x08\x02\x08\x01\x10\x03", b"\x08\x01\x10\x00"):
            with self.subTest(payload=malformed):
                self.assertIsNone(parse(malformed))

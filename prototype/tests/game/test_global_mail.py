import sqlite3
import unittest

from protocol.fixture_fields import scalar_fields

from pwm.game import global_mail
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, EquippedContainer, load_bag, parse_bag
from pwm.game.global_shop import BOUND_INGOTS, MAX_BALANCE, WALLET_SCHEMA, YUANBAO, save_wallet_balance, wallet_balance


def test_attachment_capacity_checks_the_empty_bag_and_native_sack_transfer():
    """Reject impossible transfers while allowing grants split across available stacks."""
    bag = BagProfile(
        2, {8: BagItem(1, False), 9: BagItem(5, False)}, container=EquippedContainer(8, 2, native_sack_slot=True)
    )
    assert not global_mail.accepts_attachment(None, 9, 1)
    assert not global_mail.accepts_attachment(bag, 10, 1)
    assert not global_mail.accepts_attachment(bag, 9, 0)
    assert not global_mail.accepts_attachment(bag, 9, True)
    assert not global_mail.accepts_attachment(bag, 9, 11)
    assert global_mail.accepts_attachment(bag, 9, 10, has_source=True)
    assert global_mail.accepts_attachment(bag, 8, 2)
    assert global_mail.accepts_attachment(bag, 8, 1, has_source=True)
    assert not global_mail.accepts_attachment(bag, 8, 2, has_source=True)


class MailStateTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        self.addCleanup(self.database.close)
        self.database.execute("PRAGMA foreign_keys = ON")
        self.database.execute("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        self.database.executemany("INSERT INTO global_roles VALUES (?)", [(7,), (8,)])
        for table in (BAG_SCHEMA, WALLET_SCHEMA, global_mail.MAIL_SCHEMA):
            self.database.execute(table)
        self.bag = parse_bag(
            {"slots": 1, "items": {"6000": {"max_stack": 10, "bound": True}, "6100": {"max_stack": 10, "bound": False}}}
        )

    def test_attachment_ownership_capacity_and_retry(self):
        m, db = global_mail, self.database
        mail = m.Mail(100, 7, "Lab", "Test attachment", 100, 6000, 3, 5)
        self.assertTrue(m.deliver(db, mail))
        self.assertEqual(m.inbox(db, 8, 110), [])
        self.assertIsNone(m.claim(db, 8, 100, 110, self.bag, {}))

        db.execute("INSERT INTO global_bag (character_id,slot,item_id,bound,quantity) VALUES (7,0,6100,0,1)")
        self.assertIsNone(m.claim(db, 7, 100, 110, self.bag, {}))
        self.assertEqual(wallet_balance(db, 7, 0, 0), 0)
        self.assertFalse(m.inbox(db, 7, 110)[0].claimed)

        db.execute("DELETE FROM global_bag WHERE character_id=7")
        result = m.claim(db, 7, 100, 111, self.bag, {})
        self.assertTrue(result.mail.claimed)
        self.assertEqual(m.claim(db, 7, 100, 112, self.bag, {}), None)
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
            m.claim(db, 7, 101, 110, self.bag, {})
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
        self.assertIsNone(m.claim(db, 7, 52, 101 + 10 * 86400, self.bag, {}))

    def test_each_ingot_uses_its_own_wallet_field_and_long_retention(self):
        """Keep both kinds of ingot letters for the same extended period."""
        m, db = global_mail, self.database
        for role, currency, attachment, tag in (
            (7, BOUND_INGOTS, "bound_ingots", 12),
            (8, YUANBAO, "unbound_ingots", 11),
        ):
            with self.subTest(attachment=attachment):
                first_guid = 100 * role
                for guid in range(first_guid, first_guid + 50):
                    m.deliver(db, m.Mail(guid, role, "Market", "Earlier notice", 100))
                guid = first_guid + 50
                self.assertTrue(m.deliver(db, m.Mail(guid, role, "Market", "Sale proceeds", 101, **{attachment: 17})))
                stored = m.inbox(db, role, 101 + 10 * m.DAY)[0]
                self.assertEqual(stored.expires_at, 101 + 21 * m.DAY)
                fields = dict(scalar_fields(stored.packet()))
                self.assertEqual({key: fields[key] for key in fields.keys() & {9, 11, 12}}, {tag: 17})

                result = m.claim(db, role, guid, 102, self.bag, {currency: 5})
                self.assertEqual(result.balances, {currency: 22})
                self.assertEqual(wallet_balance(db, role, currency, 0), 22)
                self.assertEqual(wallet_balance(db, role, 0, 0), 0)
                self.assertIsNone(m.claim(db, role, guid, 103, self.bag, {currency: 5}))
                self.assertIsNone(m.find_mail(db, role, guid, 101 + 21 * m.DAY))

    def test_currency_overflow_rejects_the_entire_attachment(self):
        m, db = global_mail, self.database
        mail = m.Mail(100, 7, "Market", "Mixed contents", 100, item_id=6000, quantity=1, silver=5, bound_ingots=1)
        m.deliver(db, mail)
        save_wallet_balance(db, 7, 4, MAX_BALANCE)
        self.assertIsNone(m.claim(db, 7, 100, 101, self.bag, {0: 0, 4: 0}))
        self.assertEqual(load_bag(db, 7), {})
        self.assertEqual(wallet_balance(db, 7, 0, 0), 0)
        self.assertEqual(wallet_balance(db, 7, 4, 0), MAX_BALANCE)
        self.assertFalse(m.inbox(db, 7, 101)[0].claimed)

    def test_existing_mailbox_keeps_previous_delivery_when_schema_is_upgraded(self):
        """Keep a claimed legacy letter when adding the ingot and favorite columns."""
        m, db = global_mail, self.database
        db.execute("DROP TABLE global_mail")
        db.execute("""
            CREATE TABLE IF NOT EXISTS global_mail (
                guid INTEGER PRIMARY KEY,
                role_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
                writer TEXT NOT NULL,
                content TEXT NOT NULL,
                sent_at INTEGER NOT NULL,
                item_id INTEGER,
                quantity INTEGER NOT NULL DEFAULT 0,
                silver INTEGER NOT NULL DEFAULT 0,
                read_at INTEGER NOT NULL DEFAULT 0,
                claimed INTEGER NOT NULL DEFAULT 0,
                expires_at INTEGER,
                bound INTEGER NOT NULL DEFAULT 0,
                deleted INTEGER NOT NULL DEFAULT 0,
                source_guid INTEGER
            )
        """)
        db.execute("""
            INSERT INTO global_mail (guid, role_id, writer, content, sent_at, silver, read_at, claimed)
            VALUES (100, 7, 'Lab', 'Original delivery', 100, 5, 110, 1)
        """)
        m.initialize_mail(db)
        m.initialize_mail(db)
        previous = m.inbox(db, 7, 120)[0]
        self.assertEqual(
            (
                previous.guid,
                previous.read_at,
                previous.claimed,
                previous.silver,
                previous.bound_ingots,
                previous.favorite,
                previous.unbound_ingots,
            ),
            (100, 110, True, 5, 0, False, 0),
        )
        self.assertTrue(m.toggle_favorite(db, 7, 100, 121).favorite)
        m.initialize_mail(db)
        self.assertTrue(m.inbox(db, 7, 122)[0].favorite)

    def test_wire_requires_the_native_unpacked_guid_list(self):
        parse = global_mail.mail_arguments
        self.assertEqual(parse(b"\x08\x01\x10\xac\x02\x10\x02"), (global_mail.CLAIM, (300, 2)))
        self.assertEqual(parse(b"\x08\x02\x10\x03\x10\x03"), (global_mail.READ, (3,)))
        for malformed in (b"\x10\x01", b"\x08\x01\x12\x01\x01", b"\x08\x02\x08\x01\x10\x03", b"\x08\x01\x10\x00"):
            with self.subTest(payload=malformed):
                self.assertIsNone(parse(malformed))

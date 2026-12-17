"""Match old unclaimed attachments to the original market, auction and player stacks."""

from sqlalchemy.orm import Session

from pwm.db import mail
from pwm.db.accounts import Accounts


def test_recover_unclaimed_sources_only_for_the_recorded_recipient_and_quantity(tmp_path):
    """Check all receipt kinds and avoid attributing unrelated or settled stacks."""
    engine = Accounts(tmp_path / "post.db").engine
    market = mail.MARKET_MAIL_BASE
    auction = mail.AUCTION_MAIL_BASE
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(4), (5)")
        connection.exec_driver_sql(mail.MAIL_SCHEMA)
        connection.exec_driver_sql("ALTER TABLE global_mail DROP COLUMN source_guid")
        connection.exec_driver_sql(mail.PLAYER_SEND_SCHEMA)
        connection.exec_driver_sql(
            "INSERT INTO global_mail(guid, role_id, writer, content, sent_at, item_id, quantity, claimed, deleted) "
            "VALUES (?, ?, ?, 'parcel', 500, 101, ?, ?, ?)",
            [
                (12, 4, "Finch", 1, 0, 0),
                (13, 4, "Finch", 1, 1, 0),
                (14, 4, "Finch", 1, 0, 1),
                (15, 5, "Finch", 1, 0, 0),
                (auction + 1, 5, "World Auction", 2, 0, 0),
                (auction + 2, 4, "Local auction", 2, 0, 0),
                (auction + 3, 5, "World Auction", 3, 0, 0),
                (market + 3, 4, "Riverside Market", 2, 0, 0),
                (market + 8, 5, "Riverside Market", 2, 0, 0),
                (market + 11, 5, "Riverside Market", 2, 0, 0),
            ],
        )
        connection.exec_driver_sql(
            "INSERT INTO lab_player_mail VALUES(5, ?, 4, ?, 'parcel', ?, 1)",
            [(str(guid), guid + 100, guid) for guid in (12, 13, 14, 15)],
        )
        connection.exec_driver_sql(
            "CREATE TABLE global_auction_lots(id, owner_id, item_id, source_guid, quantity, cancelled_at)"
        )
        connection.exec_driver_sql(
            "INSERT INTO global_auction_lots VALUES(1,5,101,911,2,40),(2,5,101,912,2,NULL),(3,5,101,913,2,30)"
        )
        connection.exec_driver_sql("CREATE TABLE lab_auction_sales(lot_id, buyer_id)")
        connection.exec_driver_sql("INSERT INTO lab_auction_sales VALUES(2, 4)")
        connection.exec_driver_sql("CREATE TABLE global_markets(id, owner_id)")
        connection.exec_driver_sql("INSERT INTO global_markets VALUES(1, 5)")
        connection.exec_driver_sql(
            "CREATE TABLE global_market_lots(id, market_id, item_id, source_guid, quantity, listed)"
        )
        connection.exec_driver_sql(
            "INSERT INTO global_market_lots VALUES(1,1,101,711,2,0),(2,1,101,712,2,0),(3,1,101,713,2,1)"
        )
        connection.exec_driver_sql("CREATE TABLE global_market_deals(id, lot_id, buyer_id)")
        connection.exec_driver_sql("INSERT INTO global_market_deals VALUES(1, 1, 4)")
        mail.initialize_mail(db)
        mail.initialize_mail(db)
    with Session(engine) as db:
        restored = db.connection().exec_driver_sql("SELECT guid, source_guid FROM global_mail").all()
        assert dict(restored) == {
            12: 112,
            13: None,
            14: None,
            15: None,
            auction + 1: 911,
            auction + 2: 912,
            auction + 3: None,
            market + 3: 711,
            market + 8: 712,
            market + 11: None,
        }

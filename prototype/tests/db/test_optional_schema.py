"""Upgrade old optional world features in one ordinary SQLAlchemy session."""

import pytest
from sqlalchemy.orm import Session

from pwm.db import auction, ground_items, missions, sign_in
from pwm.db.accounts import Accounts


@pytest.mark.parametrize(
    ("initialize", "schema", "initial", "expected", "restored"),
    [
        (
            missions.initialize_missions,
            "CREATE TABLE global_missions (character_id, mission_id, stage, PRIMARY KEY(character_id, mission_id))",
            "INSERT INTO global_missions VALUES(3,916,1)",
            "SELECT character_id, mission_id, stage, loot_count, copy_event, copy_deadline, dialogue_visit FROM global_missions",
            (3, 916, 1, 0, 0, None, None),
        ),
        (
            ground_items.initialize_ground_drops,
            "CREATE TABLE global_ground_drops (obj_id INTEGER PRIMARY KEY, character_id, item_id, quantity)",
            "INSERT INTO global_ground_drops VALUES(1091,3,601,2)",
            "SELECT obj_id, quantity, party_id, expires_at, public_at, source_guid FROM global_ground_drops",
            (1091, 2, None, None, None, None),
        ),
        (
            ground_items.initialize_contributions,
            "CREATE TABLE global_drop_contributions"
            "(id INTEGER PRIMARY KEY, scene_class, scene_instance, actor_id, generation, character_id, party_id, amount)",
            "INSERT INTO global_drop_contributions VALUES(29,1024,1,71,2,3,NULL,190)",
            "SELECT id, generation, amount, opening_bonus FROM global_drop_contributions",
            (29, 2, 190, 0),
        ),
        (
            lambda db: sign_in.initialize(db, 1000),
            "CREATE TABLE global_daily_sign_in_claims(character_id, starts_at, day)",
            "INSERT INTO global_daily_sign_in_claims VALUES(3,1000,7)",
            "SELECT starts_at, day, claimed_on_day FROM global_daily_sign_in_claims",
            (1000, 7, None),
        ),
        (
            auction.initialize_bids,
            "CREATE TABLE lab_auction_bid_deliveries(lot_id INTEGER PRIMARY KEY, item_id, recipient_id, price)",
            "INSERT INTO lab_auction_bid_deliveries VALUES(123,52,5,199)",
            "SELECT lot_id, item_id, price, sack_guid, commission_bps FROM lab_auction_bid_deliveries",
            (123, 52, 199, None, 1000),
        ),
    ],
    ids=["missions", "ground", "contributions", "calendar", "bids"],
)
def test_optional_features_preserve_existing_rows(tmp_path, initialize, schema, initial, expected, restored):
    """Check defaults across startup and a repeated migration on the same connection."""
    engine = Accounts(tmp_path / "existing.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql(schema)
        connection.exec_driver_sql(initial)
        initialize(db)
        initialize(db)
    with Session(engine) as db:
        assert db.connection().exec_driver_sql(expected).one() == restored

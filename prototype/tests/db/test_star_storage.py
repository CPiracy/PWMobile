"""Test mapped Starplate feeds with week boundaries and interrupted storage."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.game import global_starplate as plate
from pwm.game.global_inventory import BAG_SCHEMA, load_bag


def test_starplate_feed_and_quota_are_one_transaction(tmp_path):
    """Reuse the previous experience on upgrade and debit only once in each week."""
    engine = Accounts(tmp_path / "star.db").engine
    feed = plate.ExperienceFeed(1, 21, 20, 100, level_up_at=40, weekly_limit=1)
    profile = plate.Starplate(37799, 1, {1: 1}, feed)
    now = 1768815000
    week = 7 * 86400
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(1)")
        connection.exec_driver_sql(
            "CREATE TABLE global_equipment (character_id INTEGER, slot INTEGER, item_id INTEGER)"
        )
        connection.exec_driver_sql("INSERT INTO global_equipment VALUES(1, ?, 37799)", (plate.STARPLATE_SLOT,))
        for schema in BAG_SCHEMA, plate.STARPLATE_SCHEMA, plate.STARPLATE_WEEKLY_FEED_SCHEMA:
            connection.exec_driver_sql(schema)
        connection.exec_driver_sql("INSERT INTO global_bag VALUES(32,1,1,21,0,3)")
        connection.exec_driver_sql(
            "CREATE TABLE global_starplate_experience(character_id, star_id, experience, PRIMARY KEY(character_id,star_id))"
        )
        plate.create_experience_schema(db)
        assert profile.change_selection(db, 1, 1, plate.ACTIVATE_TRAIT) == 1
        assert profile.selected(db, 1) == 1
        assert profile.add_experience(db, 1, 1, now=now)
        assert profile.add_experience(db, 1, 1, now=now) is None
        connection.exec_driver_sql(
            "CREATE TRIGGER skip_quota BEFORE UPDATE ON global_starplate_weekly_feeds BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError), Session(engine) as db, db.begin():
        profile.add_experience(db, 1, 1, now=now + week, gain_level=True)
    with Session(engine) as db, db.begin():
        assert profile.star_level(db, 1, 1) == 1
        assert load_bag(db, 1)[1].quantity == 2
        db.connection().exec_driver_sql("DROP TRIGGER skip_quota")
        assert profile.add_experience(db, 1, 1, now=now + week, gain_level=True)
        assert profile.star_level(db, 1, 1) == 2
        assert load_bag(db, 1)[1].quantity == 1
        assert profile.weekly_feeds_used(db, 1, plate.week_started_at(now + week)) == 1
        assert profile.change_selection(db, 1, 1, plate.CANCEL_TRAIT) == 0

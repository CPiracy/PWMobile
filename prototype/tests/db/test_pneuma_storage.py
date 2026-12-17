"""Preserve owned Pneuma shards, quest gates and upgrade costs across sessions."""

import sqlite3

import pytest
from sqlalchemy.orm import Session

from pwm.db import missions
from pwm.db.accounts import Accounts
from pwm.game import global_pneuma as pneuma
from pwm.protocol.catalog import command_type


@pytest.fixture
def engine(tmp_path):
    """Start with two characters and a pre-star collection for the eldest one."""
    engine = Accounts(tmp_path / "pneuma.db").engine
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(4), (5)")
        connection.exec_driver_sql("CREATE TABLE global_role_stats (character_id INTEGER PRIMARY KEY, level INTEGER)")
        connection.exec_driver_sql("INSERT INTO global_role_stats VALUES(4, 40), (5, 39)")
        connection.exec_driver_sql(missions.MISSION_SCHEMA)
        missions.accept(db, 4, pneuma.MISSION, missions.TURNED_IN, None)
        connection.exec_driver_sql(
            "CREATE TABLE global_pneuma(character_id, card_id, shards, PRIMARY KEY(character_id, card_id))"
        )
        connection.exec_driver_sql("INSERT INTO global_pneuma VALUES(4, 1, 5)")
        pneuma.create_schema(db)
    return engine


def test_restore_and_upgrade_without_spending_another_cards_shards(engine):
    """Allow one exact-cost upgrade and keep universal shards distinct."""
    role = {"id": 4, "level": 40}
    with Session(engine) as db, db.begin():
        pneuma.create_schema(db)
        assert not pneuma.card_update(db, {"id": 5, "level": 40}, 1, acquire=True)
        assert pneuma.star_up(db, 4, 1, pneuma.STAR_COSTS[2])
        assert pneuma.card_update(db, role, 2, acquire=True)
        assert pneuma.card_update(db, role, 2, acquire=True)
        for grade in (2, 3, 3):
            assert pneuma.card_update(db, role, add_shards=12, grade=grade)
        assert not pneuma.star_up(db, 4, 1, pneuma.STAR_COSTS[2])
    with Session(engine) as db:
        data = command_type(pneuma.SYNC_PNEUMA).FromString(pneuma.card_update(db, role))
        assert [(part.f1, part.f2, part.f4) for part in data.f1] == [(1, 2, 0), (2, 1, 50)]
        assert list(data.f9) == [0, 0, 12, 24, 0]
        assert not pneuma.can_dismantle(db, role, 1)


def test_refused_deposit_undoes_the_card_acquisition(engine):
    """A rejected universal credit rolls back the complete item operation."""
    role = {"id": 4, "level": 40}
    with pytest.raises(sqlite3.IntegrityError, match="universal Pneuma"), Session(engine) as db, db.begin():
        assert pneuma.card_update(db, role, 2, acquire=True)
        db.connection().exec_driver_sql(
            "CREATE TRIGGER reject_universal BEFORE INSERT ON global_pneuma_universal BEGIN SELECT RAISE(IGNORE); END"
        )
        pneuma.card_update(db, role, grade=2, add_shards=12)
    with Session(engine) as db:
        data = command_type(pneuma.SYNC_PNEUMA).FromString(pneuma.card_update(db, role))
        assert [(part.f1, part.f2, part.f4) for part in data.f1] == [(1, 1, 5)]
        assert not data.f9

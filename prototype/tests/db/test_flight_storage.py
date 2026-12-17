"""Exercise flight persistence without relying on the world session adapter."""

import sqlite3

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import flight
from pwm.db.query import run_ddl


def test_flight_receipt_and_failed_landing():
    """Verify one-time unlocks and restore the active flight on rollback.

    A second landing fails after the first removes the active flight.
    Rolling back both attempts restores the committed flight and appearance.
    """
    with Session(create_engine("sqlite://")) as db:
        for schema in flight.FLIGHT_SCHEMA, flight.FLIGHT_TUTORIAL_SCHEMA, flight.FLIGHT_WARDROBE_SCHEMA:
            run_ddl(db, schema)
        flight.claim(db, 17)
        assert flight.flight_tutorial_claimed(db, 17)
        assert not flight.flight_tutorial_claimed(db, 18)
        for appearance in (32, 13):
            assert not flight.owns(db, 17, appearance)
            assert flight.register_flight_fashion(db, 17, appearance)
            assert not flight.register_flight_fashion(db, 17, appearance)
            assert flight.owns(db, 17, appearance)
        assert flight.load_flight_fashions(db, 17) == (13, 32)
        flight.takeoff(db, 17, 91, 13)
        db.commit()
        flight.land(db, 17)
        assert flight.flight_state(db, 17) is None
        with pytest.raises(sqlite3.IntegrityError):
            flight.land(db, 17)
        db.rollback()
        assert tuple(flight.flight_state(db, 17)) == (91, 13)

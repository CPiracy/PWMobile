"""Preserve original ranks and transaction boundaries during Practice upgrades."""

import sqlite3

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import practice
from pwm.db.query import run_ddl


def test_upgraded_rank_and_spent_chance_roll_back_together():
    """Restore rank one and full charge after a conflicting upgrade.

    The first upgrade marks the stage complete. Rolling back the repeated
    rank update must also remove that completion.
    """
    with Session(create_engine("sqlite://")) as database:
        run_ddl(
            database,
            "CREATE TABLE global_practice_ranks (character_id INTEGER, node_id INTEGER, PRIMARY KEY(character_id,node_id))",
        )
        run_ddl(database, "INSERT INTO global_practice_ranks VALUES (9,3)")
        practice.ensure_practice_schema(database)
        practice.ensure_practice_schema(database)
        for schema in [practice.CHARGE_SCHEMA, practice.BREAKTHROUGH_SCHEMA, practice.OPEN_BREAKTHROUGH_SCHEMA]:
            run_ddl(database, schema)
        practice.open_stage(database, 9, 2)
        practice.open_stage(database, 9, 2)
        assert practice.opened(database, 9, 2)
        assert practice.node_rank(database, 9, 3) == 1
        practice.save_charge(database, 9, 3, 2, 70)
        practice.save_charge(database, 9, 3, 2, 100)
        database.commit()
        practice.spend_charge(database, 9, 3, 2)
        practice.advance_rank(database, 9, 3, 1, 0)
        practice.complete(database, 9, 3, 2)
        assert practice.completed(database, 9, 2, {3})
        assert not practice.completed(database, 9, 2, {4})
        with pytest.raises(sqlite3.IntegrityError, match="Practice rank"):
            practice.advance_rank(database, 9, 3, 1, 0)
        database.rollback()
        assert practice.learned_nodes(database, 9) == {3: 1}
        assert practice.charge(database, 9, 3, 2) == 100
        assert not practice.completed(database, 9, 2)


def test_stage_completion_cannot_issue_another_node_receipt():
    """Keep the original receipt when a different node is selected for the same stage."""
    with Session(create_engine("sqlite://")) as database:
        run_ddl(
            database,
            "CREATE TABLE global_practice_ranks (character_id INTEGER, node_id INTEGER, PRIMARY KEY(character_id,node_id))",
        )
        run_ddl(database, "INSERT INTO global_practice_ranks VALUES (9,3), (9,4)")
        practice.ensure_practice_schema(database)
        run_ddl(database, practice.BREAKTHROUGH_SCHEMA)
        practice.complete(database, 9, 3, 17)
        database.commit()
        with pytest.raises(sqlite3.IntegrityError, match="Practice breakthrough"):
            practice.complete(database, 9, 4, 17)
        database.rollback()
        assert practice.completed(database, 9, 17, {3})
        assert not practice.completed(database, 9, 17, {4})
        practice.complete(database, 9, 4, 19)
        assert practice.completed(database, 9, 19, {4})

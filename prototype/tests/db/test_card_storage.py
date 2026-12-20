"""Exercise old formation layouts and ordinary ORM operations together."""

import sqlite3
from contextlib import closing

import pytest
from sqlalchemy.orm import Session

from pwm.db import cards as storage
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction
from pwm.game import global_card_formation as cards
from pwm.protocol.catalog import command_type


@pytest.mark.parametrize("per_array", [False, True])
def test_restore_formations_then_advance_one_array_at_a_time(tmp_path, per_array):
    """Preserve both legacy key layouts, respect slot ownership and restore a closed formation."""
    engine = Accounts(tmp_path / "cards.db").engine
    first = cards.PreparedCard(401, 891, frozenset({0, 1}))
    second = cards.PreparedCard(502, 892, frozenset({0, 2}))
    formation = cards.CardFormation(
        12,
        first,
        (second,),
        array_count=2,
        rank_material_guid=620,
        resonance=cards.Resonance(frozenset({891, 892}), 11),
    )
    idx = int(per_array)
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(12)")
        if per_array:
            connection.exec_driver_sql(
                "CREATE TABLE global_card_formation_slot("
                "character_id, array_idx, card_guid, slot, PRIMARY KEY(character_id, array_idx))"
            )
            connection.exec_driver_sql("INSERT INTO global_card_formation_slot VALUES(12, 1, 401, 0)")
        else:
            connection.exec_driver_sql(
                "CREATE TABLE global_card_formation_slot(character_id INTEGER PRIMARY KEY, card_guid, slot)"
            )
            connection.exec_driver_sql("INSERT INTO global_card_formation_slot VALUES(12, 401, 0)")
        connection.exec_driver_sql(
            "CREATE TABLE global_card_formation_active(character_id INTEGER PRIMARY KEY, active_idx CHECK(active_idx IN(0,1)))"
        )
        connection.exec_driver_sql("INSERT INTO global_card_formation_active VALUES(12, ?)", (idx,))
        cards.initialize(db)
        connection.exec_driver_sql(cards.RANK_SCHEMA)
        assert formation.active_index(db) == idx
        assert formation.snapshot(db, change=(cards.EQUIP, 502, idx, 0)) is None
        assert formation.snapshot(db, change=(cards.EQUIP, 502, idx, 2))
        assert formation.critical_bonus(db) == 11
        assert formation.snapshot(db, rank_up=True)
        assert not formation.snapshot(db, rank_up=True)
        for count in (1, 2):
            assert formation.grant_exp_runes(db, 12, 3002, count)
        assert not formation.grant_exp_runes(db, 99, 3002, 1)
        assert formation.snapshot(db, active_change=(cards.CLOSE_ARRAY, idx))
    with Session(engine) as db, db.begin():
        cards.initialize(db)
        assert formation.active_index(db) == -1
        assert formation.card_rank(db) == 1
        assert formation.critical_bonus(db) == 0
        data = command_type(cards.SYNC_CARD).FromString(formation.snapshot(db))
        assert list(data.f2[idx].f1)[:3] == [401, 0, 502]
        assert list(data.f2[1 - idx].f1) == [0] * cards.SLOT_COUNT
        assert [(card.f2, card.f6) for card in data.f1] == [(891, 1), (892, 1), (3002, 3)]
        assert formation.snapshot(db, active_change=(cards.OPEN_ARRAY, idx))
        assert formation.critical_bonus(db) == 11
        assert formation.snapshot(db, change=(cards.UNEQUIP, 502, idx, 2))
        assert formation.critical_bonus(db) == 0


def test_rejected_rank_undoes_the_runes_in_the_same_transaction(tmp_path):
    """A missing rank write must not consume the accompanying resources."""
    engine = Accounts(tmp_path / "cards.db").engine
    card = cards.PreparedCard(446, 896, frozenset({2}))
    formation = cards.CardFormation(18, card, (), rank_material_guid=447)
    with Session(engine) as db, db.begin():
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(18)")
        cards.initialize(db)
        connection.exec_driver_sql(cards.RANK_SCHEMA)
        connection.exec_driver_sql(
            "CREATE TRIGGER skip_rank BEFORE INSERT ON global_card_formation_rank BEGIN SELECT RAISE(IGNORE); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="card rank"), Session(engine) as db, db.begin():
        assert formation.grant_exp_runes(db, 18, 3003, 1)
        formation.save_rank(db)
    with Session(engine) as db:
        assert formation.card_rank(db) == 0
        assert db.connection().exec_driver_sql("SELECT count(*) FROM global_exp_runes").scalar_one() == 0


def test_failed_legacy_copy_preserves_original_card_layout(tmp_path):
    """Keep the old layout and data if a new slot constraint rejects the copy."""
    engine = Accounts(tmp_path / "cards.db").engine
    ddl = "CREATE TABLE global_card_formation_slot(character_id INTEGER PRIMARY KEY, card_guid, slot)"
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES(12)")
        connection.exec_driver_sql(ddl)
        connection.exec_driver_sql("INSERT INTO global_card_formation_slot VALUES(12, 401, 5)")
    with pytest.raises(sqlite3.IntegrityError), transaction(engine, write=True) as db:
        cards.initialize(db)
    with transaction(engine, write=True) as db:
        connection = db.connection()
        stored = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_schema WHERE name = 'global_card_formation_slot'"
        ).scalar_one()
        assert stored == ddl
        assert connection.exec_driver_sql("SELECT * FROM global_card_formation_slot").one() == (12, 401, 5)
        assert (
            connection.exec_driver_sql(
                "SELECT name FROM sqlite_schema WHERE name = 'global_card_formation_slot_legacy'"
            ).first()
            is None
        )
        connection.exec_driver_sql("UPDATE global_card_formation_slot SET slot = 4")
        cards.initialize(db)
        assert connection.exec_driver_sql("SELECT * FROM global_card_formation_slot").one() == (12, 0, 401, 4)


@pytest.mark.parametrize("offline", [False, True])
def test_move_card_over_stale_occupant_is_atomic(tmp_path, offline):
    """Leave both slots unchanged when the replacement write is ignored."""
    engine = Accounts(tmp_path / "slots.db").engine
    with transaction(engine, write=True) as db:
        connection = db.connection()
        connection.exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        connection.exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        storage.initialize(db)
        target = connection.connection.driver_connection if offline else db
        assert storage.equip(target, 1, 0, 10, 0)
        assert storage.equip(target, 1, 0, 20, 1)
        assert storage.equip(target, 1, 1, 20, 1)
        connection.exec_driver_sql(
            "CREATE TRIGGER skip_move BEFORE INSERT ON global_card_formation_slot BEGIN SELECT RAISE(IGNORE); END"
        )
        assert not storage.equip(target, 1, 0, 10, 1)
        assert storage.occupant(target, 1, 0, 0) == 10
        assert storage.occupant(target, 1, 0, 1) == 20
        connection.exec_driver_sql("DROP TRIGGER skip_move")
        assert storage.equip(target, 1, 0, 10, 1)
        assert storage.occupant(target, 1, 0, 0) is None
        assert storage.occupant(target, 1, 0, 1) == 10
        assert storage.occupant(target, 1, 1, 1) == 20


@pytest.mark.parametrize("offline", [False, True])
def test_first_card_write_obeys_outer_session_rollback(tmp_path, offline):
    """Do not let a nested write commit before its owning session."""
    engine = Accounts(tmp_path / "rollback.db").engine
    with transaction(engine, write=True) as db:
        db.connection().exec_driver_sql("CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        db.connection().exec_driver_sql("INSERT INTO global_roles VALUES (1)")
        storage.initialize(db)
    with closing(sqlite3.connect(tmp_path / "rollback.db")) if offline else Session(engine) as db:
        assert storage.equip(db, 1, 0, 10, 0)
        db.rollback()
    with Session(engine) as db:
        assert storage.occupant(db, 1, 0, 0) is None

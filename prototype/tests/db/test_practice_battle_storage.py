"""Check one-time target migration and settlement on a plain ORM session."""

import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import practice_battle as store
from pwm.db import rounds
from pwm.db.query import run_ddl
from pwm.game.global_game import CUJU_SCENE, GlobalGameServer


def test_observer_migration_and_rejected_reward_restore_match():
    """Upgrade a legacy entry and roll back a win without a reward receipt.

    The saved match starts with 31 health. Rejection of the receipt must
    restore that health and leave neither a winner nor a paid reward.
    """
    match = (147, 2, 900)
    with Session(create_engine("sqlite://")) as database:
        run_ddl(
            database,
            "CREATE TABLE global_practice_match_entries (character_id INTEGER PRIMARY KEY,scene_class INTEGER,match_key TEXT,lobby_class INTEGER)",
        )
        run_ddl(database, "INSERT INTO global_practice_match_entries VALUES (17,147,'original',5)")
        for schema in [
            store.MATCH_SCHEMA,
            store.TARGET_SCHEMA,
            store.UPGRADE_SCHEMA,
            store.PRACTICE_BATTLE_REWARD_SCHEMA,
            store.PRACTICE_BATTLE_RESULT_SCHEMA,
        ]:
            run_ddl(database, schema)
        store.ensure_observer_column(database)
        store.ensure_observer_column(database)
        assert [row[0] for row in store.pending_entries(database, 147, "original")] == [17]
        store.mark_observer(database, 17, False)
        assert store.started(database, 147, "original")
        assert store.begin_upgrade(database, (147, 2))
        assert not store.begin_upgrade(database, (147, 2))
        store.remember(database, match, "original")
        store.remember(database, match, "original")
        with pytest.raises(sqlite3.IntegrityError, match="Conflicting"):
            store.remember(database, match, "next")
        store.import_health(database, match, 25, [(17, 31)])
        database.commit()
        run_ddl(
            database,
            "CREATE TRIGGER skip_reward BEFORE INSERT ON global_practice_battle_reward_receipts BEGIN SELECT RAISE(IGNORE); END",
        )
        store.save_health(database, match, 17, 25, 0)
        assert store.scorers(database, match, 25) == {17}
        store.finish(database, match, 17)
        assert store.winner(database, match) == 17
        with pytest.raises(sqlite3.IntegrityError, match="reward receipt"):
            store.save_receipt(database, match, 17, 9, 1)
        database.rollback()
        assert store.health(database, match, 17, 25) == 31
        assert store.winner(database, match) is None
        assert not store.rewarded(database, match)
        store.save_entry(database, 17, 147, "next", 8, True)
        assert tuple(store.entry(database, 17, 147)) == ("next", 8, 1)
        assert not store.started(database, 147, "next")
        store.clear_entry(database, 17, 147)
        assert store.entry(database, 17, 147) is None


def test_restore_match_scene_accepts_two_column_cuju_entry():
    """Resume the recorded Cuju round and use its lobby when the round changes."""
    with Session(create_engine("sqlite://")) as database:
        run_ddl(database, rounds.CUJU_ENTRY_SCHEMA)
        rounds.save_cuju_entry(database, 17, 26, 11)
        arena = SimpleNamespace(class_id=CUJU_SCENE, ball_round_id=26)
        lobby = SimpleNamespace(class_id=11)
        game = SimpleNamespace(
            world=SimpleNamespace(transaction=lambda: nullcontext(database)),
            cuju_lobby=None,
            practice_battle_conflicts=set(),
            match_lobbies={CUJU_SCENE: {11: lobby}},
        )
        assert GlobalGameServer.restore_match_scene(game, 17, arena) is arena
        arena.ball_round_id = 27
        assert GlobalGameServer.restore_match_scene(game, 17, arena) is lobby

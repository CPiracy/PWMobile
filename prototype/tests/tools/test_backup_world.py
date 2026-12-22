"""Exercise snapshot failure modes without touching an operator database."""

import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from backup_world import backup_world


@pytest.fixture
def source(tmp_path):
    """Provide a minimal versioned world in a directory with URI punctuation."""
    path = tmp_path / "source #1.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE alembic_version(version_num TEXT PRIMARY KEY);
            INSERT INTO alembic_version VALUES ('0001_accounts');
            CREATE TABLE characters(id INTEGER PRIMARY KEY);
            CREATE TABLE met_guide(character_id INTEGER REFERENCES characters(id));
            INSERT INTO characters VALUES (7);
        """)
    return path


@pytest.mark.parametrize("suffix", ["", "-wal", "-journal", "-shm"])
def test_snapshot_never_replaces_existing_state(source, suffix):
    """Keep earlier snapshots and detached journal files untouched."""
    destination = source.with_name("copy.db")
    existing = destination.with_name(destination.name + suffix)
    existing.write_bytes(b"previous")
    with pytest.raises(FileExistsError):
        backup_world(source, destination)
    assert existing.read_bytes() == b"previous"
    assert destination.exists() == (not suffix)


def test_failed_validation_never_publishes_a_file(source):
    """Keep invalid foreign keys out of a structurally sound snapshot."""
    destination = source.with_name("copy.db")
    with closing(sqlite3.connect(source)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        with db:
            db.execute("INSERT INTO met_guide VALUES (42)")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    with pytest.raises(ValueError, match="foreign key"):
        backup_world(source, destination)
    assert list(source.parent.iterdir()) == [source]


def test_busy_backup_times_out_and_next_invocation_can_succeed(source):
    """Bound retries on a locked source and publish only a subsequent complete copy."""
    destination = source.with_name("copy.db")
    with closing(sqlite3.connect(source)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        with pytest.raises(TimeoutError):
            backup_world(source, destination, timeout=0.01)
        assert not destination.exists()
    backup_world(source, destination)
    with closing(sqlite3.connect(destination)) as db:
        assert db.execute("SELECT id FROM characters").fetchall() == [(7,)]
    if os.name == "posix":
        assert destination.stat().st_mode & 0o077 == 0


def test_missing_or_empty_world_is_not_created_or_published(tmp_path):
    """Refuse an incorrect database path even if it points to an empty file."""
    source = tmp_path / "missing.db"
    destination = tmp_path / "copy.db"
    with pytest.raises((OSError, sqlite3.Error)):
        backup_world(source, destination)
    assert not list(tmp_path.iterdir())
    source.touch()
    with pytest.raises(ValueError, match="world"):
        backup_world(source, destination)
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_bad_deadline_leaves_no_copy(source, timeout):
    """Reject invalid copy limits before reading the world."""
    with pytest.raises(ValueError, match="timeout"):
        backup_world(source, source.with_name("copy.db"), timeout=timeout)
    assert list(source.parent.iterdir()) == [source]


def test_simultaneous_publication_preserves_the_first_copy(source):
    """Publish a complete file once when two operators use the same path."""
    destination = source.with_name("copy.db")
    with ThreadPoolExecutor(2) as workers:
        calls = [workers.submit(backup_world, source, destination) for _ in range(2)]
    errors = [call.exception() for call in calls if call.exception() is not None]
    assert len(errors) == 1 and isinstance(errors[0], FileExistsError)
    with closing(sqlite3.connect(destination)) as db:
        assert db.execute("SELECT id FROM characters").fetchall() == [(7,)]
    assert set(source.parent.iterdir()) == {source, destination}


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_snapshot_cannot_be_a_journal_of_another_database(source, suffix):
    """Keep normal writes from replacing a published copy under a reserved name."""
    destination = source.with_name(source.name + suffix)
    with pytest.raises(ValueError, match="reserved"):
        backup_world(source, destination)
    assert not destination.exists()
    with closing(sqlite3.connect(source)) as db:
        with db:
            db.execute("INSERT INTO characters VALUES (8)")
        assert db.execute("SELECT id FROM characters ORDER BY id").fetchall() == [(7,), (8,)]

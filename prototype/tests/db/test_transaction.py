"""Exercise the same connection across role operations and failed writes."""

import sqlite3

import pytest
import test_global_game as fixture
from sqlalchemy import update

from pwm.api.local_world import LocalWorldServer
from pwm.db.roles import Stats, owned_role
from pwm.db.transaction import transaction
from pwm.game.global_game import GlobalGameServer, Scene


def test_read_your_writes_and_rollback(tmp_path):
    """Keep the caller's snapshot, account scope and transaction on a failed update."""
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(
            world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK, starting_stats=fixture.LAB_STARTING_STATS
        ) as game,
    ):
        game.create_role("local", "First", {2: 0, 3: 1, 6: -1}, [0, 2**32 - 1])
        original = game.roles("local")[0]
        role_id = original["id"]
        with pytest.raises(sqlite3.IntegrityError), transaction(world.account_store.engine, write=True) as database:
            database.execute(update(Stats).where(Stats.character_id == role_id).values(level=71))
            assert owned_role(database, "local", role_id) == original | {"level": 71}
            assert owned_role(database, "second", role_id) is None
            assert game.role("local", role_id) == original
            database.execute(update(Stats).where(Stats.character_id == role_id).values(level=None))
        with transaction(world.account_store.engine) as database:
            assert owned_role(database, "local", role_id) == original

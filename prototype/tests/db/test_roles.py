"""Compare mapped Global role data to existing transaction-local reads."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.api.local_world import LocalWorldServer
from pwm.db import roles
from pwm.db.roles import list_roles
from pwm.game.global_game import GlobalGameServer, Scene

ROLE_COLUMNS = """
SELECT c.id, c.name, g.sex, g.profession, g.hair, g.face, g.body, g.x, g.y, g.z, g.appearance,
       g.ground_profile, g.scene_class, g.scene_instance, g.skill_soul, g.divinity,
       COALESCE(s.level, 1) AS level, s.hp, s.max_hp, s.mp, s.max_mp, s.experience,
       s.strength, s.dexterity, s.vitality, s.magic, s.luck
FROM characters c JOIN global_roles g ON c.id = g.character_id
LEFT JOIN global_role_stats s ON c.id = s.character_id
WHERE c.account_id = ?
"""


@pytest.mark.parametrize("stats", [None, fixture.LAB_STARTING_STATS])
def test_role_projection(tmp_path, stats):
    """Match character order, appearance, optional stats and owner filtering."""
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(
            world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK, starting_stats=stats
        ) as game,
    ):
        for owner, name in (("local", "First"), ("second", "Another"), ("local", "Last")):
            game.create_role(owner, name, {2: 0, 3: 1, 6: -1}, [0, 2**32 - 1])
        with closing(world.connect()) as database:
            expected = [dict(row) for row in database.execute(ROLE_COLUMNS + " ORDER BY c.id", ("local",))]
        assert list_roles(world.account_store.engine, "local") == expected
        assert list_roles(world.account_store, "local") == expected
        assert game.roles("local") == expected
        assert game.role("local", expected[1]["id"]) == expected[1]
        assert game.role("second", expected[0]["id"]) is None


def test_position_and_stats_require_the_original_owner_and_share_the_transaction(tmp_path):
    """Reject cross-account movement and roll back a skipped resource update."""
    with (
        LocalWorldServer(tmp_path / "roles.db", port=0, accounts=fixture.ACCOUNTS) as world,
        GlobalGameServer(
            world, 0, Scene(11, fixture.SPAWN), send_mask=fixture.SERVER_MASK, starting_stats=fixture.LAB_STARTING_STATS
        ) as game,
    ):
        game.create_role("local", "First", {2: 0, 3: 1, 6: -1}, [])
        (before,) = game.roles("local")
        role_id = before["id"]
        destination = Scene(18, (7, 8, 9))
        with world.transaction(write=True) as db:
            assert not roles.update_role_position(db, "second", role_id, (7, 8, 9), destination, None)
            assert roles.levels(db, [role_id, role_id + 1]) == {role_id: 1}
            assert roles.in_scene(db, role_id, 11)
        assert game.roles("local") == [before]
        with closing(world.connect()) as db:
            db.execute(
                "CREATE TRIGGER skip_hp BEFORE UPDATE OF hp ON global_role_stats BEGIN SELECT RAISE(IGNORE); END"
            )
        with pytest.raises(sqlite3.IntegrityError), world.transaction(write=True) as db:
            assert roles.update_role_position(db, "local", role_id, (7, 8, 9), destination, None)
            assert roles.in_scene(db, role_id, 18)
            roles.save_stats(db, role_id, hp=1, mp=4)
        assert game.roles("local") == [before]


def test_startup_rejects_partially_initialized_stats(tmp_path):
    """Retry a failed legacy profile upgrade without replacing any existing stat row.

    Args:
        tmp_path: Isolated world database directory.
    """
    path = tmp_path / "roles.db"
    scene = Scene(11, fixture.SPAWN)
    profile = {"send_mask": fixture.SERVER_MASK, "starting_stats": fixture.LAB_STARTING_STATS}
    with LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world:
        with GlobalGameServer(world, 0, scene, send_mask=fixture.SERVER_MASK) as game:
            for name in ("First", "Second"):
                game.create_role("local", name, {2: 0, 3: 1}, [])
        with closing(world.connect()) as database:
            database.execute("""
                CREATE TRIGGER skip_second BEFORE INSERT ON global_role_stats
                WHEN NEW.character_id = 2 BEGIN SELECT RAISE(IGNORE); END
            """)
        with pytest.raises(sqlite3.OperationalError), GlobalGameServer(world, 0, scene, **profile):
            pytest.fail("World started with only the first role initialized")
        with closing(world.connect()) as database:
            assert database.execute("SELECT COUNT(*) FROM global_role_stats").fetchone()[0] == 0
            database.execute("DROP TRIGGER skip_second")
        with GlobalGameServer(world, 0, scene, **profile) as game:
            assert [role["max_hp"] for role in game.roles("local")] == [49, 49]
        with closing(world.connect()) as database:
            database.execute("UPDATE global_role_stats SET hp = 21 WHERE character_id = 2")
        with GlobalGameServer(world, 0, scene, **profile) as game:
            assert [role["hp"] for role in game.roles("local")] == [49, 21]

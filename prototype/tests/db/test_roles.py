"""Compare mapped Global role data to existing transaction-local reads."""

from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.api.local_world import LocalWorldServer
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
        assert game.roles("local") == expected
        assert game.role("local", expected[1]["id"]) == expected[1]
        assert game.role("second", expected[0]["id"]) is None

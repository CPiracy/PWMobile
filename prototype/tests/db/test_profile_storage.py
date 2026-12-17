"""Exercise selective upgrades on one world with successive game profiles."""

from contextlib import closing
from functools import partial

import test_global_game as fixture

from pwm.api.local_world import LocalWorldServer
from pwm.db.query import table_names
from pwm.game.global_game import GlobalGameServer, Scene

BASE = {
    "global_cuju_entries",
    "global_party_targets",
    "global_practice_match_entries",
    "global_role_stats",
    "global_role_titles",
    "global_roles",
    "lab_title_selection",
}
INVENTORY = {
    "global_auto_sell",
    "global_bag",
    "global_bag_cooldowns",
    "global_bag_split_receipts",
    "global_equipment",
    "global_equipped_container",
    "global_ground_drops",
    "global_study_materials",
}
MAIL = {"global_mail", "global_wallet", "lab_player_mail"}


def test_growing_and_reducing_game_profile_keeps_optional_player_data(tmp_path):
    """Install only active features and preserve an item across a reduced profile."""
    path = tmp_path / "changing.db"
    scene = Scene(11, fixture.SPAWN)
    bag = {"slots": 3, "items": {"11002": {"max_stack": 99, "bound": True}}}
    with LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world:

        def current_tables():
            """Read the database after each server has published its schema."""
            with world.transaction() as session:
                return table_names(session)

        launch = partial(GlobalGameServer, world, 0, scene, send_mask=fixture.SERVER_MASK)
        expected = current_tables() | BASE
        with launch() as game:
            assert current_tables() == expected
            owner = game.create_role("local", "Rider", {2: 0, 3: 1}, [])["id"]
        with launch(bag=bag) as game:
            expected.update(INVENTORY)
            assert current_tables() == expected
            assert game.grant_item("local", owner, 11002, 3)
        with launch(mail=[]):
            expected.update(MAIL)
            assert current_tables() == expected
        with launch():
            assert current_tables() == expected
    with LocalWorldServer(path, port=0, accounts=fixture.ACCOUNTS) as world, closing(world.connect()) as database:
        assert table_names(database) == expected
        assert tuple(database.execute("SELECT item_id, quantity FROM global_bag").fetchone()) == (11002, 3)
        assert database.execute("PRAGMA foreign_key_check").fetchall() == []
        assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

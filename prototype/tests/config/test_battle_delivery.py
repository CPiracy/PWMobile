"""Exercise authored victory prizes with the world and its actual receipt table."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail"])
def test_winner_mail(tmp_path, policy):
    """Retry a denied receipt and never duplicate mail for a settled match."""
    config = tmp_path / "policy.toml"
    config.write_text(f'economy.delivery.reward = "{policy}"')
    settings = ConfigFiles.load([config]).model

    def configured(world, *args, **kwargs):
        """Start the scoring lab with configured delivery."""
        world.settings = settings
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    match = Scene(229402, (18, 0, 27), instance=46, exit_to=229401, npcs=(SceneNpc(501, 502, (19, 0, 27), 1, 2),))
    lobby = Scene(
        229401,
        (14, 0, 23),
        practice_admission={
            "scene_class": match.class_id,
            "role_ids": [1, 2],
            "battle": {
                "start_at": 1800200000,
                "armies": [
                    {"id": 11, "name": "East", "home": (18, 0, 27)},
                    {"id": 12, "name": "West", "home": (20, 0, 31)},
                ],
                "score_target": 501,
                "reward": {"item_id": 701, "quantity": 1},
            },
        },
    )
    combat = {
        "attacks": [{"profession": 1, "skill_id": 601, "min_level": 1, "damage": 9, "radius": 4, "cooldown_ms": 500}],
        "targets": [{"scene_class": match.class_id, "server_id": 501, "hp": 18}],
    }
    bag = {"slots": 1, "items": {str(k): {"max_stack": 1, "bound": False} for k in (700, 701)}}
    with (
        harness.serve(
            lobby,
            extra_scenes=(match,),
            game_factory=configured,
            combat=combat,
            bag=bag,
            starting_stats=fixture.LAB_STARTING_STATS,
        ) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as db,
    ):
        harness.take(client, 10003)
        role = harness.create(client, "Cedar")
        harness.read_scene(client, role, class_id=lobby.class_id, config={587: 0, 2147: 1})
        battle = lobby.practice_admission.battle
        if policy == "bag_or_mail":
            assert game.grant_item("local", role, 700, 1)
        db.execute("""CREATE TRIGGER skip_prize BEFORE INSERT ON global_practice_battle_reward_receipts
                    BEGIN SELECT RAISE(IGNORE); END""")
        with pytest.raises(sqlite3.IntegrityError), web.transaction(write=True) as conn:
            game.grant_practice_winner_reward(conn, match, battle, role)
        assert not db.execute("SELECT item_id FROM global_mail").fetchall()
        db.execute("DROP TRIGGER skip_prize")
        with web.transaction(write=True) as conn:
            assert game.grant_practice_winner_reward(conn, match, battle, role) is not None
        with web.transaction(write=True) as conn:
            assert game.grant_practice_winner_reward(conn, match, battle, role) is None
        rows = db.execute("SELECT role_id,item_id,quantity,bound FROM global_mail")
        assert list(map(tuple, rows)) == [(role, 701, 1, 0)]
        assert db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0] == (policy == "bag_or_mail")

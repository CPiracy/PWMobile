"""Group victory mail shares its transaction with the unique participant receipt."""

from contextlib import closing

import test_global_game as fixture

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc


def test_mailed_copy_reward(tmp_path):
    """Retry after a rejected receipt without leaving duplicate items or letters."""
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "copy.sqlite3"
    landing = Scene(861302, (3, 0, 0))
    room = Scene(
        861301,
        (0, 0, 0),
        exit_to=landing.class_id,
        copy_deadline=1800700125,
        copy_progress=True,
        copy_reward={"role_ids": [1, 2], "item_id": 8677201, "quantity": 3},
        npcs=(SceneNpc(8677121, 8677131, (1, 0, 0), 1, 2),),
    )
    bag = {"slots": 1, "items": {"8677201": {"max_stack": 10, "bound": True}}}
    combat = {
        "attacks": [
            {"profession": 1, "skill_id": 8677301, "min_level": 1, "damage": 1, "radius": 2.5, "cooldown_ms": 1000}
        ],
        "targets": [{"scene_class": room.class_id, "server_id": 8677121, "hp": 1, "shared_respawn_ms": 60000}],
    }

    def configured(world, *args, **kwargs):
        """Use mail for the original grant and bag delivery for the replay."""
        world.settings.economy.delivery["reward"] = "mail"
        return GlobalGameServer(world, *args, scene_players=True, **kwargs)

    with (
        harness.serve(room, extra_scenes=(landing,), combat=combat, bag=bag, game_factory=configured) as (web, game),
        closing(web.connect()) as db,
    ):
        token = harness.ticket(web, fixture.TEST_KEY)[0]
        role = game.create_role("local", "RewardFirst", {2: 0, 3: 1}, [])["id"]
        with db:
            db.execute("UPDATE global_roles SET scene_instance = 1 WHERE character_id = ?", (role,))
            db.execute("""INSERT INTO global_shared_combat_spawns
                (scene_class, scene_instance, actor_id, hp, max_hp, generation)
                VALUES (861301, 1, 8677121, 1, 1, 2)""")
            db.execute("""CREATE TRIGGER reject_claim BEFORE INSERT ON global_group_copy_reward_receipts
                BEGIN SELECT RAISE(IGNORE); END""")
        endpoint = f"/characters/{role}/group-copy/reward"
        assert fixture.request(web.server_port, "POST", endpoint, token, {}) == (503, {"error": "storage_unavailable"})
        assert not db.execute("SELECT * FROM global_mail").fetchall()
        db.execute("DROP TRIGGER reject_claim")
        assert fixture.request(web.server_port, "POST", endpoint, token, {})[0] == 201
        web.settings.economy.delivery["reward"] = "bag"
        assert fixture.request(web.server_port, "POST", endpoint, token, {}) == (
            409,
            {"error": "group_copy_reward_claimed"},
        )
        assert list(map(tuple, db.execute("SELECT item_id, quantity, bound FROM global_mail"))) == [(8677201, 3, 1)]
        assert not db.execute("SELECT * FROM global_bag").fetchall()

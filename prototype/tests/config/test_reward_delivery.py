"""Verify game reward delivery against the same committed mission progress."""

import sqlite3
from contextlib import closing

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_mail import MAIL_UPDATE
from pwm.protocol.global_wire import integer


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail"])
def test_reward_mail(tmp_path, policy):
    """Rollback a denied second reward, then issue exactly one letter per item.

    Args:
        tmp_path: Isolated world database and settings.
        policy: Mail directly or fall back on a full backpack.
    """
    path = tmp_path / "policy.toml"
    path.write_text(f'economy.delivery.reward = "{policy}"')
    settings = ConfigFiles.load([path]).model
    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    quest = dict(
        fixture.LAB_QUEST,
        mission_id=8189,
        action={"complete_on_accept": True},
        items=[{"item_id": 70001, "quantity": 4}, {"item_id": 70002, "quantity": 1}],
    )
    bag = {
        "slots": 1,
        "items": {
            "70001": {"max_stack": 5, "bound": True},
            "70002": {"max_stack": 1, "bound": False},
            "70003": {"max_stack": 1, "bound": False},
        },
    }

    def configured(world, *args, **kwargs):
        """Apply the loaded configuration before creating the game listener."""
        world.settings = settings
        return GlobalGameServer(world, *args, **kwargs)

    with (
        harness.serve(
            Scene(41, (0, 0, 0)),
            quest=quest,
            bag=bag,
            game_factory=configured,
            starting_stats=fixture.LAB_STARTING_STATS,
        ) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as db,
    ):
        harness.take(client, 10003)
        role = harness.create(client, "LabBagPrize")
        harness.read_scene(client, role, class_id=41, config={587: 0, 2147: 1})
        client.send(10276, integer(1, 1))
        harness.take(client, 11606)
        if policy == "bag_or_mail":
            assert game.grant_item("local", role, 70003, 1)
        mission = game.missions[8189]
        assert game.change_mission("local", role, mission, commit=False)
        db.execute("""CREATE TRIGGER reject_reward_experience BEFORE UPDATE OF experience ON global_role_stats
                BEGIN SELECT RAISE(FAIL, 'test reward write failure'); END""")
        with pytest.raises(sqlite3.Error):
            game.change_mission("local", role, mission, commit=True)
        assert not db.execute("SELECT * FROM global_mail").fetchall()
        db.execute("DROP TRIGGER reject_reward_experience")
        client.send(12895, integer(1, 8189))
        client.send(1)
        packets = []
        while (packet := client.receive()) != (2, b""):
            assert packet is not None
            packets.append(packet[0])
        assert packets.count(MAIL_UPDATE) == 2
        assert game.change_mission("local", role, mission, commit=True) is None
        rows = db.execute("SELECT item_id, quantity, bound FROM global_mail ORDER BY item_id")
        assert list(map(tuple, rows)) == [(70001, 4, 1), (70002, 1, 0)]
        assert db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0] == (policy == "bag_or_mail")

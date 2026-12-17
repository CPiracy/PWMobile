"""Exercise reward routing on game requests and durable claim markers."""

import sqlite3
from contextlib import closing
from time import time

import pytest
import test_global_game as fixture

from pwm.config.documents import ConfigFiles
from pwm.game import global_achievements as achievements
from pwm.game.global_activeness import ACTIVENESS_CLAIM
from pwm.game.global_delivery import ItemDelivery
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_mail import MAIL_UPDATE
from pwm.protocol.global_wire import integer


def collect(client):
    """Read notifications until a ping completes."""
    client.send(1)
    events = []
    while (packet := client.receive()) != (2, b""):
        assert packet is not None
        if packet[0] == 1:
            client.send(2)
        events.append(packet[0])
    return events


@pytest.mark.parametrize("policy", ["mail", "bag_or_mail", "bag"])
def test_milestones(tmp_path, policy):
    """Check all three requests, duplicate claims and retry after a failed letter."""
    config = tmp_path / "policy.toml"
    config.write_text(f'economy.delivery.reward = "{policy}"')
    settings = ConfigFiles.load([config]).model

    def configured(world, *args, **kwargs):
        """Apply the loaded configuration before creating the game server."""
        world.settings = settings
        return GlobalGameServer(world, *args, **kwargs)

    harness = fixture.GlobalGameTest()
    harness.database = tmp_path / "game.sqlite3"
    activity = {
        "minimum_level": 1,
        "day_start_hour_utc": 16,
        "defeat": {"npc_data_id": 1007, "activity_id": 20, "points": 20, "limit": 1},
        "reward": {"award_index": 0, "required_points": 20, "item_id": 702, "quantity": 1},
    }
    progression = {
        "automatic": {
            "max_auto_level": 9,
            "server_level": 9,
            "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
            "achievement_level_records": {"91": {"min_level": 1, "points": 5, "item_id": 703, "quantity": 1}},
            "achievement_point_rewards": {"7": {"min_points": 5, "item_id": 704, "quantity": 1}},
        }
    }
    combat = {
        "attacks": [{"profession": 1, "skill_id": 42100, "min_level": 1, "damage": 5, "radius": 4, "cooldown_ms": 1}],
        "targets": [{"scene_class": 11, "server_id": 10001, "hp": 5}],
    }
    scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(10001, 1007, (0, 0, 1), 28, 3),))
    bag = {"slots": 1, "items": {str(k): {"max_stack": 1, "bound": True} for k in range(701, 705)}}
    with (
        harness.serve(
            scene,
            game_factory=configured,
            bag=bag,
            progression=progression,
            combat=combat,
            activeness=activity,
            starting_stats=fixture.LAB_STARTING_STATS,
            mail=[] if policy == "bag" else None,
        ) as (web, game),
        harness.connect(game, harness.ticket(web, fixture.TEST_KEY)[1]) as client,
        closing(web.connect()) as db,
    ):
        harness.take(client, 10003)
        role = harness.create(client, "Milestones")
        harness.read_scene(client, role, config={587: 0, 448: 1, 2147: 1})
        client.send(10276, integer(1, 1))
        collect(client)
        if policy != "mail":
            assert game.grant_item("local", role, 701, 1)
        with web.transaction(write=True) as conn:
            assert game.activeness.award_defeat(conn, {"id": role, "level": 1}, game.activeness.day(time()), 1007)
        claims = [
            (ACTIVENESS_CLAIM, 0),
            (achievements.CLAIM_ACHIEVEMENT_RECORD_REWARD, 91),
            (achievements.CLAIM_ACHIEVEMENT_POINT_REWARD, 7),
        ]
        db.execute("""CREATE TRIGGER reject_letter BEFORE INSERT ON global_mail
                BEGIN SELECT RAISE(FAIL, 'test letter refusal'); END""")
        if policy != "bag":
            grant = ItemDelivery.for_world(web, "reward", "Activeness")
            with pytest.raises(sqlite3.IntegrityError), web.transaction(write=True) as conn:
                game.activeness.claim(
                    conn,
                    {"id": role, "level": 1},
                    game.activeness.day(time()),
                    game.bag,
                    game.activeness.reward,
                    grant=grant,
                )
        for command, claim in claims[1:]:
            client.send(command, integer(1, claim))
        assert MAIL_UPDATE not in collect(client)
        db.execute("DROP TRIGGER reject_letter")
        for command, claim in claims:
            client.send(command, integer(1, claim))
            assert collect(client).count(MAIL_UPDATE) == (policy != "bag")
            client.send(command, integer(1, claim))
            assert MAIL_UPDATE not in collect(client)
        rows = db.execute("SELECT item_id,quantity,bound FROM global_mail ORDER BY item_id")
        assert list(map(tuple, rows)) == ([] if policy == "bag" else [(702, 1, 1), (703, 1, 1), (704, 1, 1)])
        assert db.execute("SELECT COUNT(*) FROM global_bag").fetchone()[0] == (policy != "mail")

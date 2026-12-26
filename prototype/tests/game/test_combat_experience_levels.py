"""Exercise level-limited combat experience across ordinary reward paths."""

from functools import partial
from unittest.mock import patch

import pytest
import test_global_game as fixture
from protocol.fixture_fields import integer, scalar_fields
from test_read_message_quest import packets_through_heartbeat

from pwm.config.combat import Combat
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.protocol.global_wire import LOGIN_RESULT


@pytest.mark.parametrize("reward_path", ["personal", "shared", "split"])
def test_experience_range_is_inclusive_and_checks_each_earned_level(reward_path):
    """Award XP only in the band and preserve ordinary rewards at every level."""
    case = fixture.GlobalGameTest()
    case.setUp()
    try:
        position = (0.25, 2.5, 0.25)
        ids = range(41001, 41006)
        scene = Scene(
            11,
            position,
            npcs=tuple(SceneNpc(key, 6289, position, 1, 2) for key in ids),
            share_experience=reward_path == "split",
        )
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 50101, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1}
            ],
            "targets": [
                {
                    "scene_class": scene.class_id,
                    "server_id": key,
                    "hp": 1,
                    "experience": 7,
                    **({"experience_levels": [2, 3]} if offset != 1 else {}),
                    **({"shared_respawn_ms": 60_000, "shared_corpse_ms": 1_000} if reward_path != "personal" else {}),
                }
                for offset, key in enumerate(ids)
            ],
        }
        combat = Combat.model_validate(combat).model_dump(exclude_none=True)
        progression = {
            "automatic": {
                "max_auto_level": 5,
                "server_level": 5,
                "levels": {
                    str(level): {"exp_required": 7, "stat_increases_by_profession": {"1": {"max_hp": 1}}}
                    for level in range(1, 5)
                },
            },
        }
        factory = partial(GlobalGameServer, scene_players=reward_path != "personal")
        serve = partial(
            case.serve,
            scene,
            combat=combat,
            progression=progression,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=factory,
        )
        now = 1_000_000_000
        with (
            patch("pwm.game.global_game.time_ns", side_effect=lambda: now),
            serve() as (web, game),
            case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: now / 1_000_000_000
            case.take(client, LOGIN_RESULT)
            role = case.create(client, "TrialProgress")
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            packets_through_heartbeat(client)
            for key, level, amounts in zip(ids, (1, 2, 3, 4, 4), ([], [7], [7], [7], []), strict=True):
                client.send(12890, integer(1, 50101) + integer(2, key))
                packets = packets_through_heartbeat(client)
                assert {1: key, 2: 7, 3: 1} in [
                    dict(scalar_fields(body)) for opcode, body in packets if opcode == 10708
                ]
                assert [dict(scalar_fields(body))[1] for opcode, body in packets if opcode == 11468] == amounts
                saved = game.role("local", role)
                assert (saved["level"], saved["experience"]) == (level, 0)
                now += 1_000_000
    finally:
        case.doCleanups()

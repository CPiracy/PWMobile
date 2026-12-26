"""Exercise timed survival and ward defence with mounted contacts and rooms."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from loopback_client import pending_packets
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_game import COPY_SCENE_LEFT_TIME, COPY_SCENE_RESULT
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_SPECIAL_OPERATE

DEFEND, SURVIVE, FOLLOW_UP = 2686, 2828, 2811


def seed(game, account, mission, name):
    """Provide one prior native story receipt and the matching eligible role."""
    quest = game.missions[mission]
    level = quest.copy_scene.min_level
    who = game.create_role(account, name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    scene = game.scenes[quest.scene_class]
    with game.world.transaction(write=True) as db:
        assert missions.accept(db, who, quest.prerequisite_id, missions.TURNED_IN, None)
        assert roles.update_role_position(db, account, who, scene.spawn, scene, scene.ground_profile)
        db.execute(
            text("UPDATE global_role_stats SET level = :level WHERE character_id = :role"),
            {"role": who, "level": level},
        )
    return who


def pulse(career, at, *, result_scene=None):
    """Advance the world clock and wait for the connection's actual copy result."""
    career.clock.value = at
    packets = []
    career.game.service_actions()
    expected = 10954 if result_scene is not None else COPY_SCENE_LEFT_TIME
    for opcode, payload in pending_packets(career.client, "timed encounter result"):
        packets.append((opcode, payload))
        if fields(packets, COPY_SCENE_RESULT) and fields(packets, expected):
            break
    if result_scene is not None:
        career.acknowledge(packets, result_scene)
    return fields(packets, COPY_SCENE_RESULT)


def deadline(career, mission):
    """Read the active deadline created by the native scene acknowledgement."""
    with career.game.world.transaction() as db:
        return missions.copy_deadline(db, career.role_id, mission)


def enter(career, quest, *, retry=False):
    """Walk to the actual issuing actor and take the native room assignment."""
    career.walk(quest.npc.area)
    command = MISSION_SPECIAL_OPERATE if retry else MISSION_ACCEPT
    career.acknowledge(career.request(command, (1, quest.mission_id)), quest.copy_scene.scene_class)


def test_native_mount_defends_aya_and_runs_two_independent_survival_windows(tmp_path):
    """Include losing a ward, retrying with combat and two confirmed 30 second holds."""
    clock = Clock(420_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "timed-encounters.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        defender = seed(game, "first", DEFEND, "WardShield")
        survivor = seed(game, "second", SURVIVE, "TwoHolds")
        defence, hold = (game.missions[key] for key in (DEFEND, SURVIVE))
        assert (
            defence.scene_class,
            defence.copy_scene.scene_class,
            defence.npc.data_id,
            defence.turn_in_npc.data_id,
        ) == (592, 674, 9307, 9301)
        assert (hold.scene_class, hold.copy_scene.scene_class, hold.npc.data_id) == (38, 324, 5966)
        with selected(game, clock, "first", defender) as career:
            enter(career, defence)
            end = deadline(career, DEFEND)
            at = end - defence.copy_scene.encounter.seconds
            lost = pulse(career, at + 15, result_scene=592)
            assert lost[0][1] == 0
            assert career.stage(DEFEND) == missions.ACCEPTED
            career.commit(DEFEND, False)
            enter(career, defence, retry=True)
            end = deadline(career, DEFEND)
            target_id = defence.copy_scene.defeat_targets[0]
            target = game.combat_targets[674, target_id]
            actor = next(npc for npc in career.scene().npcs if npc.server_id == target_id)
            career.victory(actor, target_id, target.hp)
            assert career.stage(DEFEND) == missions.ACCEPTED
            won = pulse(career, end, result_scene=592)
            assert won[0][1] == 1
            career.walk(defence.turn_in_npc.area)
            career.commit(DEFEND)
            career.commit(DEFEND, False)
        with selected(game, clock, "second", survivor) as career:
            enter(career, hold)
            first_end = deadline(career, SURVIVE)
            clock.value = first_end - 1
            game.service_actions()
            career.request(1)
            assert career.stage(SURVIVE) == missions.ACCEPTED
            assert career.stage(FOLLOW_UP) is None
            first = pulse(career, first_end)
            assert first[0][1] == 1
            assert career.stage(SURVIVE) == missions.TURNED_IN
            second_end = deadline(career, FOLLOW_UP)
            assert second_end - first_end == 30
            clock.value = second_end - 1
            game.service_actions()
            career.request(1)
            assert career.stage(FOLLOW_UP) == missions.ACCEPTED
            second = pulse(career, second_end, result_scene=38)
            assert second[0][1] == 1
            assert career.stage(FOLLOW_UP) == missions.TURNED_IN

"""Play the authored opponent in the compiled native Pinnacle room."""

from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, fields, selected
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions, roles
from pwm.game import global_pinnacle as native
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea
from pwm.protocol.catalog import command_type


def test_pinnacle_followup_from_a_paid_paperclip_lesson(tmp_path):
    """Fight the actual listed opponent and turn in the Global tutorial once."""
    clock = Clock(230000)
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "pinnacle-2708.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role(ACCOUNT, "PinnacleTrainee", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        mission = game.missions[642]
        room = game.scenes[mission.copy_scene.scene_class]
        scene = game.scenes[mission.npc.scene_class]
        with game.world.transaction(write=True) as db:
            baseline = roles.owned_role(db, ACCOUNT, role)
            roles.save_role_progression(db, dict(baseline, level=27))
            assert roles.update_role_position(db, ACCOUNT, role, mission.npc.area.position, scene, scene.ground_profile)
        with selected(game, clock, role) as career:
            career.accept(642, False)
            with game.world.transaction(write=True) as db:
                assert missions.accept(db, role, 7321, missions.TURNED_IN, None)
            career.accept(642)
            career.commit(642, False)
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, 642)), 10954)
            (list_body,) = [raw for opcode, raw in career.request(native.LIST) if opcode == native.OPPONENTS]
            (opponent,) = command_type(native.OPPONENTS).FromString(list_body).f7
            career.acknowledge(career.request(native.CHALLENGE, (1, opponent), (2, 1)), 56)
            (actor,) = room.npcs
            assert actor.server_id == opponent
            skill = game.basic_attack_for(career.role())
            career.walk(MissionArea(actor.position, min(skill.effect.radius, 0.8)))
            health = game.combat_targets[(56, opponent)].hp
            while health:
                clock.value += skill.effect.cooldown_ms / 1000 + 0.1
                game.service_actions()
                packets = career.request(USE_SKILL, (1, skill.skill_id), (2, opponent))
                (hit,) = fields(packets, SHOW_DAMAGE)
                health = max(0, health - hit[3])
            assert fields(packets, native.RESULT)[0][2] == 0
            career.acknowledge(packets, scene.class_id)
            assert career.stage(642) == missions.COMPLETED
            before = career.holdings()
            career.commit(642)
            career.commit(642, False)
            assert tuple(a - b for a, b in zip(career.holdings(), before, strict=True)) == (0, 100, 20)

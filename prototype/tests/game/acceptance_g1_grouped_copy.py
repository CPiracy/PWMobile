"""Clear both authored seafolk groups with native combat and report delivery."""

from unittest.mock import patch

from acceptance_g1_timed_encounters import seed
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_missions import MISSION_PARAM, MISSION_SPECIAL_OPERATE, MissionArea, MissionParam

MISSION, ROOM = 2687, 675


def clear_group(career, slot, actors):
    """Confirm each real kill and the corresponding visible group counter."""
    for expected, actor_id in enumerate(actors, start=1):
        actor = next(npc for npc in career.scene().npcs if npc.server_id == actor_id)
        packets = career.victory(actor, actor_id, career.game.combat_targets[ROOM, actor_id].hp)
        counts = [MissionParam.FromString(payload) for opcode, payload in packets if opcode == MISSION_PARAM]
        assert [(row.mission_id, row.target_index, row.value) for row in counts] == [(MISSION, slot, expected)]
    return packets


def test_native_two_wave_copy_needs_all_eight_foes_and_one_report(tmp_path):
    """After one won group and a reconnect, only the saved second group remains."""
    clock = Clock(460_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "grouped-copy.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        owner = seed(game, "first", MISSION, "WaveCrew")
        quest = game.missions[MISSION]
        first, second = quest.copy_scene.target_groups
        assert (quest.npc.data_id, quest.turn_in_npc.data_id, quest.copy_scene.scene_class) == (9301, 9303, ROOM)
        assert tuple(map(len, quest.copy_scene.target_groups)) == (4, 4)
        with selected(game, clock, "first", owner) as career:
            career.walk(quest.npc.area)
            career.accept(MISSION)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, MISSION)), ROOM)
            later = next(npc for npc in career.scene().npcs if npc.server_id == second[0])
            career.walk(MissionArea(later.position, 0.6))
            skill = game.basic_attack_for(career.role())
            attack = career.request(USE_SKILL, (1, skill.skill_id), (2, later.server_id))
            assert not fields(attack, SHOW_DAMAGE)
            clear_group(career, 0, first)
            assert career.stage(MISSION) == missions.ACCEPTED
        with selected(game, clock, "first", owner) as career:
            with game.world.transaction() as db:
                assert game.grouped_defeat_counts(db, owner, quest) == (4, 0)
            last = clear_group(career, 1, second)
            career.acknowledge(last, 592)
            assert career.stage(MISSION) == missions.COMPLETED
            career.walk(quest.turn_in_npc.area)
            career.commit(MISSION)
            career.commit(MISSION, False)
            assert career.stage(MISSION) == missions.TURNED_IN

"""Keep the snow lotus alive through the actual native fight and report."""

from unittest.mock import patch

from acceptance_g1_timed_encounters import deadline, enter, pulse
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_OPERATE_NPC, MISSION_STATE_REQUEST

PRIOR, STEP, MISSION, SOURCE, ROOM = 2853, 2854, 2855, 298, 357


def inspect_site(career, state):
    """Send an indexed client proof using its untouched mission identifier."""
    career.request(MISSION_STATE_REQUEST, (1, STEP), (2, 0), (3, state))


def test_native_lotus_defence_needs_inspection_and_a_successful_fight(tmp_path):
    """Reject early entry and payment, survive a retry and claim a single report."""
    clock = Clock(670_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "lotus.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "LotusWatcher", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[SOURCE]
        with game.world.transaction(write=True) as db:
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 99 WHERE character_id = :role"), {"role": role})
        intro, quest = (game.missions[key] for key in (PRIOR, MISSION))
        (area,) = quest.area_prerequisite.areas
        assert (quest.npc.data_id, quest.turn_in_npc.data_id, quest.copy_scene.scene_class) == (6516, 6519, ROOM)
        with selected(game, clock, "first", role) as career:
            career.walk(intro.npc.area)
            career.accept(PRIOR)
            actor = next(npc for npc in scene.npcs if npc.data_id == intro.npc.data_id)
            career.request(MISSION_OPERATE_NPC, (1, PRIOR), (3, 3), (4, actor.server_id))
            career.commit(PRIOR)
            career.accept(MISSION, False)
            career.walk(area, require_step=True)
            inspect_site(career, missions.COMPLETED)
            with game.world.transaction() as db:
                assert not missions.area_receipts(db, role, STEP)
            inspect_site(career, missions.ACCEPTED)
            clock.value += area.seconds
            inspect_site(career, missions.COMPLETED)
            nearly = career.holdings()
        with selected(game, clock, "first", role) as career:
            enter(career, quest)
            stop = deadline(career, MISSION)
            encounter = quest.copy_scene.encounter
            assert (
                next(npc for npc in career.scene().npcs if npc.server_id == encounter.protected_actor).data_id == 6517
            )
            outcome = pulse(career, stop - encounter.seconds + 3 * encounter.pulse_seconds, result_scene=SOURCE)
            assert outcome[0][1] == 0
            assert career.stage(MISSION) == missions.ACCEPTED
            career.commit(MISSION, False)
            enter(career, quest, retry=True)
            (enemy_id,) = quest.copy_scene.defeat_targets
            enemy = next(npc for npc in career.scene().npcs if npc.server_id == enemy_id)
            assert enemy.data_id == 6518
            result = career.victory(enemy, enemy_id, game.combat_targets[(ROOM, enemy_id)].hp)
            career.acknowledge(result, SOURCE)
            assert career.stage(MISSION) == missions.COMPLETED
            assert career.holdings() == nearly
            career.walk(quest.turn_in_npc.area)
            career.commit(MISSION)
            career.commit(MISSION, False)
            assert career.stage(MISSION) == missions.TURNED_IN
            assert tuple(new - old for new, old in zip(career.holdings(), nearly, strict=True)) == (
                quest.experience,
                quest.silver,
                quest.skill_soul,
            )

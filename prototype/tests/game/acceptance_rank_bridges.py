"""Play the missing home-city report through the earlier public trial."""

from unittest.mock import patch

from acceptance_cultivation_camps import title_ids
from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, fields, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_missions import MissionArea


def start_trial(game, profession):
    """Provide one earlier receipt and a level, with no battle or rank for this role."""
    sex = next(i for i in (0, 1) if (profession, i) in game.creation_models)
    role = game.create_role(
        ACCOUNT, f"Apprentice{profession}", {2: sex, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131]
    )["id"]
    scene = game.scenes[11]
    with game.world.transaction(write=True) as db:
        db.execute(text("UPDATE global_role_stats SET level = 9 WHERE character_id = :role"), {"role": role})
        assert roles.update_role_position(db, ACCOUNT, role, scene.spawn, scene, scene.ground_profile)
        assert missions.accept(db, role, 5634, missions.TURNED_IN, None)
    return role


def test_earned_trial_unlocks_one_title_for_each_home_profession(tmp_path):
    """A fight and the earlier report remain necessary across logins and server restart."""
    profile = load_profile()
    database = tmp_path / "bridges.sqlite3"
    clock = Clock(1000)
    paid = {}
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        for profession in (9, 10, 11, 13):
            role = start_trial(game, profession)
            with selected(game, clock, role) as career:
                quest = game.missions[5639]
                career.walk(quest.npc.area)
                career.accept(5639)
                career.commit(5639, False)
                (enemy,) = (
                    npc
                    for npc in career.scene().npcs
                    if (target := game.combat_targets.get((11, npc.server_id))) and target.requires_mission == 5639
                )
                attack = game.basic_attack_for(career.role())
                career.walk(MissionArea(enemy.position, min(0.85, attack.effect.radius)))
                sequence = (attack.skill_id, *attack.followup_skill_ids)
                if len(sequence) != 3:
                    sequence = (attack.skill_id,) * 3
                for step in range(9):
                    clock.value += 2
                    packets = career.request(USE_SKILL, (1, sequence[step % 3]), (2, enemy.server_id))
                    assert any(hit[1] == enemy.server_id for hit in fields(packets, SHOW_DAMAGE))
                    if career.stage(5639) == missions.COMPLETED:
                        assert step % 3 == 2
                        break
                assert career.stage(5639) == missions.COMPLETED
                career.finish(5639)
                assert game.earned_cultivation_level(role) == 11
                career.transfer(592)
                career.walk(game.missions[2212].npc.area)
                career.accept(2212, False)
                career.finish(5635)
                assert 151 not in title_ids(career)
                career.finish(2212)
                assert title_ids(career).count(151) == 1
                paid[role] = career.holdings()
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
        for role, expected in paid.items():
            with selected(game, clock, role) as career:
                career.commit(2212, False)
                assert career.holdings() == expected
                assert title_ids(career).count(151) == 1
                assert game.earned_cultivation_level(role) == 11

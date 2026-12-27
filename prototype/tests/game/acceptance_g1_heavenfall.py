"""Earn the third-floor tower result on one charged run."""

from unittest.mock import patch

from acceptance_g1_aya_frontier import no_damage
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_heavenfall import CHALLENGE, FIGHT_RESULT, NEXT_FLOOR, NEXT_RESULT, SYNC
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE

CITY, TOWER, PRIOR, CLIMB = 6, 242, 7330, 300


def win(career, actor):
    """Defeat the floor's actual actor and read the newest tower snapshot."""
    target = career.game.combat_targets[(TOWER, actor.server_id)]
    return fields(career.victory(actor, actor.server_id, target.hp), FIGHT_RESULT)[-1]


def advance(career, floor, attempts):
    """Use the native next-floor action within the already charged attempt."""
    packets = career.request(NEXT_FLOOR, (1, floor))
    assert fields(packets, NEXT_RESULT) == [{1: 1}]
    assert fields(packets, SYNC) == [{1: floor, 2: attempts}]


def test_native_tower_requires_all_three_floors_in_one_run(tmp_path):
    """Lose an incomplete attempt, resume a paid attempt, and claim one reward."""
    clock = Clock(945_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "tower-three.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "ThirdFloor", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[CITY]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 32 WHERE character_id = :role"), {"role": role})
        quest = game.missions[CLIMB]
        lookup = {actor.server_id: actor for actor in game.scenes[TOWER].npcs}
        first, second, third = (lookup[key] for key in game.scenes[TOWER].heavenfall_bosses)
        with selected(game, clock, "first", role) as career:
            career.accept(CLIMB, False)
            assert not fields(career.request(CHALLENGE, (1, 3)), 10954)
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, CLIMB)), 10954)
            career.acknowledge(career.request(CHALLENGE, (1, 1)), TOWER)
            assert career.stage(CLIMB) == missions.ACCEPTED
            no_damage(career, third)
            assert fields(career.request(NEXT_FLOOR, (1, 2)), NEXT_RESULT) == [{1: 2}]
            assert win(career, first) == {1: 1, 2: 1, 4: 9, 6: 1}
            advance(career, 2, 9)
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
            career.commit(CLIMB, False)
            career.acknowledge(career.request(CHALLENGE, (1, 1)), TOWER)
            no_damage(career, second)
            assert win(career, first) == {1: 1, 2: 1, 4: 8, 6: 1}
            no_damage(career, second)
            advance(career, 2, 8)
            assert win(career, second) == {1: 1, 2: 1, 4: 8, 6: 2}
            assert career.stage(CLIMB) == missions.ACCEPTED
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == TOWER
            before = career.holdings()
            no_damage(career, third)
            advance(career, 3, 8)
            assert win(career, third) == {1: 1, 2: 1, 4: 8, 6: 3}
            assert career.stage(CLIMB) == missions.COMPLETED
            assert career.holdings() == before
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
            career.walk(quest.turn_in_npc.area)
            career.commit(CLIMB)
            career.commit(CLIMB, False)
            assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
                quest.experience,
                quest.silver,
                quest.skill_soul,
            )

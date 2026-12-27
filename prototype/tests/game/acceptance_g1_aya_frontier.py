"""Confirm local reconnaissance and defeat both exact frontier rosters."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST, MissionArea

SOURCE, ROOM, PRIOR, SCOUT, BATTLE = 592, 688, 2582, 2583, 2584


def confirm(career, index, target):
    """Submit the temporary action against its own native slot."""
    career.walk(target, pickup=True)
    for state in (missions.ACCEPTED, missions.COMPLETED):
        career.request(MISSION_STATE_REQUEST, (1, SCOUT), (2, index), (3, state))
        if state == missions.ACCEPTED:
            career.clock.value += target.seconds


def no_damage(career, actor):
    """A guessed wire target remains unavailable before its actual prerequisites."""
    from pwm.game.global_game import SHOW_DAMAGE, USE_SKILL

    skill = career.game.basic_attack_for(career.role())
    career.walk(MissionArea(actor.position, min(0.85, skill.effect.radius)))
    career.clock.value += skill.effect.cooldown_ms / 1000 + 0.1
    assert not fields(career.request(USE_SKILL, (1, skill.skill_id), (2, actor.server_id)), SHOW_DAMAGE)


def test_native_aya_frontier_resumes_own_groups_and_requires_manual_report(tmp_path):
    """Refuse premature damage, save independent counts and pay inside the owned room."""
    clock = Clock(915_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "aya-frontier.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "FrontierScout", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[SOURCE]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 669 WHERE character_id = :role"), {"role": role})
        quest = game.missions[BATTLE]
        public, private = quest.npc, quest.turn_in_npc
        assert (public.data_id, private.data_id, quest.defeat_scene) == (9437, 9446, ROOM)
        first, second = (
            [actor for actor in game.scenes[ROOM].npcs if actor.data_id == model] for model in (9453, 9451)
        )
        assert (len(first), len(second)) == (3, 3)
        opening, overlook = quest.area_prerequisite.areas

        with selected(game, clock, "first", role) as career:
            career.walk(public.area)
            career.accept(BATTLE)
            before = career.holdings()
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, BATTLE)), ROOM)
            assert career.scene().instance == role
            confirm(career, 1, overlook)
            no_damage(career, first[0])
            confirm(career, 0, opening)
            confirm(career, 1, overlook)
            no_damage(career, second[0])
            for actor in first:
                career.victory(actor, actor.server_id, game.combat_targets[(ROOM, actor.server_id)].hp)
            career.commit(BATTLE, False)
            assert career.stage(BATTLE) == missions.ACCEPTED
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == ROOM
            with game.world.transaction() as db:
                assert game.grouped_defeat_counts(db, role, quest) == (3, 0)
            for actor in second:
                career.victory(actor, actor.server_id, game.combat_targets[(ROOM, actor.server_id)].hp)
            assert career.stage(BATTLE) == missions.COMPLETED
            assert career.holdings() == before
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == ROOM
            career.walk(private.area)
            career.commit(BATTLE)
            career.commit(BATTLE, False)
            assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
                quest.experience,
                quest.silver,
                quest.skill_soul,
            )
            career.acknowledge(career.request(LEAVE_COPY_SCENE), SOURCE)

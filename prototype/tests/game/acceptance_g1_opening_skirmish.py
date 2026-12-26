"""Replay the private survey and opening combat through native packets."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE

CITY, ROOM, STARTER, SURVEY, FIGHT = 11, 46, 105, 2, 3


def test_native_optional_prologue_waits_for_city_and_private_walk(tmp_path):
    """Leave early, reopen the same room and defeat three distinct native wraiths."""
    clock = Clock(590_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "opening.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        roles = [
            game.create_role(account, name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])
            for account, name in (("first", "PrologueScout"), ("second", "AnotherScout"))
        ]
        assert [role["scene_class"] for role in roles] == [CITY, CITY]
        owner, peer = (role["id"] for role in roles)
        survey, fight = (game.missions[key] for key in (SURVEY, FIGHT))
        with selected(game, clock, "first", owner) as career:
            assert career.stage(STARTER) == missions.ACCEPTED
            career.walk(survey.npc.area)
            career.accept(SURVEY, False)
            starter = game.missions[STARTER]
            career.walk(starter.action)
            assert career.stage(STARTER) == missions.COMPLETED
            career.walk(starter.turn_in_npc.area)
            career.commit(STARTER)
            career.walk(survey.npc.area)
            starts = career.holdings()
            career.accept(SURVEY)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, SURVEY)), ROOM)
            assert career.scene().instance == owner
            assert career.stage(SURVEY) == missions.ACCEPTED
            assert career.stage(FIGHT) is None
            career.commit(SURVEY, False)
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
            assert career.stage(SURVEY) == missions.ACCEPTED
            assert career.holdings() == starts
            career.walk(survey.npc.area)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, SURVEY)), ROOM)
        with selected(game, clock, "first", owner) as career:
            assert career.scene().class_id == ROOM
            assert career.stage(SURVEY) == missions.ACCEPTED
            career.walk(survey.action, require_step=True)
            assert career.stage(SURVEY) == missions.TURNED_IN
            assert career.stage(FIGHT) == missions.ACCEPTED
            foes = [actor for actor in career.scene().npcs if actor.data_id == fight.loot.npc_data_id]
            assert fight.loot.npc_data_id == 15310
            assert len(foes) == 3
            skill = game.basic_attack_for(career.role())
            for index, foe in enumerate(foes, 1):
                career.victory(foe, foe.server_id, game.combat_targets[(ROOM, foe.server_id)].hp)
                assert not fields(career.request(USE_SKILL, (1, skill.skill_id), (2, foe.server_id)), SHOW_DAMAGE)
                assert career.stage(FIGHT) == (missions.TURNED_IN if index == len(foes) else missions.ACCEPTED)
            career.commit(FIGHT, False)
            paid = tuple(new - old for new, old in zip(career.holdings(), starts, strict=True))
            assert paid == tuple(
                sum(getattr(q, key) for q in (survey, fight)) for key in ("experience", "silver", "skill_soul")
            )
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
        with selected(game, clock, "second", peer) as career:
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, FIGHT)), 10954)
            assert career.stage(SURVEY) is None
            assert career.stage(FIGHT) is None

"""Tame both swords and report inside the private blade chamber."""

from unittest.mock import patch

from acceptance_g1_rabbit_spirit import hold
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea

SOURCE, FIELD, ROOM, PRIOR, SWORDS = 4, 213, 452, 4185, 4186


def test_native_private_chamber_tames_each_sword_and_reports_once(tmp_path):
    """Resume one verified sword, reject a witness and pay only on report."""
    clock = Clock(890_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "tame-swords.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "BladeTamer", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[SOURCE]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 201 WHERE character_id = :role"), {"role": role})
        quest = game.missions[SWORDS]
        first, second = quest.pickup_steps[0].targets[0].objects
        assert {first.actor_data_id, second.actor_data_id} == {6804, 6806}
        with selected(game, clock, "first", role) as career:
            career.transfer(FIELD)
            career.walk(quest.npc.area)
            career.accept(SWORDS)
            before = career.holdings()
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, SWORDS)), ROOM)
            assert career.scene().instance == role
            (witness,) = (npc for npc in career.scene().npcs if npc.data_id == 6807)
            hold(career, SWORDS, MissionArea(witness.position, 0.65), first.seconds)
            career.commit(SWORDS, False)
            hold(career, SWORDS, first.area, first.seconds)
            hold(career, SWORDS, first.area, first.seconds)
            assert career.stage(SWORDS) == missions.ACCEPTED
            assert career.holdings() == before
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == ROOM
            hold(career, SWORDS, second.area, second.seconds)
            assert career.stage(SWORDS) == missions.COMPLETED
            assert career.holdings() == before
            career.walk(quest.turn_in_npc.area)
            career.commit(SWORDS)
            career.commit(SWORDS, False)
            assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
                quest.experience,
                quest.silver,
                quest.skill_soul,
            )
            career.acknowledge(career.request(LEAVE_COPY_SCENE), FIELD)

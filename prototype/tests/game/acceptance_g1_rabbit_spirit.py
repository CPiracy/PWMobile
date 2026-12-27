"""Find the real Rabbit Spirit after investigating all three roots."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST, MissionArea

ORIGIN, FIELD, ROOM, PRIOR, ROOTS, HUNT = 6, 349, 411, 2894, 2895, 2896


def hold(career, key, area, seconds):
    """Confirm a real timed interaction at one mounted position."""
    career.walk(area, pickup=True)
    for state in (missions.ACCEPTED, missions.COMPLETED):
        career.request(MISSION_STATE_REQUEST, (1, key), (2, 0), (3, state))
        if state == missions.ACCEPTED:
            career.clock.value += seconds


def test_native_rabbit_copy_only_accepts_the_real_spirit(tmp_path):
    """Finish the three local checks, refuse both doubles and pay the true capture."""
    clock = Clock(880_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "rabbit-spirit.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "RootInvestigator", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[ORIGIN]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 119 WHERE character_id = :role"), {"role": role})
        quest = game.missions[HUNT]
        roots, capture = quest.pickup_steps
        assert (quest.npc.data_id, quest.arrival_scene, roots.pickup_mission_id) == (6689, ROOM, ROOTS)
        with selected(game, clock, "first", role) as career:
            career.transfer(FIELD)
            career.walk(quest.npc.area)
            career.accept(HUNT, False)
            before = career.holdings()
            objects = roots.targets[0].objects
            assert len(objects) == 3
            for index, obj in enumerate(objects, 1):
                hold(career, ROOTS, obj.area, obj.seconds)
                with game.world.transaction() as db:
                    assert len(missions.pickup_receipts(db, role, ROOTS)) == index
            career.walk(quest.npc.area)
            career.accept(HUNT)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, HUNT)), ROOM)
            assert career.scene().instance == role
            assert career.stage(HUNT) == missions.ACCEPTED
            decoys = [npc for npc in career.scene().npcs if npc.data_id == 6690]
            assert len(decoys) == 2
            (actual,) = capture.targets[0].objects
            assert actual.actor_data_id == 6689
            for actor in decoys:
                hold(career, HUNT, MissionArea(actor.position, 0.65), actual.seconds)
                assert career.stage(HUNT) == missions.ACCEPTED
            career.commit(HUNT, False)
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == ROOM
            assert career.stage(HUNT) == missions.ACCEPTED
            hold(career, HUNT, actual.area, actual.seconds)
            assert career.stage(HUNT) == missions.TURNED_IN
            career.commit(HUNT, False)
            assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
                quest.experience,
                quest.silver,
                quest.skill_soul,
            )
            career.acknowledge(career.request(LEAVE_COPY_SCENE), FIELD)

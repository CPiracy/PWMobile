"""Play both native ritual collections and a timed defence in Yi's own room."""

from unittest.mock import patch

from acceptance_g1_timed_encounters import deadline, enter, pulse
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_STATE_REQUEST

SOURCE, FIELD, ROOM, PRIOR, RITUAL = 6, 346, 416, 2496, 2499


def pickup(career, step, obj):
    """Complete one actual object under that client's own mission identifier."""
    career.walk(obj.area, pickup=True)
    for state in (missions.ACCEPTED, missions.COMPLETED):
        career.request(MISSION_STATE_REQUEST, (1, step.pickup_mission_id), (2, 0), (3, state))
        if state == missions.ACCEPTED:
            career.clock.value += obj.seconds


def receipt(career, step):
    """Read the exact receipt set for this native client assignment."""
    with career.game.world.transaction() as db:
        return len(missions.pickup_receipts(db, career.role_id, step.pickup_mission_id))


def test_native_yi_ritual_requires_ordered_pickups_and_survival(tmp_path):
    """Check two real collections, a failed ward attempt and one successful payment."""
    clock = Clock(880_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "yi.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "RitualEscort", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[SOURCE]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 119 WHERE character_id = :role"), {"role": role})
        quest = game.missions[RITUAL]
        first, second = quest.pickup_chain
        assert (first.pickup_mission_id, second.pickup_mission_id) == (2497, 2498)
        branches, lamps = (step.targets[0].objects for step in (first, second))
        assert (len(branches), len(lamps)) == (6, 4)
        assert (quest.npc.data_id, quest.turn_in_npc.data_id, quest.copy_scene.scene_class) == (6707, 6707, ROOM)
        with selected(game, clock, "first", role) as career:
            career.transfer(FIELD)
            career.walk(quest.npc.area)
            career.accept(RITUAL, False)
            pickup(career, second, lamps[0])
            assert receipt(career, second) == 0
            for index, branch in enumerate(branches[:3], 1):
                pickup(career, first, branch)
                assert receipt(career, first) == index
        with selected(game, clock, "first", role) as career:
            assert receipt(career, first) == 3
            pickup(career, first, branches[0])
            assert receipt(career, first) == 3
            for index, branch in enumerate(branches[3:], 4):
                pickup(career, first, branch)
                assert receipt(career, first) == index
            for index, lamp in enumerate(lamps, 1):
                pickup(career, second, lamp)
                assert receipt(career, second) == index
            before = career.holdings()
            enter(career, quest)
            stop = deadline(career, RITUAL)
            encounter = quest.copy_scene.encounter
            ward = next(npc for npc in career.scene().npcs if npc.server_id == encounter.protected_actor)
            assert ward.data_id == 6707
            outcome = pulse(career, stop - encounter.seconds + 3 * encounter.pulse_seconds, result_scene=FIELD)
            assert outcome[0][1] == 0
            assert career.stage(RITUAL) == missions.ACCEPTED
            career.commit(RITUAL, False)
            enter(career, quest, retry=True)
            for enemy_id in quest.copy_scene.defeat_targets:
                enemy = next(npc for npc in career.scene().npcs if npc.server_id == enemy_id)
                assert enemy.data_id == 6708
                career.victory(enemy, enemy_id, game.combat_targets[(ROOM, enemy_id)].hp)
            assert career.stage(RITUAL) == missions.ACCEPTED
            outcome = pulse(career, deadline(career, RITUAL), result_scene=FIELD)
            assert outcome[0][1] == 1
            assert career.stage(RITUAL) == missions.COMPLETED
            assert career.holdings() == before
            career.walk(quest.turn_in_npc.area)
            career.commit(RITUAL)
            career.commit(RITUAL, False)
            assert career.stage(RITUAL) == missions.TURNED_IN

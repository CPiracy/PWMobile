"""Find both pirate shores in order and rescue the ward in a private battle."""

from unittest.mock import patch

from acceptance_g1_rabbit_spirit import hold
from acceptance_g1_timed_encounters import deadline, enter, pulse
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_STATE_REQUEST

SOUTH, NORTH, HUB, FIELD, ROOM, PRIOR, SEARCH, RESCUE = 6, 38, 11, 213, 404, 3451, 3452, 3453


def test_native_pirate_shores_precede_rescue(tmp_path):
    """Reject the second clue first, retain the first clue and pay one real rescue."""
    clock = Clock(885_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "pirate-rescue.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "ShoreRescuer", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[NORTH]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 208 WHERE character_id = :role"), {"role": role})
        quest = game.missions[RESCUE]
        first, second = quest.area_prerequisite.areas
        with selected(game, clock, "first", role) as career:
            career.transfer(FIELD)
            career.walk(second)
            career.request(MISSION_STATE_REQUEST, (1, SEARCH), (2, 1), (3, missions.COMPLETED))
            career.accept(RESCUE, False)
            for stop in (NORTH, HUB, SOUTH, FIELD):
                career.transfer(stop)
            hold(career, SEARCH, first, first.seconds)
        with selected(game, clock, "first", role) as career:
            for stop in (SOUTH, HUB, NORTH, FIELD):
                career.transfer(stop)
            career.walk(second)
            career.accept(RESCUE, False)
            career.request(MISSION_STATE_REQUEST, (1, SEARCH), (2, 1), (3, missions.COMPLETED))
            before = career.holdings()
            enter(career, quest)
            stop = deadline(career, RESCUE)
            encounter = quest.copy_scene.encounter
            ward = next(npc for npc in career.scene().npcs if npc.server_id == encounter.protected_actor)
            assert ward.data_id == 6652
            outcome = pulse(career, stop - encounter.seconds + 4 * encounter.pulse_seconds, result_scene=FIELD)
            assert outcome[0][1] == 0
            career.commit(RESCUE, False)
            enter(career, quest, retry=True)
            (enemy_id,) = quest.copy_scene.defeat_targets
            enemy = next(npc for npc in career.scene().npcs if npc.server_id == enemy_id)
            assert enemy.data_id == 6654
            result = career.victory(enemy, enemy_id, game.combat_targets[(ROOM, enemy_id)].hp)
            career.acknowledge(result, FIELD)
            assert career.stage(RESCUE) == missions.COMPLETED
            assert career.holdings() == before
            career.walk(quest.turn_in_npc.area)
            career.commit(RESCUE)
            career.commit(RESCUE, False)

"""Exercise both verified public defeat groups on the mounted world profile."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_PARAM, MissionParam

MISSION = 2771


def test_play_both_enemy_groups_and_report_at_the_native_contact(tmp_path):
    """Use the accepted actor scopes and ordinary movement to complete both slots."""
    profile, clock = load_profile(), Clock(320_000)
    db_path = tmp_path / "grouped-defeats.sqlite3"
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, db_path, ACCOUNTS, clock=clock) as (_, game),
    ):
        owner = game.create_role("first", "TwoGroups", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        quest = game.missions[MISSION]
        scene = game.scenes[34]
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, owner, 1859, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", owner, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 38 WHERE character_id = :role"), {"role": owner})
        assert quest.npc.data_id == 8025 and quest.turn_in_npc.data_id == 8024
        assert [(group.npc_data_id, group.count) for group in quest.defeat_groups] == [(8030, 1), (8031, 1)]
        with selected(game, clock, "first", owner) as career:
            career.walk(quest.npc.area)
            career.accept(MISSION)
            for slot, ids in enumerate(game.defeat_group_actors[MISSION]):
                (actor,) = (npc for npc in career.scene().npcs if npc.server_id in ids)
                target = game.combat_targets[34, actor.server_id]
                packets = career.victory(actor, actor.server_id, target.hp)
                progress = [MissionParam.FromString(payload) for opcode, payload in packets if opcode == MISSION_PARAM]
                assert [(row.mission_id, row.target_index, row.value) for row in progress] == [(MISSION, slot, 1)]
                assert career.stage(MISSION) == (missions.ACCEPTED if slot == 0 else missions.COMPLETED)
            career.commit(MISSION, False)
            career.walk(quest.turn_in_npc.area)
            career.commit(MISSION)
            career.commit(MISSION, False)
            assert career.stage(MISSION) == missions.TURNED_IN

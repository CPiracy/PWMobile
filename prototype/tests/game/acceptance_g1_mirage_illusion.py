"""Solve the Mirage Illusion without consuming the separate crafting step."""

from unittest.mock import patch

from acceptance_g1_aya_frontier import no_damage
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST, MissionArea

CITY, ROOM, CRAFT_PRIOR, ILLUSION_PRIOR, CRAFT, ILLUSION = 4, 359, 3303, 3374, 3304, 3308


def interact(career, mission_id):
    """Submit the client's ordinary checked copy interaction."""
    return career.request(MISSION_STATE_REQUEST, (1, mission_id), (2, 0), (3, missions.COMPLETED))


def phase(career, mission_id):
    """Read the selected story's authoritative saved step."""
    with career.game.world.transaction() as db:
        return missions.current_copy_event(db, career.role_id, mission_id)


def materials(career):
    """Read only the two actual crafting quantities."""
    with career.game.world.transaction() as db:
        inventory = tuple(load_bag(db, career.role_id).values())
    return tuple(sum(row.quantity for row in inventory if row.item_id == item) for item in (1128, 1051))


def test_native_mirage_keeps_two_active_scripts_independent(tmp_path):
    """Wrong branches refuse progress, and a resumed illusion still needs its true fight."""
    clock = Clock(975_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "mirage-illusion.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        game.create_role("second", "UnrelatedPeer", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])
        role = game.create_role("first", "MirageWitness", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[CITY]
        with game.world.transaction(write=True) as db:
            for prior in (CRAFT_PRIOR, ILLUSION_PRIOR):
                assert missions.accept(db, role, prior, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 175 WHERE character_id = :role"), {"role": role})
        quest = game.missions[ILLUSION]
        pillar, mirror = quest.copy_scene.events
        boss = next(npc for npc in game.scenes[ROOM].npcs if npc.data_id == 6547)
        shadow = next(npc for npc in game.scenes[ROOM].npcs if npc.data_id == 4282)
        with selected(game, clock, "first", role) as career:
            career.walk(quest.npc.area)
            career.accept(CRAFT)
            career.accept(ILLUSION)
            assert materials(career) == (1, 0)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, CRAFT)), ROOM)
            assert career.scene().instance == role
            interact(career, ILLUSION)
            assert phase(career, CRAFT) == phase(career, ILLUSION) == 0
            assert materials(career) == (1, 0)
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
            career.walk(quest.npc.area)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, ILLUSION)), ROOM)
            interact(career, CRAFT)
            assert materials(career) == (1, 0)
            career.walk(mirror.interaction)
            interact(career, ILLUSION)
            assert phase(career, ILLUSION) == 0
            career.walk(pillar.interaction)
            interact(career, ILLUSION)
            assert phase(career, ILLUSION) == 1
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == ROOM
            assert career.scene().instance == role
            assert phase(career, ILLUSION) == 1
            career.walk(MissionArea(shadow.position, 0.6))
            interact(career, ILLUSION)
            assert phase(career, ILLUSION) == 1
            no_damage(career, boss)
            career.walk(mirror.interaction)
            interact(career, ILLUSION)
            assert phase(career, ILLUSION) == 2
            packets = career.victory(boss, boss.server_id, game.combat_targets[(ROOM, boss.server_id)].hp)
            career.acknowledge(packets, CITY)
            career.commit(ILLUSION)
            career.commit(ILLUSION, False)
            assert career.stage(CRAFT) == missions.ACCEPTED
            assert materials(career) == (1, 0)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, CRAFT)), ROOM)
            career.acknowledge(interact(career, CRAFT), CITY)
            assert materials(career) == (0, 1)
            assert career.stage(CRAFT) == missions.COMPLETED

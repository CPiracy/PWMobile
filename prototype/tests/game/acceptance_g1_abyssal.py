"""Follow Ivan's invitation and prove both Abyssal milestone defeats."""

from unittest.mock import patch

from acceptance_g1_aya_frontier import no_damage
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.db import missions, roles
from pwm.game.global_abyssal import ENTER, SYNC
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_inventory import load_bag
from pwm.protocol.catalog import command_type

CITY, ROOM, LETTER, IVAN, FIRST, LAST, KEY = 4, 3501, 2136, 2137, 2139, 2140, 2111


def keys(career):
    """Read the actual Abyssal Key quantity from the owned backpack."""
    with career.game.world.transaction() as db:
        return sum(row.quantity for row in load_bag(db, career.role_id).values() if row.item_id == KEY)


def fight(career, room, up_to, *, after=0):
    """Defeat every configured layer in sequence and verify the resulting snapshot."""
    actors = {npc.server_id: npc for npc in room.npcs}
    for floor, (target_id, event_id) in enumerate(room.abyssal_stages[after:up_to], after + 1):
        actor = actors[target_id]
        target = career.game.combat_targets[(ROOM, target_id)]
        packets = career.victory(actor, target_id, target.hp)
        (update,) = [command_type(SYNC).FromString(body) for opcode, body in packets if opcode == SYNC]
        assert update.f3 == floor
        assert (update.f4[floor - 1].f1, update.f4[floor - 1].f2) == (floor, event_id)


def test_native_abyssal_requires_earned_layer_ten_and_fifty(tmp_path):
    """Use an older letter receipt, spend a key and settle both real floor reports."""
    clock = Clock(965_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "abyssal-milestones.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "AbyssalExplorer", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene, room = (game.scenes[scene_id] for scene_id in (CITY, ROOM))
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, LETTER, missions.TURNED_IN, None)
            assert missions.accept(db, role, IVAN, missions.ACCEPTED, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 99 WHERE character_id = :role"), {"role": role})
        contact = game.missions[FIRST].turn_in_npc
        last_boss = next(npc for npc in room.npcs if npc.server_id == room.abyssal_stages[-1][0])
        with selected(game, clock, "first", role) as career:
            initial_keys = keys(career)
            assert all(opcode != 10954 for opcode, _ in career.request(ENTER, (1, 1)))
            career.walk(game.missions[IVAN].action)
            career.commit(IVAN)
            assert keys(career) == initial_keys
            assert all(opcode != 10954 for opcode, _ in career.request(ENTER, (1, 10)))
            career.acknowledge(career.request(ENTER, (1, 1)), ROOM)
            assert career.stage(FIRST) == missions.ACCEPTED
            assert keys(career) == initial_keys + 9
            no_damage(career, last_boss)
            fight(career, room, 5)
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == ROOM
            fight(career, room, 10, after=5)
            assert career.stage(FIRST) == missions.COMPLETED
            assert career.stage(LAST) is None
            next_boss = next(npc for npc in room.npcs if npc.server_id == room.abyssal_stages[10][0])
            no_damage(career, next_boss)
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
            career.walk(contact.area)
            career.commit(FIRST)
            career.commit(FIRST, False)
            assert keys(career) == initial_keys + 29
            assert all(opcode != 10954 for opcode, _ in career.request(ENTER, (1, 50)))
            career.acknowledge(career.request(ENTER, (1, 11)), ROOM)
            assert career.stage(LAST) == missions.ACCEPTED
            assert keys(career) == initial_keys + 29
            fight(career, room, 49, after=10)
            assert career.stage(LAST) == missions.ACCEPTED
            career.commit(LAST, False)
            fight(career, room, 50, after=49)
            assert career.stage(LAST) == missions.COMPLETED
            career.acknowledge(career.request(LEAVE_COPY_SCENE), CITY)
            career.walk(contact.area)
            career.commit(LAST)
            career.commit(LAST, False)

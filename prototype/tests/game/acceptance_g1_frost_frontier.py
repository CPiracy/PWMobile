"""Follow the Frostfall Hermit and face Noelle in the same private scene."""

from unittest.mock import patch

from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from sqlalchemy import text
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE, MOVE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MissionArea

SOURCE, ROOM, PRIOR, TRAIL, FIGHT = 298, 368, 3324, 3325, 3326


def count(career):
    """Read the confirmed trail legs from the active mission journal."""
    with career.game.world.transaction() as db:
        return missions.active_objective_count(db, career.role_id, TRAIL)


def move(career, point):
    """Send an actual movement request and wait for its persisted result."""
    career.client.send(MOVE, position(point))
    packets_through_heartbeat(career.client)


def advance(career, part):
    """Follow one portion of the moving guide at the declared cadence."""
    trail = career.game.missions[TRAIL].trail
    points = trail.positions
    for target in range(*part):
        origin, goal = points[target - 1], points[target]
        first = tuple(a + (b - a) * 0.11 for a, b in zip(origin, goal, strict=True))
        career.clock.value += 0.2
        move(career, first)
        career.clock.value += trail.seconds + 0.25
        move(career, goal)
        assert count(career) == target or career.stage(TRAIL) == missions.TURNED_IN


def test_native_frontier_follows_the_hermit_and_stops_noelle(tmp_path):
    """Reuse the existing visit receipt, save a route prefix and win the native fight."""
    clock = Clock(790_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "frontier.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role("first", "FrontierGuide", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        scene = game.scenes[SOURCE]
        trail_quest, fight = (game.missions[key] for key in (TRAIL, FIGHT))
        points = trail_quest.trail.positions
        with game.world.transaction(write=True) as db:
            assert missions.accept(db, role, PRIOR, missions.TURNED_IN, None)
            assert roles.update_role_position(db, "first", role, scene.spawn, scene, scene.ground_profile)
            db.execute(text("UPDATE global_role_stats SET level = 135 WHERE character_id = :role"), {"role": role})
        with selected(game, clock, "first", role) as career:
            career.walk(trail_quest.npc.area)
            starts = career.holdings()
            career.accept(TRAIL)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, TRAIL)), ROOM)
            assert career.scene().instance == role
            assert trail_quest.trail.actor_data_id == 6432
            career.commit(TRAIL, False)
            assert career.stage(FIGHT) is None
            first = (points[0][0], points[0][1], points[0][2] + 0.17)
            clock.value += 1
            move(career, first)
            assert count(career) == 0
            advance(career, (1, 6))
            assert career.stage(TRAIL) == missions.ACCEPTED
        with selected(game, clock, "first", role) as career:
            assert count(career) == 5
            first = (points[5][0], points[5][1], points[5][2] + 0.17)
            clock.value += 1
            move(career, first)
            advance(career, (6, len(points)))
            assert career.stage(TRAIL) == missions.TURNED_IN
            assert career.stage(FIGHT) == missions.ACCEPTED
            (actor,) = (npc for npc in career.scene().npcs if npc.data_id == fight.loot.npc_data_id)
            assert actor.data_id == 6575
            career.walk(MissionArea(actor.position, 0.8))
            career.victory(actor, actor.server_id, game.combat_targets[(ROOM, actor.server_id)].hp)
            assert career.stage(FIGHT) == missions.TURNED_IN
            career.commit(FIGHT, False)
            assert tuple(new - old for new, old in zip(career.holdings(), starts, strict=True)) == tuple(
                sum(getattr(q, key) for q in (trail_quest, fight)) for key in ("experience", "silver", "skill_soul")
            )
            career.acknowledge(career.request(LEAVE_COPY_SCENE), SOURCE)

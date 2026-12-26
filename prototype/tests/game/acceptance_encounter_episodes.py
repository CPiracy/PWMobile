"""Exercise the mission counters, room returns and alternate early story routes."""

from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text
from test_read_message_quest import packets_through_heartbeat

from pwm.config.base import read_profile_document
from pwm.db import missions, roles

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-encounter-episodes.toml"


def prepare_visitor(game, name, parents):
    """Provide an isolated visitor and only prior receipts outside the mounted episodes.

    Args:
        game: Runtime with the full mission catalog.
        name: Unique local role.
        parents: Earlier missions completed before this test.

    Returns:
        Newly created role ID.
    """
    role = game.create_role(ACCOUNT, name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    scene = game.scenes[6]
    with game.world.transaction(write=True) as db:
        db.execute(text("UPDATE global_role_stats SET level = 119 WHERE character_id = :role"), {"role": role})
        assert roles.update_role_position(db, ACCOUNT, role, scene.spawn, scene, scene.ground_profile)
        for key in parents:
            assert missions.accept(db, role, key, missions.TURNED_IN, None)
    return role


def open_escape(career, *, hunt):
    """Verify both the direct rescue route and the optional hunt with an individual counter."""
    career.walk(career.game.missions[582].npc.area)
    career.accept(556, False)
    career.accept(649, False)
    career.accept(582)
    career.commit(582, False)
    career.clock.value += 5
    packets_through_heartbeat(career.client)
    career.commit(582)
    if hunt:
        quest = career.game.missions[649]
        career.accept(649)
        targets = [
            actor
            for actor in career.scene().npcs
            if (target := career.game.combat_targets.get((6, actor.server_id))) and target.requires_mission == 649
        ]
        assert len(targets) == quest.loot.count == 3
        before = career.holdings()
        for index, actor in enumerate(targets, 1):
            career.victory(actor, actor.server_id, career.game.combat_targets[6, actor.server_id].hp)
            if index < len(targets):
                assert career.stage(649) == missions.ACCEPTED
                with career.game.world.transaction() as db:
                    assert missions.active_objective_count(db, career.role_id, 649) == index
        assert career.stage(649) == missions.COMPLETED
        assert career.holdings() == before
        career.finish(649)
    career.finish(556)
    career.transfer(11)
    assert career.stage(265) is None
    career.finish(591)


def test_all_mounted_encounter_episodes(tmp_path):
    """Fight every new enemy and verify that each room and payment survives a clean restart."""
    pack = read_profile_document(PACK)
    keys = [row["id"] for row in pack["episodes"]]
    profile = load_profile()
    database = tmp_path / "encounters.sqlite3"
    clock = Clock(1000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        main = prepare_visitor(game, "Searcher", [299, 2377, 2425, 2960, 2985])
        alternate = prepare_visitor(game, "Scout", [299])
        with selected(game, clock, main) as career:
            open_escape(career, hunt=True)
            for city in (11, 92, 11, 6, 34):
                if career.scene().class_id != city:
                    career.transfer(city)
                for key in keys:
                    if game.missions[key].scene_class == city and career.stage(key) is None:
                        career.finish(key)
                        assert career.scene().class_id == city
            assert all(career.stage(key) == missions.TURNED_IN for key in keys)
            paid = career.holdings()
        with selected(game, clock, alternate) as career:
            open_escape(career, hunt=False)
            assert career.stage(649) is None
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock, main) as career:
        for key in keys:
            assert career.stage(key) == missions.TURNED_IN
            career.commit(key, False)
        assert career.holdings() == paid

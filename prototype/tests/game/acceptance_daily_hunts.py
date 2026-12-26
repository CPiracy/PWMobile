"""Play every public daily hunt on a mounted world using real combat requests."""

from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.config.base import read_profile_document
from pwm.db import missions, roles
from pwm.game.global_world_time import DAY_SECONDS

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-daily-hunts.toml"


def defeat_population(career, quest, first):
    """Check that the penultimate kill is insufficient and that respawns count once."""
    key = quest.mission_id
    for index in range(quest.loot.count):
        actor_id = first + int(index >= quest.loot.count // 2)
        career.victory(*career.shared_target(actor_id, respawn=True))
        if index in (0, quest.loot.count - 2):
            assert career.stage(key) == missions.ACCEPTED
            with career.game.world.transaction() as connection:
                assert missions.active_objective_count(connection, career.role_id, key) == index + 1
        if (index + 1) % 100 == 0:
            print(f"order={key} kills={index + 1}", flush=True)


def play_contract(career, key, first):
    """Earn exactly one reward and reject a second delivery on the same game day."""
    quest = career.game.missions[key]
    assert quest.repeat_daily
    before = career.holdings()
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    if quest.requires_interaction:
        career.finish_objective(quest)
    elif quest.loot.personal_targets:
        (opponent,) = (actor for actor in career.scene().npcs if actor.server_id == first)
        target = career.game.combat_targets[quest.scene_class, first]
        career.victory(opponent, first, target.hp)
    else:
        defeat_population(career, quest, first)
    assert career.stage(key) == missions.COMPLETED
    assert career.holdings() == before
    career.walk(quest.turn_in_npc.area)
    career.commit(key)
    career.commit(key, False)
    career.accept(key, False)
    assert career.stage(key) == missions.TURNED_IN
    actual = tuple(after - previous for previous, after in zip(before, career.holdings(), strict=True))
    assert actual == (quest.experience, quest.silver, quest.skill_soul)
    print(f"daily={key} payout={actual}", flush=True)


def test_all_mounted_public_hunts(tmp_path):
    """Start at each city's spawn with a level fixture and earn every victory and report."""
    profile = load_profile()
    database = tmp_path / "hunts.sqlite3"
    clock = Clock(200000)
    pack = read_profile_document(PACK)
    keys = [site["id"] for site in pack["sites"]]
    assert len(set(keys)) == 29
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        role = game.create_role(ACCOUNT, "Ranger", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with game.world.transaction(write=True) as db:
            db.execute(text("UPDATE global_role_stats SET level = 50 WHERE character_id = :role"), {"role": role})
        for city in dict.fromkeys(game.missions[key].scene_class for key in keys):
            scene = game.scenes[city]
            with game.world.transaction(write=True) as db:
                assert roles.update_role_position(db, ACCOUNT, role, scene.spawn, scene, scene.ground_profile)
            with selected(game, clock, role) as career:
                assert career.scene().class_id == city
                for key in keys:
                    if game.missions[key].scene_class == city:
                        play_contract(career, key, pack["actor_base"] + key * 10 + 1)
                final = career.holdings()
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock, role) as career:
        assert all(career.stage(key) == missions.TURNED_IN for key in keys)
        assert career.holdings() == final
        key = keys[-1]
        career.commit(key, False)
        career.accept(key, False)
        clock.value += DAY_SECONDS
        career.accept(key)
        assert career.stage(key) == missions.ACCEPTED
        assert career.holdings() == final

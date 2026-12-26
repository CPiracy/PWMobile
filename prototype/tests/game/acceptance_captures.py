"""Play the entire public capture group with a controlled world clock."""

from pathlib import Path
from unittest.mock import patch

from acceptance_field_chapters import prepare_chapter
from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.config.base import read_profile_document
from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_STATE_REQUEST

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-captures.toml"


def play_capture(career, key):
    """Earn a report using distinct contacts and check both refusals and payout."""
    quest = career.game.missions[key]
    target = quest.pickup_prerequisite.targets[0]
    xp, silver, spirit = career.holdings()
    career.accept(key)
    career.commit(key, False)
    for count, actor in enumerate(reversed(target.objects), 1):
        career.walk(actor.area, pickup=True)
        career.request(MISSION_STATE_REQUEST, (1, key), (2, 0), (3, missions.ACCEPTED))
        career.clock.value += actor.seconds
        career.request(MISSION_STATE_REQUEST, (1, key), (2, 0), (3, missions.COMPLETED))
        with career.game.world.transaction() as connection:
            assert len(missions.pickup_receipts(connection, career.role_id, key)) == count
        if count == target.count:
            break
        assert career.stage(key) == missions.ACCEPTED
    assert career.stage(key) == missions.COMPLETED
    assert career.holdings() == (xp, silver, spirit)
    career.walk(quest.turn_in_npc.area)
    career.commit(key)
    career.commit(key, False)
    assert career.holdings() == (xp + 6, silver + 9, spirit)


def test_all_mounted_captures_and_duplicate_claims(tmp_path):
    """Seed older reports and the tested level, then play five real hunts from their contacts."""
    profile = load_profile()
    database = tmp_path / "hunts.sqlite3"
    clock = Clock(1000)
    pack = read_profile_document(PACK)
    keys = [entry["id"] for entry in pack["assignments"]]
    assert len(set(keys)) == pack["mission_count"]
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        role = prepare_chapter(game, 4, keys, keys)
        for entry in pack["assignments"]:
            key, city = entry["id"], entry["city"]
            scene = game.scenes[city]
            contact = game.missions[key].npc.area.position
            with game.world.transaction(write=True) as db:
                assert roles.update_role_position(db, ACCOUNT, role, contact, scene, scene.ground_profile)
                db.execute(
                    text("UPDATE global_role_stats SET level = :level WHERE character_id = :role"),
                    {"level": max(9, entry.get("min_level", 1)), "role": role},
                )
            with selected(game, clock, role) as career:
                assert career.scene().class_id == city
                play_capture(career, key)
                final = career.holdings()
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock, role) as career:
        assert all(career.stage(key) == missions.TURNED_IN for key in keys)
        career.commit(keys[-1], False)
        assert career.holdings() == final

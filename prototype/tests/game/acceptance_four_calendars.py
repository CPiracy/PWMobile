"""Recheck the original daily appointments on all four city routes."""

from unittest.mock import patch

from acceptance_field_chapters import prepare_chapter
from acceptance_late_progression import ACCOUNTS, Clock, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game import global_world_time

ROUTES = {
    0: (5549, 5552, 2921),
    2: (5550, 5553, 2928),
    7: (5551, 5554, *range(3100, 3107)),
    9: (5663, 5673),
}


def test_original_appointments_after_combining_quest_packs(tmp_path):
    """Keep distinct profession and choice prerequisites across seventeen daily turn-ins."""
    profile, database = load_profile(), tmp_path / "calendar.sqlite3"
    clock = Clock(20_000 * global_world_time.DAY_SECONDS)
    keys = {key for route in ROUTES.values() for key in route}
    assert len(keys) == 17
    saved = {}
    with (
        cache_route_searches(),
        global_world_time.calendar(profile[0].model.game),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
            for profession, route in ROUTES.items():
                actor = prepare_chapter(game, profession, route, keys)
                with selected(game, clock, actor) as career:
                    travel(career, 11)
                    for key in route:
                        quest = game.missions[key]
                        assert quest.wait_for_world_reset
                        career.walk(quest.npc.area)
                        if key in (2921, 2928):
                            career.accept(2928 if key == 2921 else 2921, False)
                        before = career.holdings()
                        career.accept(key)
                        boundary = global_world_time.next_world_reset(clock.value)
                        clock.value = boundary - 1
                        career.commit(key, False)
                        assert career.stage(key) == missions.ACCEPTED
                        assert career.holdings() == before
                        clock.value = boundary
                        career.commit(key)
                        career.commit(key, False)
                        career.accept(key, False)
                        earned = tuple(b - a for a, b in zip(before, career.holdings(), strict=True))
                        assert earned == (0, 2, 0), (key, earned)
                    saved[actor] = route, career.holdings()
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
            for actor, (route, paid) in saved.items():
                with selected(game, clock, actor) as career:
                    assert all(career.stage(key) == missions.TURNED_IN for key in route)
                    assert career.holdings() == paid

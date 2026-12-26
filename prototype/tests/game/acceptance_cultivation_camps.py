"""Play all mounted camp promotions on independent role histories."""

from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text

from pwm.config.base import read_profile_document
from pwm.db import missions, roles, titles

PLAN = Path(__file__).resolve().parents[2] / "config/acceptance/quest-cultivation-camps.toml"


def prepare_camp(game, camp, level):
    """Provide an ordinary level and earlier choice only, without any later battle receipts."""
    profession = 8
    sex = next(i for i in (0, 1) if (profession, i) in game.creation_models)
    role = game.create_role(ACCOUNT, f"Challenger{camp}", {2: sex, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    scene = game.scenes[11]
    with game.world.transaction(write=True) as db:
        db.execute(
            text("UPDATE global_role_stats SET level = :level WHERE character_id = :role"),
            {"role": role, "level": level},
        )
        assert roles.update_role_position(db, ACCOUNT, role, scene.spawn, scene, scene.ground_profile)
        for key in (358, 2059, 1970, 1971, 1972, 1973, 2249, 1974, 2250 + camp):
            assert missions.accept(db, role, key, missions.TURNED_IN, None)
        assert missions.accept(db, role, 2268, missions.ACCEPTED, None)
        assert missions.choose_successor(db, role, 2268, 2250 + camp, option=camp, deltas=(0,) * 6)
    return role


def title_ids(career):
    """Read the actual title ledger in grant order."""
    with career.game.world.transaction() as db:
        return [key for key, _ in titles.load_titles(db, career.role_id)]


def play_promotions(career, camp, trials):
    """Prove that a rank alone cannot substitute for the previous report or rival camp."""
    game, role = career.game, career.role_id
    reports = {quest.cultivation_trial_id: quest for quest in game.missions.values() if quest.reach_cultivation}
    own, other = trials[camp], trials[1 - camp]
    assert game.earned_cultivation_level(role) == 71 + camp
    if camp:
        career.transfer(91)
    earned = []
    for index, key in enumerate(own):
        rank = game.cultivation_ranks.trials[key]
        report = reports[key]
        career.walk(game.missions[key].npc.area)
        career.accept(report.mission_id, False)
        career.finish(key)
        assert game.earned_cultivation_level(role) == rank.level
        if index + 1 < len(own):
            career.walk(game.missions[own[index + 1]].npc.area)
            career.accept(own[index + 1], False)
        career.finish(report.mission_id)
        earned.append(report.title_id)
        assert title_ids(career) == earned
        assert career.stage(other[index]) is None
        assert career.stage(reports[other[index]].mission_id) is None
    career.transfer(11 if camp else 91)
    career.walk(game.missions[other[0]].npc.area)
    career.accept(other[0], False)
    return career.holdings(), earned, reports[own[-1]].mission_id


def test_camp_paths(tmp_path):
    """Complete each eligible challenge once on its own mutually exclusive branch."""
    profile = load_profile()
    database = tmp_path / "camps.sqlite3"
    clock = Clock(1000)
    saved = {}
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        assigned = game.cultivation_ranks.trials
        trials = [
            [key for key, rank in assigned.items() if rank.camp == camp and rank.legacy_admission] for camp in (0, 1)
        ]
        assert 0 < len(trials[0]) == len(trials[1]) <= read_profile_document(PLAN)["depth"]
        level = max(assigned[key].min_role_level for branch in trials for key in branch)
        for camp in (0, 1):
            role = prepare_camp(game, camp, level)
            with selected(game, clock, role) as career:
                saved[role] = play_promotions(career, camp, trials)
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
        for role, (holdings, earned, last) in saved.items():
            with selected(game, clock, role) as career:
                career.commit(last, False)
                assert career.holdings() == holdings
                assert title_ids(career) == earned
                assert game.earned_cultivation_level(role) == game.missions[last].reach_cultivation

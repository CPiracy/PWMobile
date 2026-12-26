"""Play two distinct branches and migrate active and paid legacy reports over TCP."""

import os
from unittest.mock import patch

from acceptance_late_progression import ACCOUNTS, Clock, selected
from acceptance_letters import prepare_recipient
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game.global_missions import MISSION_STATE_REQUEST

BRANCHES = ((5652, 5654), (5653, 5655))


def choose(career, menu, index, report):
    """Choose one option, retry the opposite answer and check the recorded result.

    Args:
        career: Connected player at the event contact.
        menu: Newly offered menu mission.
        index: Zero-based answer.
        report: Only allowed follow-up.
    """
    before = career.holdings()
    career.accept(menu)
    for answer in (index, 1 - index):
        career.request(MISSION_STATE_REQUEST, (1, menu), (2, answer), (3, missions.COMPLETED))
        assert career.stage(menu) == missions.TURNED_IN
        assert career.stage(report) == missions.ACCEPTED
        with career.game.world.transaction() as db:
            assert missions.selected_successor(db, career.role_id, menu) == report
            assert missions.selected_choice_outcome(db, career.role_id, menu) == (index, (0,) * 6)
        assert career.holdings() == before


def settle(career, key):
    """Submit an automatically selected report once and replay the turn-in.

    Args:
        career: Connected player in the event.
        key: Active report with its legacy reward.
    """
    before = career.holdings()
    assert career.stage(key) == missions.ACCEPTED
    career.finish_objective(career.game.missions[key])
    career.commit(key)
    career.commit(key, False)
    assert career.holdings() == (before[0] + 1, before[1] + 1, before[2])


def earlier_reports(old, database, clock):
    """Prepare a pending second dialogue and a paid final report on the earlier release.

    Args:
        old: Loaded server configuration without the event menus.
        database: Temporary persistent database shared across restarts.
        clock: Controlled game clock.

    Returns:
        Two role IDs and the paid role's balances.
    """
    with serve_profile(old, database, ACCOUNTS, clock=clock) as (_, game):
        active = prepare_recipient(game, "PendingOracle", 79, [5633, 5650])
        paid = prepare_recipient(game, "PaidOracle", 79, [5656])
        with selected(game, clock, active) as career:
            career.finish(5652)
            career.walk(game.missions[5653].npc.area)
            career.accept(5653)
        with selected(game, clock, paid) as career:
            career.finish(5658)
            return active, paid, career.holdings()


def test_mounted_calamity_tcp(tmp_path, monkeypatch):
    """Check source gates, both answers, shared report, replay and two historical saves."""
    new = load_profile()
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", os.environ["PWM_CALAMITY_LEGACY_PROFILE"])
    old = load_profile()
    database = tmp_path / "calamity.sqlite3"
    clock = Clock(1_810_000_000.0)
    players = []
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        active, paid, balance = earlier_reports(old, database, clock)
        with serve_profile(new, database, ACCOUNTS, clock=clock) as (_, game):
            with selected(game, clock, paid) as career:
                career.walk(game.missions[5657].npc.area)
                career.accept(5657, False)
                career.commit(5658, False)
                assert career.holdings() == balance
            with selected(game, clock, active) as career:
                settle(career, 5653)
                career.accept(5651, False)
                career.accept(5654, False)
                choose(career, 5655, 1, 5656)
                settle(career, 5656)
            for index, (report, menu) in enumerate(BRANCHES):
                role = prepare_recipient(game, ("FirstOracle", "OtherOracle")[index], 79, [5575])
                with selected(game, clock, role) as career:
                    career.walk(game.missions[5651].npc.area)
                    career.accept(5651, False)
                    career.finish(5650)
                    career.walk(game.missions[5651].npc.area)
                    before = career.holdings()
                    career.accept(5656, False)
                    choose(career, 5651, index, report)
                    settle(career, report)
                    other_report, other_menu = BRANCHES[1 - index]
                    assert career.stage(other_report) is None
                    career.accept(other_menu, False)
                    choose(career, menu, 1 - index, 5656)
                    players.append((role, before))
        with serve_profile(new, database, ACCOUNTS, clock=clock) as (_, game):
            for index, (role, before) in enumerate(players):
                with selected(game, clock, role) as career:
                    settle(career, 5656)
                    career.accept(BRANCHES[1 - index][1], False)
                    choose(career, 5657, index, 5658)
                    settle(career, 5658)
                    assert career.holdings() == (before[0] + 3, before[1] + 3, before[2])
                    assert career.stage(5703) is None

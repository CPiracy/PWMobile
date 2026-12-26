"""Play the private rank battles through their older and chapter-based admissions."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest
from acceptance_late_progression import ACCOUNT, ACCOUNTS, ROLE_ID, Clock, fields, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import missions
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_SPECIAL_OPERATE

STEPS = ((1970, 2246, 29, 31), (1971, 2247, 39, 41), (1972, 2248, 49, 51), (1973, 2249, 59, 61))


def home(career):
    """Return through the two confirmed public links from the later camp."""
    if career.scene().class_id == 34:
        career.transfer(6)
    if career.scene().class_id != 11:
        career.transfer(11)


def reach(career, level):
    """Earn exactly the next proof level and return to the rank contacts."""
    for scene, cap in ((11, 25), (6, 55), (34, 80)):
        if career.role()["level"] >= min(cap, level):
            continue
        if scene == 34 and career.scene().class_id == 11:
            career.transfer(6)
        if career.scene().class_id != scene:
            career.transfer(scene)
        career.train(min(cap, level))
    assert career.role()["level"] == level
    home(career)


def private_fight(career, mission_id):
    """Accept an early copy, win each actual battle and collect exactly one reward."""
    quest = career.game.missions[mission_id]
    copy = career.game.scenes[quest.copy_scene.scene_class]
    origin = career.scene()
    before = career.holdings()
    career.walk(quest.npc.area)
    packets = career.request(MISSION_ACCEPT, (1, mission_id))
    assert fields(packets, MISSION_ACCEPT_RESULT)[0][2] == 1
    if not quest.copy_scene.enter_on_accept:
        packets = career.request(MISSION_SPECIAL_OPERATE, (1, mission_id))
    career.acknowledge(packets, copy.class_id)
    for key in quest.copy_scene.defeat_targets:
        actor = next(actor for actor in copy.npcs if actor.server_id == key)
        packets = career.victory(actor, key, career.game.combat_targets[copy.class_id, key].hp)
    career.acknowledge(packets, origin.class_id)
    career.walk(quest.turn_in_npc.area)
    career.commit(mission_id)
    career.commit(mission_id, False)
    actual = tuple(after - start for start, after in zip(before, career.holdings(), strict=True))
    assert actual == (quest.experience, quest.silver, quest.skill_soul)
    assert career.stage(mission_id) == missions.TURNED_IN


def rank_path(career, legacy):
    """Follow a selected route and verify exact rank floors plus settlement."""
    if legacy:
        for key in (2000, 2346, 2347, 2001, 2002, 2273, 2274):
            career.finish(key)
    for key in (473, 479, 2055):
        if career.stage(key) != missions.TURNED_IN:
            career.finish(key)
    assert career.role()["level"] == 9
    reach(career, 19)
    for key in (2058, 2059, 2245):
        career.finish(key)
    earned = partial(career.game.earned_cultivation_level, career.role_id)
    assert earned() == 21
    career.walk(career.game.missions[1970].npc.area)
    career.accept(1970, False)

    if legacy:
        for key in (7329, 7330, 2111, 1970):
            private_fight(career, key)
        assert career.role()["level"] == 19
        assert earned() == 21

    for trial, report, minimum, rank in STEPS:
        reach(career, minimum - 1)
        career.walk(career.game.missions[trial].npc.area)
        if not legacy:
            career.accept(trial, False)
        career.walk(career.game.missions[report].npc.area)
        career.accept(report, False)
        assert earned() == rank - 10
        reach(career, minimum)
        if career.stage(trial) is None:
            private_fight(career, trial)
        else:
            career.walk(career.game.missions[trial].npc.area)
            before = career.holdings()
            career.accept(trial, False)
            career.commit(trial, False)
            assert career.holdings() == before
        career.finish(report)
        assert earned() == rank
        print(
            json.dumps({"legacy": legacy, "trial": trial, "report": report, "level": minimum, "rank": rank}), flush=True
        )


@pytest.mark.parametrize("legacy", [True, False], ids=["legacy", "chapter"])
def test_mounted_rank_ladder_tcp(tmp_path, legacy):
    """Resume two earned profiles, exercise both admissions, and restart without reissuing awards."""
    profile = load_profile()
    if legacy:
        source = Path(os.environ["PWM_LEVEL_NINE_START_DB"]).resolve(strict=True)
        account, role_id, ticket = ACCOUNT, ROLE_ID, ACCOUNTS[ACCOUNT]
    else:
        source = Path(os.environ["PWM_EARNED_BRANCH_DB"]).resolve(strict=True)
        branch = json.loads(Path(os.environ["PWM_EARNED_BRANCH_INPUT"]).read_text(encoding="utf-8"))["6:0"]
        account, role_id, ticket = (branch[key] for key in ("account", "role", "local_ticket"))
    database = tmp_path / "ranks.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)

    clock = Clock(datetime(2026, 12, 26, 16, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with (
            serve_profile(profile, database, {account: ticket}, clock=clock) as (_, game),
            selected(game, clock, role_id, account=account, ticket=ticket) as career,
        ):
            assert career.role()["profession"] == (4 if legacy else 6)
            assert career.stage(2111) is None
            rank_path(career, legacy)
            ending = career.role(), career.holdings()

        with (
            serve_profile(profile, database, {account: ticket}, clock=clock) as (_, game),
            selected(game, clock, role_id, account=account, ticket=ticket) as career,
        ):
            assert (career.role(), career.holdings()) == ending
            assert game.earned_cultivation_level(role_id) == 61
            for trial, report, _, _ in STEPS:
                assert (career.stage(trial), career.stage(report)) == (missions.TURNED_IN, missions.TURNED_IN)

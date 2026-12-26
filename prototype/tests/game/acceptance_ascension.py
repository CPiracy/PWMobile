"""Verify the ordinary cap, explicit ascension, and the mounted raw-stage objectives over TCP."""

import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNTS, Clock, fields, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from acceptance_veteran_reports import inventory
from attach_quest_ascension import AscensionPack

from pwm.config.base import read_profile_document
from pwm.db import missions
from pwm.game.global_game import GET_EXPERIENCE, LEAVE_COPY_SCENE, MANUAL_LEVEL_UP
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE

POLICY = Path(__file__).resolve().parents[2] / "config/acceptance/quest-ascension-levels26.toml"


def fight_at_level(career, victory):
    """Defeat the authored training opponent for the current raw level."""
    level = career.role()["level"]
    selected_targets = [
        (scene_id, server_id, target)
        for (scene_id, server_id), target in career.game.combat_targets.items()
        if target.experience_levels and target.experience_for(level)
    ]
    assert selected_targets, level
    scene_id, actor, target = selected_targets[victory % len(selected_targets)]
    travel(career, scene_id)
    previous = career.holdings()[0]
    reply = career.victory(*career.shared_target(actor, respawn=True))
    assert fields(reply, GET_EXPERIENCE) == [{1: target.experience}]
    assert career.holdings()[0] == previous + target.experience


def train_until(career, goal):
    """Earn enough raw levels without requiring an award to land on every intermediate step."""
    count = 0
    while career.role()["level"] < goal:
        fight_at_level(career, count)
        count += 1
    print(json.dumps({"goal": goal, "raw_level": career.role()["level"], "victories": count}), flush=True)


def fund_ascension(career, boundary):
    """Earn enough experience through combat while the level remains locked.

    Args:
        career: Connected character using normal combat requests.
        boundary: Current raw level before the locked crossing.

    Returns:
        The character's exact experience price.
    """
    settings = career.game.automatic_progression
    cost, _ = settings.rules[career.role()["profession"]][boundary]
    starting = career.role()["experience"]
    if starting < cost:
        career.request(MANUAL_LEVEL_UP, (1, 0))
        assert career.role()["level"] == boundary
    attempts = 0
    while career.role()["experience"] < cost:
        fight_at_level(career, attempts)
        attempts += 1
        assert career.role()["level"] == boundary
    return cost


def cross_ascension(career, phase):
    """Reject premature crossing and spend the price in one explicit request.

    Args:
        career: Connected character progressing at this boundary.
        phase: Installed phase including its final gate mission.
    """
    assert career.role()["level"] == phase.boundary
    assert career.game.role_view_attributes(career.role())[117] == phase.gate_mission
    cost = fund_ascension(career, phase.boundary)
    if career.stage(phase.gate_mission) != missions.TURNED_IN:
        career.request(MANUAL_LEVEL_UP, (1, 0))
        assert career.role()["level"] == phase.boundary
        gate = career.game.missions[phase.gate_mission]
        travel(career, gate.scene_class)
        career.finish(phase.gate_mission)
    previous = career.role()["experience"]
    career.request(MANUAL_LEVEL_UP, (1, 0))
    assert career.role()["level"] == phase.boundary + 1
    assert career.role()["experience"] == previous - cost
    career.request(MANUAL_LEVEL_UP, (1, 0))
    assert career.role()["level"] == phase.boundary + 1
    print(
        json.dumps(
            {"stage": phase.stage, "boundary": phase.boundary, "mission": phase.gate_mission, "experience_spent": cost}
        ),
        flush=True,
    )


def settle_milestone(career, key):
    """Collect a contact-free or manual report once at the configured required level."""
    quest = career.game.missions[key]
    travel(career, quest.scene_class)
    if not quest.personal_level_report:
        career.finish(key)
        return
    assert career.stage(key) == missions.COMPLETED
    career.accept(key, False)
    previous = career.holdings()
    opening = inventory(career) if quest.items else None
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    actual = tuple(after - before for before, after in zip(previous, career.holdings(), strict=True))
    assert actual == (quest.experience, quest.silver, quest.skill_soul)
    if opening is not None:
        assert inventory(career) - opening == Counter(dict(quest.items))
    print(
        json.dumps({"ascended_milestone": key, "required_raw_level": quest.reach_level, "reward": actual}), flush=True
    )


def finish_arrival(career, key):
    """Prove ownership, acknowledgement, reward and exit of a real mission room."""
    quest = career.game.missions[key]
    career.walk(quest.npc.area)
    career.accept(key)
    opening = career.holdings()
    room = career.game.scenes[quest.arrival_scene]
    reply = career.request(MISSION_SPECIAL_OPERATE, (1, key))
    (assignment,) = fields(reply, 10954)
    assert assignment[2] == career.role_id
    career.acknowledge(reply, room.class_id)
    assert career.stage(key) == missions.ACCEPTED
    career.commit(key, False)
    assert career.holdings() == opening
    career.acknowledge(career.request(LEAVE_COPY_SCENE), room.exit_to)
    assert career.stage(key) == missions.TURNED_IN
    career.commit(key, False)
    assert tuple(after - before for before, after in zip(opening, career.holdings(), strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )
    print(json.dumps({"private_arrival": key, "room": room.class_id}), flush=True)


def finish_second_bridge(career):
    """Complete public chapters and private returning arrivals before the second gate.

    Args:
        career: Connected character at the second ascension boundary.
    """
    for key in (8131, 8132):
        travel(career, career.game.missions[key].scene_class)
        career.finish(key)
    gate = career.game.missions[8146]
    travel(career, gate.scene_class)
    career.walk(gate.npc.area)
    career.accept(gate.mission_id, False)
    travel(career, 11)
    for key in (
        3391,
        3392,
        3394,
        3408,
        3418,
        3421,
        3422,
        8133,
        7707,
        7709,
        7711,
        7713,
        7715,
        8034,
        8117,
        8122,
        8135,
        8138,
    ):
        if career.stage(key) != missions.TURNED_IN:
            career.finish(key)
    if 8139 in career.game.missions and career.stage(8140) is None:
        wait = career.game.missions[8139]
        assert wait.ready_for_ascension == career.role()["level"]
        career.walk(career.game.missions[8140].npc.area)
        career.accept(8140, False)
        if career.stage(8139) == missions.ACCEPTED:
            career.commit(8139, False)
        cost = fund_ascension(career, wait.ready_for_ascension)
        travel(career, wait.scene_class)
        previous = career.role()["experience"]
        assert previous >= cost
        settle_milestone(career, 8139)
        assert career.role()["experience"] == previous
        print(json.dumps({"readiness": 8139, "cost": cost, "retained": previous}), flush=True)
    for key in (8140, 8143):
        if career.stage(key) != missions.TURNED_IN:
            career.finish(key)
    for key in (8141, 8147):
        if career.stage(key) != missions.TURNED_IN:
            finish_arrival(career, key)


def copy_progress(source, database):
    """Copy a committed TCP checkpoint while preserving the original state."""
    source = Path(source).resolve(strict=True)
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)


def test_earned_first_ascension_tcp(tmp_path):
    """Play the first real transition from the fully earned 1878 settlement."""
    profile = load_profile()
    plan = AscensionPack.model_validate(read_profile_document(POLICY))
    database = tmp_path / "ascension.sqlite3"
    copy_progress(os.environ["PWM_VETERAN_REPORTS_DB"], database)
    clock = Clock(datetime(2026, 12, 27, 16, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert career.role()["level"] == 120
            assert career.stage(plan.ordinary_report) == missions.TURNED_IN
            assert dict(game.ascension_gates) == {phase.boundary: phase.gate_mission for phase in plan.phases}
            assert sum(key in game.missions for phase in plan.phases for key in phase.milestones) == 114
            first = plan.phases[0]
            cross_ascension(career, first)
            milestone = first.milestones[0]
            assert career.stage(milestone) == missions.ACCEPTED
            career.commit(milestone, False)
            train_until(career, game.missions[milestone].reach_level)
            settle_milestone(career, milestone)
            ending = career.role(), career.holdings()
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings()) == ending
            assert career.stage(milestone) == missions.TURNED_IN
            assert game.role_view_attributes(career.role())[117] == plan.phases[1].gate_mission


def test_earned_first_phase_tcp(tmp_path):
    """Earn a mature-stage checkpoint and cross every stage-one milestone."""
    profile = load_profile()
    plan = AscensionPack.model_validate(read_profile_document(POLICY))
    database = tmp_path / "ascension.sqlite3"
    copy_progress(os.environ["PWM_ASCENSION_FIRST_DB"], database)
    clock = Clock(datetime(2026, 12, 27, 20, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
        selected(game, clock) as career,
    ):
        phase = plan.phases[0]
        assert career.stage(phase.gate_mission) == missions.TURNED_IN
        assert career.stage(phase.milestones[0]) == missions.TURNED_IN
        train_until(career, 199)
        copy_progress(database, tmp_path / "ascension-199.sqlite3")
        print(json.dumps({"saved_raw_level": career.role()["level"], "saved_clock_unix": clock.value}), flush=True)
        train_until(career, plan.phases[1].boundary)
        for key in phase.milestones[1:]:
            settle_milestone(career, key)
        assert career.role()["level"] == plan.phases[1].boundary
        assert career.stage(phase.milestones[-1]) == missions.TURNED_IN


def test_earned_final_ascensions_tcp(tmp_path):
    """Complete the later three boundaries and verify the actual last reachable level."""
    profile = load_profile()
    plan = AscensionPack.model_validate(read_profile_document(POLICY))
    database = tmp_path / "ascension.sqlite3"
    copy_progress(os.environ["PWM_ASCENSION_STAGE_ONE_DB"], database)
    clock = Clock(datetime(2026, 12, 28, 4, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            finish_second_bridge(career)
            for phase, goal in zip(plan.phases[1:], [420, 600, plan.maximum_level], strict=True):
                cross_ascension(career, phase)
                if phase.stage == 2:
                    travel(career, plan.mentor.scene_class)
                    first = game.missions[phase.milestones[0]]
                    career.walk(first.npc.area)
                    career.accept(first.mission_id)
                    career.commit(first.mission_id, False)
                train_until(career, goal)
                for key in phase.milestones:
                    settle_milestone(career, key)
                copy_progress(database, tmp_path / f"ascension-{goal}.sqlite3")
            career.request(MANUAL_LEVEL_UP, (1, 0))
            assert career.role()["level"] == plan.maximum_level
            ending = career.role(), career.holdings()
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings()) == ending
            assert all(career.stage(key) == missions.TURNED_IN for phase in plan.phases for key in phase.milestones)
            assert game.role_level_gate(career.role()) is None

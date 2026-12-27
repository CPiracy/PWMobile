"""Verify personal story passages and contact-timed interaction requests."""

import os
from dataclasses import replace
from functools import partial
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from sqlalchemy import text
from test_arrival_walk_quests import NPC, PRIVATE, REPORT_POINT, SOURCE
from test_arrival_walk_quests import arrival_scenes as arrival_scenes
from test_g2_activity_routes_tcp import accept, enter, move, report
from test_mission_movement_route import assign
from test_panda_valley_route import native_state
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions, roles
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_game import LEAVE_COPY_SCENE, MOVE, GlobalGameServer, SceneNpc
from pwm.game.global_missions import (
    MISSION_COMMIT,
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
    MissionArea,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance

PRIOR, ENTRANCE, BUBBLE, NEXT = range(7891, 7895)
SECOND_ROOM = PRIVATE + 1
NPC_ID = 610
NPC_SERVER_ID = 6100
REPORT = {"scene_class": PRIVATE, "data_id": NPC_ID, "position": REPORT_POINT, "radius": 0.22}
INTERACT = (1.25, 2.5, 0.25)


def fate_rules():
    """Model the checked public entry, copy speaker and timed private passage."""
    return [
        {"mission_id": PRIOR, "scene_class": SOURCE, "npc": NPC, "action": {"complete_on_accept": True}},
        {
            "mission_id": ENTRANCE,
            "scene_class": SOURCE,
            "npc": NPC,
            "turn_in_npc": REPORT,
            "action": {"arrival_scene": PRIVATE, "arrival_dialogue": True},
            "auto_accept_next": BUBBLE,
            "revisit_arrival": True,
        },
        {
            "mission_id": BUBBLE,
            "scene_class": PRIVATE,
            "npc": REPORT,
            "arrival_route": ENTRANCE,
            "action": {
                "position": list(INTERACT),
                "radius": 0.22,
                "interaction_seconds": 4,
                "requires_interaction": True,
                "interaction_contact_timer": True,
            },
            "turn_in_on_interaction": True,
            "enter_scene_on_turn_in": SECOND_ROOM,
            "auto_accept_next": NEXT,
            "silver": 11,
        },
        {
            "mission_id": NEXT,
            "scene_class": SECOND_ROOM,
            "npc": {"data_id": NPC_ID, "position": REPORT_POINT, "radius": 0.22},
            "arrival_route": BUBBLE,
            "turn_in_on_move": True,
            "action": {"position": REPORT_POINT, "radius": 0.2},
            "trail": {
                "mode": "follow",
                "actor_data_id": NPC_ID + 1,
                "positions": [[0.75, 2.5, 0.25], list(INTERACT), REPORT_POINT],
                "radius": 0.2,
                "seconds": 1,
                "manual_report": True,
            },
        },
    ]


def talk(case, client, mission, actor):
    """Send the actual dialogue contact command before requesting a reward."""
    client.send(MISSION_OPERATE_NPC, integer(1, mission) + integer(3, 3) + integer(4, actor))
    case.barrier(client)


def test_timed_personal_passage_requires_completed_contact_and_reenters_without_reward(arrival_scenes):
    """Require the current copy, native talk and uninterrupted dwell before changing rooms."""
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    public, original = arrival_scenes
    npc = SceneNpc(NPC_SERVER_ID, NPC_ID, tuple(REPORT_POINT), 1, 1)
    first = replace(original, npcs=(npc,))
    second = replace(first, class_id=SECOND_ROOM, exit_to=PRIVATE, exit_position=INTERACT)
    case.setUp()
    clock = Clock(2_000_000_000)
    try:
        with case.serve(
            public,
            extra_scenes=(first, second),
            quest=fate_rules(),
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (
            web,
            game,
        ):
            web.clock = clock
            case.role(game, "OtherRole")
            role = case.role(game, "FateRoute")
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.open(client, role, SOURCE, selecting=True)
                accept(sender, client, PRIOR)
                report(sender, client, PRIOR)
                accept(sender, client, ENTRANCE)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, BUBBLE))
                sender.barrier(client)
                assert game.role("local", role)["scene_class"] == SOURCE
                enter(sender, client, ENTRANCE, PRIVATE, role)
                sender.barrier(client)
                client.send(MISSION_COMMIT, integer(1, ENTRANCE))
                assert sender.reply(client, 12550) == {1: ENTRANCE, 2: 0}
                assert case.stage(game, role, ENTRANCE) == missions.ACCEPTED
                move(sender, client, REPORT_POINT)
                talk(sender, client, ENTRANCE, NPC_SERVER_ID)
                report(sender, client, ENTRANCE)
                assert case.stage(game, role, BUBBLE) == missions.ACCEPTED
                move(sender, client, INTERACT)
                native_state(sender, client, BUBBLE)
                assert case.stage(game, role, BUBBLE) == missions.ACCEPTED
                clock.value += 3
                move(sender, client, REPORT_POINT)
                move(sender, client, INTERACT)
                clock.value += 1
                native_state(sender, client, BUBBLE)
                assert game.role("local", role)["scene_class"] == PRIVATE
                clock.value += 3
                with web.transaction(write=True) as db:
                    db.execute(
                        text(f"""
                        CREATE TRIGGER reject_passage BEFORE UPDATE OF scene_class ON global_roles
                        WHEN NEW.scene_class = {SECOND_ROOM} BEGIN SELECT RAISE(ABORT, 'busy'); END
                    """)
                    )
                native_state(sender, client, BUBBLE)
                with web.transaction(write=True) as db:
                    assert missions.mission_stage(db, role, BUBBLE) == missions.ACCEPTED
                    assert missions.mission_arrival(db, role, BUBBLE) is None
                    assert missions.mission_stage(db, role, NEXT) is None
                    assert wallet_balance(db, role, SILVER_COIN, 0) == 0
                    db.execute(text("DROP TRIGGER reject_passage"))
                native_state(sender, client, BUBBLE, state=missions.ACCEPTED)
                clock.value += 4
                client.send(12040, integer(1, BUBBLE) + integer(2, 0) + integer(3, missions.COMPLETED))
                assign(sender, client, role, SECOND_ROOM, instance=role)
                sender.barrier(client)
                assert case.stage(game, role, BUBBLE) == missions.TURNED_IN
                assert case.stage(game, role, NEXT) == missions.ACCEPTED
                client.send(LEAVE_COPY_SCENE)
                assign(sender, client, role, PRIVATE, instance=role)
                enter(sender, client, NEXT, SECOND_ROOM, role)
                sender.barrier(client)
                assert case.stage(game, role, NEXT) == missions.ACCEPTED
                client.send(MISSION_COMMIT, integer(1, NEXT))
                assert sender.reply(client, 12550) == {1: NEXT, 2: 0}
                move(sender, client, (0.85, 2.5, 0.25))
                for point in (INTERACT, REPORT_POINT):
                    clock.value += 1
                    move(sender, client, point)
                assert case.stage(game, role, NEXT) == missions.COMPLETED
                report(sender, client, NEXT)
                with web.transaction() as db:
                    assert wallet_balance(db, role, SILVER_COIN, 0) == 11
    finally:
        case.doCleanups()


@pytest.fixture(scope="module")
def crane_world():
    """Load the selected release-backed story once for isolated role databases."""
    selected_profile = os.environ.get("PWM_CRANE_FATE_PROFILE")
    if selected_profile is None:
        pytest.skip("composed Crane and Fate profile was not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected_profile)
        return load_profile()


def fight(career, key):
    """Defeat only the five mission-bound actors and claim the public report."""
    quest = career.game.missions[key]
    source = career.scene().class_id
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    copy = quest.copy_scene
    assert len(copy.defeat_targets) == 5
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), copy.scene_class)
    assert career.scene().personal_copy
    career.acknowledge(career.request(LEAVE_COPY_SCENE), source)
    career.commit(key, False)
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), copy.scene_class)
    wrong = 73700001 if copy.scene_class == 736 else 73600001
    attack = career.game.basic_attack_for(career.role())
    assert not fields(career.request(USE_SKILL, (1, attack.skill_id), (2, wrong)), SHOW_DAMAGE)
    for index, enemy in enumerate(copy.defeat_targets):
        actor = next(npc for npc in career.scene().npcs if npc.server_id == enemy)
        result = career.victory(actor, enemy, career.game.combat_targets[copy.scene_class, enemy].hp)
        if index < 4:
            assert career.stage(key) == missions.ACCEPTED
            assert not fields(result, 10954)
    career.acknowledge(result, source)
    assert career.stage(key) == missions.COMPLETED
    career.walk(quest.turn_in_npc.area)
    career.commit(key)
    career.commit(key, False)


def timed_action(career, key, *, destination=None):
    """Confirm a native timed action only after the actual contact dwell."""
    quest = career.game.missions[key]
    if career.stage(key) is None:
        career.walk(quest.npc.area)
        career.accept(key)
    career.walk(quest.action, require_step=True)
    evidence = ((1, key), (2, 0), (3, missions.COMPLETED))
    assert not fields(career.request(MISSION_STATE_REQUEST, *evidence), 10954)
    assert career.stage(key) == missions.ACCEPTED
    career.clock.value += 3
    assert not fields(career.request(MISSION_STATE_REQUEST, *evidence), 10954)
    assert career.stage(key) == missions.ACCEPTED
    career.clock.value += 1
    replies = career.request(MISSION_STATE_REQUEST, *evidence)
    if destination is not None:
        career.acknowledge(replies, destination)
        assert career.scene().instance == career.role_id
    if not quest.turn_in_on_interaction:
        assert career.stage(key) == missions.COMPLETED
        career.walk(quest.turn_in_npc.area)
        career.commit(key)
    assert career.stage(key) == missions.TURNED_IN


def reach_fate(career, legacy):
    """Traverse the two ambushes and meet the stranger in the Realm of Fate."""
    if not legacy:
        career.request(MISSION_STATE_REQUEST, (1, 2165), (2, 0), (3, missions.COMPLETED))
        career.commit(2165)
        career.finish(2166)
    else:
        career.walk(career.game.missions[2169].npc.area)
        career.accept(2169, False)
    if not legacy:
        career.walk(career.game.missions[2167].npc.area)
        career.accept(2167, False)
        with career.game.world.transaction(write=True) as database:
            roles.save_stats(database, career.role_id, level=299)
    fight(career, 2167)
    if not legacy:
        career.finish(2168)
    fight(career, 2169)
    timed_action(career, 2170)
    quest = career.game.missions[2171]
    career.walk(quest.npc.area)
    career.accept(2171)
    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, 2171)), 734)
    assert career.scene().instance == career.role_id
    assert career.stage(2171) == missions.ACCEPTED
    career.commit(2171, False)
    career.finish_objective(quest)
    career.commit(2171)
    timed_action(career, 2172)


def observe_fate(career):
    """Complete two ordered observation stations before the second Fate Bubble."""
    quest = career.game.missions[2173]
    assert career.stage(2173) == missions.ACCEPTED
    career.walk(quest.observe_sequence[-1])
    career.clock.value += 6
    packets_through_heartbeat(career.client)
    assert career.stage(2173) == missions.ACCEPTED
    career.commit(2173, False)
    for station in quest.observe_sequence:
        career.walk(station)
        career.clock.value += station.seconds
        packets_through_heartbeat(career.client)
    assert career.stage(2173) == missions.COMPLETED
    career.walk(quest.turn_in_npc.area)
    career.commit(2173)


def follow_ashwing(career, start, stop):
    """Walk the checked old-city route and persist each leg behind its moving guide."""
    key = 2179
    quest = career.game.missions[key]
    trail = quest.trail
    if career.stage(key) is None:
        career.walk(quest.npc.area)
        career.accept(key)
    career.commit(key, False)
    first, following = trail.positions[start : start + 2]
    career.walk(MissionArea(first, 0.2))
    edge = tuple(a + (b - a) * 0.12 for a, b in zip(first, following, strict=True))
    career.client.send(MOVE, position(edge))
    packets_through_heartbeat(career.client)
    for index in range(start, stop):
        career.clock.value += trail.seconds + 0.2
        career.client.send(MOVE, position(trail.positions[index + 1]))
        packets_through_heartbeat(career.client)
        with career.game.world.transaction() as database:
            if index + 1 == trail.goal_count:
                assert missions.mission_stage(database, career.role_id, key) == missions.COMPLETED
            else:
                assert missions.active_objective_count(database, career.role_id, key) == index + 1


@pytest.mark.parametrize("legacy", [False, True])
def test_mounted_crane_story_runs_all_five_server_objectives(tmp_path, crane_world, legacy):
    """Fight the two private ambushes, visit the visions and reach the Old City."""
    database = tmp_path / "crane-and-fate.sqlite3"
    clock = Clock(2_000_000_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(crane_world, database, ACCOUNTS, clock=clock) as (web, game),
    ):
        attributes = {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}
        game.create_role("second", "FateWitness", attributes, [42, 131])
        role = game.create_role("first", "CraneStory", attributes, [42, 131])["id"]
        scene = game.scenes[38]
        with web.transaction(write=True) as storage:
            roles.save_stats(storage, role, level=299 if legacy else 298)
            if legacy:
                for key in (2166, 2168, 2175, 2176, 2178, 2180, 2181):
                    assert missions.accept(storage, role, key, missions.TURNED_IN, None)
            else:
                assert missions.accept(storage, role, 2952, missions.TURNED_IN, None)
                assert missions.accept(storage, role, 2165, missions.ACCEPTED, None)
            assert roles.update_role_position(storage, "first", role, scene.spawn, scene, scene.ground_profile)
        with selected(game, clock, "first", role) as career:
            reach_fate(career, legacy)
            observe_fate(career)
            timed_action(career, 2174, destination=735)
            before = career.holdings()
            if legacy:
                passage = career.game.missions[2176]
                career.walk(passage.turn_in_npc.area)
                career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, 2176)), 738)
                assert career.holdings() == before
            else:
                career.finish(2175)
                passage = career.game.missions[2176]
                career.finish_objective(passage)
                career.acknowledge(career.request(MISSION_COMMIT, (1, 2176)), 738)
            timed_action(career, 2177, destination=733)
            assert career.scene().instance == role

    with serve_profile(crane_world, database, ACCOUNTS, clock=clock) as (_, game):
        with selected(game, clock, "first", role) as career:
            assert (career.scene().class_id, career.scene().instance) == (733, role)
            if not legacy:
                career.finish(2178)
            follow_ashwing(career, 0, 12)
        with selected(game, clock, "first", role) as career:
            quest = game.missions[2179]
            follow_ashwing(career, 12, quest.trail.goal_count)
            career.walk(quest.turn_in_npc.area)
            career.commit(2179)
            assert all(career.stage(key) == missions.TURNED_IN for key in (2167, 2169, 2171, 2173, 2179))
            if not legacy:
                career.finish(2180)
                career.finish(2181)
            assert all(career.stage(key) == missions.TURNED_IN for key in (2180, 2181))
            before = career.holdings()
            career.acknowledge(career.request(LEAVE_COPY_SCENE), 738)
            career.walk(game.missions[2177].action)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, 2177)), 733)
            assert career.holdings() == before

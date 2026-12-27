"""Verify admission to a private story with mutually exclusive entrances."""

import os
from dataclasses import replace
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_arrival_walk_quests import NPC, PRIVATE, REPORT_POINT, SOURCE, SPAWN
from test_arrival_walk_quests import arrival_scenes as arrival_scenes
from test_g2_activity_routes_tcp import accept, enter, move, report
from test_gesture_trials_tcp import connect, walk
from test_mission_movement_route import assign
from test_ordered_copy_trials_tcp import create, stage

from pwm.db import errors as storage_errors
from pwm.db import missions, roles
from pwm.game.global_game import LEAVE_COPY_SCENE, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_COMMIT,
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN, wallet_balance

INTRO, FIRST, SECOND, OBSERVE, QUIZ = 4670, 4673, 4687, 4677, 4692
PRIVATE_CONTACT = {"data_id": NPC["data_id"], "position": list(REPORT_POINT), "radius": 0.3}


def story_rules():
    """Provide reciprocal entrances and local objectives scoped to their receipts."""
    return [
        {"mission_id": INTRO, "scene_class": SOURCE, "npc": NPC, "action": {"complete_on_accept": True}},
        {
            "mission_id": FIRST,
            "scene_class": SOURCE,
            "npc": NPC,
            "prerequisite_id": INTRO,
            "exclusive_arrival": SECOND,
            "auto_accept_next": OBSERVE,
            "silver": 11,
            "action": {"arrival_scene": PRIVATE},
        },
        {
            "mission_id": SECOND,
            "scene_class": SOURCE,
            "npc": NPC,
            "prerequisite_id": INTRO,
            "exclusive_arrival": FIRST,
            "revisit_arrival": True,
            "silver": 13,
            "action": {"arrival_scene": PRIVATE},
        },
        {
            "mission_id": OBSERVE,
            "scene_class": PRIVATE,
            "npc": PRIVATE_CONTACT,
            "turn_in_npc": PRIVATE_CONTACT,
            "prerequisite_id": FIRST,
            "arrival_route": FIRST,
            "action": {
                "observe_sequence": [
                    {"position": [1.25, 2.5, 0.25], "radius": 0.2, "seconds": 2},
                    {"position": list(REPORT_POINT), "radius": 0.2, "seconds": 3},
                ]
            },
        },
        {
            "mission_id": QUIZ,
            "scene_class": PRIVATE,
            "npc": PRIVATE_CONTACT,
            "prerequisite_id": SECOND,
            "arrival_route": SECOND,
            "turn_in_on_interaction": True,
            "action": {"position": list(REPORT_POINT), "radius": 0.3, "requires_interaction": True, "quiz_answer": 4},
        },
    ]


@pytest.mark.parametrize("legacy_entry", (False, True))
def test_native_private_story_selects_at_entry_and_keeps_old_payments(arrival_scenes, legacy_entry):
    """Use only the selected entry for private actions and keep an old report paid."""
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    public, room = arrival_scenes
    clock = Clock(2_000_000_000)
    case.setUp()
    try:
        with case.serve(
            public, extra_scenes=(room,), quest=story_rules(), starting_stats=fixture.LAB_STARTING_STATS
        ) as (
            web,
            game,
        ):
            web.clock = clock
            role = case.role(game, "PandaTrial")
            with web.transaction(write=True) as db:
                assert missions.accept(db, role, INTRO, missions.TURNED_IN, None)
                if legacy_entry:
                    assert missions.accept(db, role, SECOND, missions.TURNED_IN, None)
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.open(client, role, SOURCE, selecting=True)
                if legacy_entry:
                    entry, blocked = SECOND, FIRST
                    move(sender, client, (1.25, 2.5, 0.25))
                    client.send(MISSION_SPECIAL_OPERATE, integer(1, SECOND))
                    sender.barrier(client)
                    assert game.role("local", role)["scene_class"] == SOURCE
                    move(sender, client, SPAWN)
                else:
                    entry, blocked = FIRST, SECOND
                    accept(sender, client, FIRST)
                    accept(sender, client, SECOND)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, entry))
                assign(sender, client, role, PRIVATE, instance=role)
                sender.barrier(client)
                move(sender, client, REPORT_POINT)
                if legacy_entry:
                    assert case.stage(game, role, OBSERVE) is None
                    accept(sender, client, QUIZ)
                    native_state(sender, client, QUIZ, 3)
                    assert case.stage(game, role, QUIZ) == missions.ACCEPTED
                    native_state(sender, client, QUIZ, 4)
                    assert case.stage(game, role, QUIZ) == missions.TURNED_IN
                else:
                    client.send(MISSION_ACCEPT, integer(1, QUIZ))
                    assert sender.reply(client, 10482) == {2: 0}
                    assert case.stage(game, role, QUIZ) is None
                    clock.value += 5
                    sender.barrier(client)
                    assert case.stage(game, role, OBSERVE) == missions.ACCEPTED
                    for point, elapsed in (((1.25, 2.5, 0.25), 2), (REPORT_POINT, 3)):
                        move(sender, client, point)
                        clock.value += elapsed
                        game.service_actions()
                        sender.barrier(client)
                    report(sender, client, OBSERVE)
                client.send(LEAVE_COPY_SCENE)
                assign(sender, client, role, SOURCE)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, blocked))
                sender.barrier(client)
                assert game.role("local", role)["scene_class"] == SOURCE
                client.send(MISSION_COMMIT, integer(1, entry))
                assert sender.reply(client, 12550) == {1: entry, 2: 0}
                with web.transaction() as db:
                    assert missions.mission_arrival(db, role, entry) == PRIVATE
                    assert missions.mission_arrival(db, role, blocked) is None
                    assert wallet_balance(db, role, SILVER_COIN, 0) == (0 if legacy_entry else 11)
    finally:
        case.doCleanups()


@pytest.mark.parametrize("alternate_selected", (False, True))
def test_ready_report_restores_only_its_paid_arrival(arrival_scenes, alternate_selected):
    """Resume a valid report without granting a second branch or persisting a failed entry."""
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    public, room = arrival_scenes
    room = replace(room, npcs=(SceneNpc(6003, NPC["data_id"], tuple(REPORT_POINT), 1, 1),))
    rows = story_rules()
    rows[3]["action"] = {"complete_on_accept": True}
    case.setUp()
    try:
        with case.serve(public, extra_scenes=(room,), quest=rows, starting_stats=fixture.LAB_STARTING_STATS) as (
            web,
            game,
        ):
            role = case.role(game, "RetainedPandaReport")
            origin = game.role("local", role)
            with web.transaction(write=True) as db:
                assert missions.accept(db, role, FIRST, missions.TURNED_IN, None)
                assert missions.accept(db, role, OBSERVE, missions.COMPLETED, None)
                if alternate_selected:
                    assert missions.accept(db, role, SECOND, missions.TURNED_IN, None)
                    missions.record_arrival(db, role, SECOND, PRIVATE, origin, stage=missions.TURNED_IN)
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.open(client, role, SOURCE, selecting=True)
                if not alternate_selected:
                    fail_private_arrival(game, role, room)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, OBSERVE))
                if alternate_selected:
                    sender.barrier(client)
                    assert game.role("local", role)["scene_class"] == SOURCE
                else:
                    assign(sender, client, role, PRIVATE, instance=role)
                with web.transaction() as db:
                    assert missions.mission_arrival(db, role, FIRST) == (None if alternate_selected else PRIVATE)
                    assert missions.mission_arrival(db, role, SECOND) == (PRIVATE if alternate_selected else None)
                    assert missions.mission_stage(db, role, OBSERVE) == missions.COMPLETED
    finally:
        case.doCleanups()


def fail_private_arrival(game, role, room):
    """Roll back the role position and the rebuilt entrance when the report write fails."""
    original = missions.record_arrival

    def reject_report(database, role_id, mission_id, scene_class, origin, *, stage):
        """Write the paid entrance first and fail on the second receipt."""
        if mission_id == OBSERVE:
            assert missions.mission_arrival(database, role_id, FIRST) == room.class_id
            raise storage_errors.IntegrityError("Could not save report receipt")
        return original(database, role_id, mission_id, scene_class, origin, stage=stage)

    origin = game.role("local", role)
    game.persist_scene_entry(
        "local", origin, replace(room, instance=role + 1), position=room.spawn, arrival_mission_id=OBSERVE
    )
    assert game.role("local", role)["scene_class"] == SOURCE
    with game.world.transaction() as db:
        assert missions.mission_arrival(db, role, FIRST) is None
        assert missions.mission_arrival(db, role, OBSERVE) is None
    with patch("pwm.game.global_game.mission_store.record_arrival", side_effect=reject_report):
        with pytest.raises(storage_errors.Error):
            game.persist_scene_entry(
                "local", origin, replace(room, instance=role), position=room.spawn, arrival_mission_id=OBSERVE
            )
    assert game.role("local", role)["scene_class"] == SOURCE
    with game.world.transaction() as db:
        assert missions.mission_arrival(db, role, FIRST) is None
        assert missions.mission_arrival(db, role, OBSERVE) is None


@pytest.mark.parametrize("rule, field, value", [(2, "exclusive_arrival", SECOND), (3, "arrival_route", INTRO)])
def test_private_route_rejects_mismatched_declarations(rule, field, value):
    """Refuse entrance exclusions without a reciprocal private route."""
    rows = story_rules()
    rows[rule][field] = value
    with pytest.raises(ValueError, match="[Aa]rrival|[Pp]rivate"):
        parse_missions(rows)


@pytest.fixture(scope="module")
def panda_world():
    """Load the selected release-backed Panda Valley profile once."""
    selected = os.environ.get("PWM_PANDA_VALLEY_PROFILE")
    if selected is None:
        pytest.skip("composed Panda Valley profile was not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def native_state(case, client, key, option=0, state=missions.COMPLETED):
    """Send and synchronize a native interactive mission state command."""
    client.send(MISSION_STATE_REQUEST, integer(1, key) + integer(2, option) + integer(3, state))
    case.barrier(client)


def report_speech(case, client, game, role, key, *, accepted=False):
    """Accept an installed dialogue and visit its mounted recipient."""
    quest = game.missions[key]
    if not accepted:
        walk(case, game, client, role, quest.npc.area)
        accept(case, client, key)
    contact = quest.turn_in_npc
    walk(case, game, client, role, contact.area)
    scene = game.scenes[contact.scene_class]
    actor = next(
        npc for npc in scene.npcs if npc.data_id == contact.data_id and npc.position[::2] == contact.area.position[::2]
    )
    client.send(MISSION_OPERATE_NPC, integer(1, key) + integer(3, 3) + integer(4, actor.server_id))
    case.barrier(client)
    report(case, client, key)


def private_entry(case, client, game, web, role, entry, legacy):
    """Complete an actual prelude before entering or replay a previously paid transfer."""
    if not legacy:
        letter, meeting = (4671, 4672) if entry == FIRST else (4685, 4686)
        assert stage(web, role, letter) == missions.ACCEPTED
        native_state(case, client, letter)
        report(case, client, letter)
        report_speech(case, client, game, role, meeting, accepted=entry == FIRST)
        walk(case, game, client, role, game.missions[entry].npc.area)
        accept(case, client, entry)
    enter(case, client, entry, 590, role)
    case.barrier(client)
    assert stage(web, role, entry) == missions.TURNED_IN


def finish_habitat(case, client, game, web, role, clock, key, pickup):
    """Require a distinct timed bamboo object and a subsequent habitat visit."""
    quest = game.missions[key]
    objects = quest.pickup_steps[0].targets[0].objects
    assert len(objects) == 5
    for index, item in enumerate(objects, 1):
        walk(case, game, client, role, item.area)
        native_state(case, client, pickup, state=missions.ACCEPTED)
        native_state(case, client, pickup)
        with web.transaction() as db:
            assert len(missions.pickup_receipts(db, role, pickup)) == index - 1
        clock.value += item.seconds
        native_state(case, client, pickup)
        with web.transaction() as db:
            assert len(missions.pickup_receipts(db, role, pickup)) == index
    walk(case, game, client, role, quest.npc.area)
    accept(case, client, key)
    client.send(MISSION_COMMIT, integer(1, key))
    assert case.reply(client, 12550) == {1: key, 2: 0}
    walk(case, game, client, role, quest.action)
    walk(case, game, client, role, quest.turn_in_npc.area)
    report(case, client, key)


def visit_valley(case, client, game, web, role, clock, entry):
    """Walk both landmarks, confirm local client steps, and observe an ordered survey."""
    first = 4674 if entry == FIRST else 4688
    for key in (first, first + 1):
        if stage(web, role, key) is None:
            accept(case, client, key)
        walk(case, game, client, role, game.missions[key].action)
        assert stage(web, role, key) == missions.TURNED_IN
    photo, survey = first + 2, first + 3
    walk(case, game, client, role, game.missions[photo].npc.area)
    accept(case, client, photo)
    walk(case, game, client, role, game.missions[photo].action)
    native_state(case, client, photo)
    assert stage(web, role, photo) == missions.TURNED_IN
    quest = game.missions[survey]
    walk(case, game, client, role, quest.npc.area)
    accept(case, client, survey)
    first_station, last_station = quest.observe_sequence
    walk(case, game, client, role, last_station)
    clock.value += last_station.seconds
    game.service_actions()
    case.barrier(client)
    client.send(MISSION_COMMIT, integer(1, survey))
    assert case.reply(client, 12550) == {1: survey, 2: 0}
    for stop in (first_station, last_station):
        walk(case, game, client, role, stop)
        clock.value += stop.seconds
        game.service_actions()
        case.barrier(client)
    walk(case, game, client, role, quest.turn_in_npc.area)
    report(case, client, survey)
    for key in (first + 4, first + 5):
        accept(case, client, key)
        walk(case, game, client, role, game.missions[key].action)
        native_state(case, client, key, 3)
        assert stage(web, role, key) == missions.ACCEPTED
        answer = 4 if key == first + 4 else 2
        assert game.missions[key].quiz_answer == answer
        native_state(case, client, key, answer)
        assert stage(web, role, key) == missions.TURNED_IN
    finish_habitat(case, client, game, web, role, clock, first + 7, first + 6)


@pytest.mark.parametrize(("entry", "legacy"), [(4673, False), (4687, False), (4687, True)])
def test_mounted_panda_valley_uses_both_native_branches(tmp_path, panda_world, entry, legacy):
    """Complete all local stages and keep the selected branch and legacy rewards across restart."""
    database = tmp_path / "panda-valley.sqlite3"
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    blocked = SECOND if entry == FIRST else FIRST
    ending = (4683, 4682) if entry == FIRST else (4697, 4696)
    with serve_profile(panda_world, database, fixture.ACCOUNTS) as (web, game):
        web.clock = clock
        role = create(case, web, game, "MountedPanda")
        entrance = game.missions[entry].npc.area.position
        scene = game.scenes[34]
        with web.transaction(write=True) as db:
            if legacy:
                for key in (4686, SECOND, ending[1]):
                    assert missions.accept(db, role, key, missions.TURNED_IN, None)
            else:
                prior, letter = (2985, 4671) if entry == FIRST else (2425, 4685)
                assert missions.accept(db, role, prior, missions.TURNED_IN, None)
                assert missions.accept(db, role, letter, missions.ACCEPTED, None)
            assert roles.update_role_position(db, "local", role, entrance, scene, scene.ground_profile)
        with connect(case, game, web, role, 34) as client:
            if not legacy:
                assert game.missions[entry].access.min_level == 299
                with web.transaction(write=True) as db:
                    roles.save_stats(db, role, level=299)
        with connect(case, game, web, role, 34) as client:
            private_entry(case, client, game, web, role, entry, legacy)
            visit_valley(case, client, game, web, role, clock, entry)
            report_speech(case, client, game, role, ending[0])
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, 34)
            if not legacy:
                report_speech(case, client, game, role, ending[1], accepted=True)
            assert all(stage(web, role, key) == missions.TURNED_IN for key in ending)
            with web.transaction() as db:
                balance = wallet_balance(db, role, SILVER_COIN, 0)
                assert missions.mission_arrival(db, role, entry) == 590

    with serve_profile(panda_world, database, fixture.ACCOUNTS) as (web, game):
        web.clock = clock
        with connect(case, game, web, role, 34) as client:
            walk(case, game, client, role, game.missions[entry].npc.area)
            client.send(MISSION_SPECIAL_OPERATE, integer(1, blocked))
            case.barrier(client)
            assert game.role("local", role)["scene_class"] == 34
            enter(case, client, entry, 590, role)
            case.barrier(client)
            assert stage(web, role, entry) == missions.TURNED_IN
            with web.transaction() as db:
                assert wallet_balance(db, role, SILVER_COIN, 0) == balance

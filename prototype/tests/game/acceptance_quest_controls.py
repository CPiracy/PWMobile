"""Prepare three narrow quest controls and exercise them on a separate database copy."""

import os
from functools import partial
from operator import itemgetter
from pathlib import Path
from unittest.mock import patch

import pytest
import test_global_game as fixture
import tomlkit
from acceptance_ascension import copy_progress
from acceptance_calamity import choose
from acceptance_guild_commissions import GuildCareer
from acceptance_late_progression import Clock, fields, selected
from acceptance_navigation import cache_route_searches, route_to
from acceptance_profile import load_profile, serve_profile
from acceptance_temporal_portal import CAPITAL, GATE, enter, hunt, report_once
from prepare_group_visit_acceptance import relocate_paths

from pwm.db import missions, roles
from pwm.game.global_game import GET_EXPERIENCE
from pwm.game.global_missions import MISSION_STATE, MISSION_STATE_REQUEST, MissionArea

ACCOUNT = "local"
PROFESSION = 4
ORACLE, SEAL, READINESS = 5651, 4660, 8139
TRAINING_SCENE, TRAINING_ACTOR = 4, 55310211


def prepare_role(game, name, level, scene_id, parent, *, area=None, experience=0, active=None):
    """Place a disposable character at an authored approach with an earlier receipt.

    Args:
        game: Active listener for the mounted world.
        name: Role name identifying the control in the character list.
        level: Raw role level required by the control.
        scene_id: Public scene where this stage begins.
        parent: Earlier quest receipt used to stage the control.
        area: Optional destination reachable on foot from the scene spawn.
        experience: Opening raw experience balance.
        active: Optional current mission staged as accepted, before its objective.

    Returns:
        ID of the new disposable character.
    """
    role = game.create_role(ACCOUNT, name, {2: 0, 3: PROFESSION, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    scene = game.scenes[scene_id]
    target = route_to(scene, scene.spawn, area) if area is not None else ()
    point = target[-1] if target else scene.spawn
    with game.world.transaction(write=True) as db:
        roles.save_stats(db, role, level=level, experience=experience)
        assert roles.update_role_position(db, ACCOUNT, role, point, scene, scene.ground_profile)
        assert missions.accept(db, role, parent, missions.TURNED_IN, None)
        if active is not None:
            assert missions.accept(db, role, active, missions.ACCEPTED, None)
    return role


def prepare_seal(career):
    """Enter the owned room, earn its two earlier reports and stop before using the seal.

    Args:
        career: Connected control role just outside the personal room entrance.
    """
    enter(career, 4657, GATE)
    career.walk(career.game.missions[4658].action)
    report_once(career, 4658)
    hunt(career, 4659, 8)
    report_once(career, 4659)
    seal = career.game.missions[SEAL]
    career.walk(seal.npc.area)
    career.accept(SEAL)
    career.walk(seal.action, require_step=True)
    assert career.stage(SEAL) == missions.ACCEPTED


def contact_world(directory, monkeypatch):
    """Enable stationary contact only for the one approved portal in a separate world.

    Args:
        directory: Fresh operator directory for the alternative launch layer.
        monkeypatch: Limit the path selection to the current test.
    """
    world, *others = os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)
    source = Path(world).resolve()
    document = tomlkit.parse(source.read_text(encoding="utf-8-sig"))
    relocate_paths(document, source)
    (portal,) = [row for row in document["scenario"]["profiles"]["quest"] if row["mission_id"] == SEAL]
    assert portal["scene_class"] == GATE and portal["arrival_route"] == 4657
    assert portal["action"]["interaction_seconds"] == 5 and "interaction_contact_timer" not in portal["action"]
    portal["action"]["interaction_contact_timer"] = True
    destination = directory / "portal-contact.toml"
    destination.write_text(tomlkit.dumps(document), encoding="utf-8")
    monkeypatch.setenv("PWM_ACCEPTANCE_PROFILE", os.pathsep.join([str(destination), *others]))
    print(f"Portal contact layer: {destination}")


def prove_seal(career, *, contact):
    """Require five seconds from an explicit start or a new stationary contact.

    Args:
        career: Connected role restored at the unstarted seal action.
        contact: Test the optional contact clock without supplying a start frame.
    """
    assert career.scene().class_id == GATE and career.scene().instance == career.role_id
    before = career.holdings()
    finish = ((1, SEAL), (2, 0), (3, missions.COMPLETED))
    career.request(MISSION_STATE_REQUEST, *finish)
    assert career.stage(SEAL) == missions.ACCEPTED
    if contact:
        career.clock.value += 4
        career.request(MISSION_STATE_REQUEST, *finish)
        assert career.stage(SEAL) == missions.ACCEPTED
        coordinates = itemgetter("x", "y", "z")
        previous = coordinates(career.role())
        career.walk(career.game.missions[SEAL].action, require_step=True)
        assert coordinates(career.role()) != previous
    else:
        career.clock.value += 10
        career.request(MISSION_STATE_REQUEST, *finish)
        assert career.stage(SEAL) == missions.ACCEPTED
        career.request(MISSION_STATE_REQUEST, (1, SEAL), (2, 0), (3, missions.ACCEPTED))
    career.clock.value += 4
    career.request(MISSION_STATE_REQUEST, *finish)
    assert career.stage(SEAL) == missions.ACCEPTED
    career.clock.value += 1
    career.request(MISSION_STATE_REQUEST, *finish)
    assert career.stage(SEAL) == missions.TURNED_IN and career.stage(4661) == missions.ACCEPTED
    assert not fields(career.request(MISSION_STATE_REQUEST, *finish), MISSION_STATE)
    assert career.holdings() == before


def prove_readiness(career, cost):
    """Confirm a normal victory publishes readiness before any turn-in or ascension.

    Args:
        career: Restored character staged one experience point below the gate price.
        cost: Required raw experience for this character's pending ascension.
    """
    assert career.stage(READINESS) == missions.ACCEPTED
    assert career.role()["experience"] == cost - 1
    career.commit(READINESS, False)
    assert career.stage(8140) is None
    reward = career.game.combat_targets[TRAINING_SCENE, TRAINING_ACTOR].experience_for(260)
    response = career.victory(*career.shared_target(TRAINING_ACTOR))
    assert fields(response, GET_EXPERIENCE) == [{1: reward}]
    assert {1: READINESS, 2: 0, 3: missions.COMPLETED} in fields(response, MISSION_STATE)
    assert career.stage(READINESS) == missions.COMPLETED
    assert (career.role()["level"], career.role()["experience"]) == (260, cost - 1 + reward)
    career.commit(READINESS)
    assert career.stage(READINESS) == missions.TURNED_IN
    assert career.role()["experience"] == cost - 1 + reward


@pytest.mark.parametrize("contact", [False, True], ids=("explicit", "contact"))
def test_prepare_quest_controls(tmp_path, monkeypatch, contact):
    """Leave pristine controls and prove all three actions in a disposable copy.

    Args:
        tmp_path: Directory for the operator and verification databases.
        monkeypatch: Select one alternate world without changing any source files.
        contact: Prepare a copy using the portal's contact timer instead of an explicit start.
    """
    if contact:
        contact_world(tmp_path, monkeypatch)
    database = tmp_path / "quest-controls.sqlite3"
    probe = tmp_path / "quest-controls-probe.sqlite3"
    clock = Clock(1_798_379_400.0)
    serve = partial(serve_profile, load_profile(), accounts={ACCOUNT: fixture.TEST_KEY}, clock=clock)
    connect = partial(selected, clock=clock, account=ACCOUNT)
    with cache_route_searches(), patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1e9)):
        with serve(database) as (_, game):
            assert not game.recharge_catalog and game.test_recharges is None
            menu = game.missions[ORACLE]
            oracle = prepare_role(game, "CalamityReady", 79, menu.scene_class, 5650, area=menu.npc.area)
            arrival = game.missions[4657]
            seal = prepare_role(game, "PortalSealReady", 79, CAPITAL, 4656, area=arrival.npc.area)
            (actor,) = [npc for npc in game.scenes[TRAINING_SCENE].npcs if npc.server_id == TRAINING_ACTOR]
            cost, _ = game.automatic_progression.rules[PROFESSION][260]
            ready = prepare_role(
                game,
                "AscensionReady",
                260,
                TRAINING_SCENE,
                8138,
                area=MissionArea(actor.position, 0.85),
                experience=cost - 1,
                active=READINESS,
            )
            with connect(game, role_id=seal) as career:
                prepare_seal(GuildCareer(game, career.client, clock, seal, ACCOUNT))
        copy_progress(database, probe)
        clock.value += 30
        with serve(probe) as (web, game):
            with web.transaction(write=True) as db:
                roles.save_stats(db, oracle, level=78)
            with connect(game, role_id=oracle) as career:
                career.accept(ORACLE, False)
                assert career.stage(ORACLE) is None
            with web.transaction(write=True) as db:
                roles.save_stats(db, oracle, level=79)
            with connect(game, role_id=oracle) as career:
                assert career.role()["level"] == 79 and career.stage(ORACLE) is None
                choose(career, ORACLE, 0, 5652)
                assert career.stage(5653) is None
            with connect(game, role_id=seal) as career:
                prove_seal(GuildCareer(game, career.client, clock, seal, ACCOUNT), contact=contact)
            with connect(game, role_id=ready) as career:
                prove_readiness(career, cost)
    print(
        f"Quest controls account={ACCOUNT} roles={oracle}/{seal}/{ready} experience={cost - 1}/{cost} database={database}"
    )

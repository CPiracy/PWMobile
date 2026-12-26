"""Verify that authored encounter bindings keep their playable admission."""

import tomllib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import attach_quest_defeats as author
import pytest
import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer

from pwm.config.quests import Quest
from pwm.db import missions as mission_store
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_game import ENTER_SCENE_OK, Scene, SceneNpc
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    parse_missions,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT


@pytest.fixture
def author_world(monkeypatch):
    """Provide checked ground and a prior report away from the contact."""
    giver = SceneNpc(200, 30, (0.0, 0.0, 0.0), 1, 1)
    position = (4.0, 0.0, 0.0)
    source = SimpleNamespace(
        class_id=11,
        start_professions=(4,),
        npcs=(giver,),
        spawn=giver.position,
        move_speed=3.0,
        supports_public_return=True,
        require_ground_contact=True,
        ground=SimpleNamespace(resolve_entry=lambda point: point),
    )
    room = SimpleNamespace(
        class_id=188,
        exit_to=11,
        npcs=(),
        arrival_only=False,
        requires_solo_admission=False,
        personal_copy=True,
        ground=source.ground,
        exit_position=None,
    )
    monkeypatch.setattr(author, "contact_point", lambda scene, origin, npc, radius: npc.position)
    monkeypatch.setattr(author, "route_to", lambda scene, origin, area, **kwargs: [area.position])
    monkeypatch.setattr(author, "dry_step", lambda scene, start, end: True)
    monkeypatch.setattr(author, "trial_points", lambda scene, count, *, reusable: iter((position,)))
    prior = {
        "scene_class": 11,
        "mission_id": 141,
        "npc": {"position": list(giver.position), "radius": 0.8, "data_id": 30},
        "turn_in_npc": {"position": list(position), "radius": 0.8, "data_id": 31},
        "action": {"complete_on_accept": True},
    }
    return {11: source, 188: room}, prior


@pytest.mark.parametrize("private", (False, True))
def test_encounter_keeps_prior_report_and_profession(author_world, private):
    """Carry the profession and precursor through the inline schema and parser."""
    scenes, prior = author_world
    before = parse_missions([prior])
    common = {"mission_count": 1, "actor_base": 53600000}
    rule = {"opponent_hp": 20, "experience": 6, "silver": 9, "professions": [2]}
    if private:
        policy = common | {
            "slots_per_trial": 1,
            "arenas": [{"room": 188, "contact": 200}],
            "trials": [rule | {"id": 142, "room": 188, "opponents": [6289], "predecessors": [141]}],
        }
        rows, _, _ = author.build_clear_trials(policy, scenes, before)
    else:
        policy = common | {
            "slots_per_mission": 1,
            "spawn_radius": 1,
            "spawn_spacing": 1,
            "opponent_level": 1,
            "opponent_hp": 20,
            "encounters": [
                rule
                | {
                    "mission_id": 142,
                    "scene_class": 11,
                    "contact": 200,
                    "anchor": [4.0, 0.0, 0.0],
                    "opponent": 6289,
                    "count": 1,
                    "prerequisite_id": 141,
                }
            ],
        }
        rows, _, _, _ = author.build_encounters(policy, scenes, before)
    parsed = parse_missions([prior, Quest.model_validate(rows[0]).model_dump(exclude_none=True)])[142]
    assert parsed.prerequisites == (141,)
    assert parsed.access.professions == (2,)
    if private:
        assert parsed.copy_scene.allowed_professions == (2,)


def test_trial_slots_can_reuse_only_other_trial_actors(monkeypatch):
    """Keep regular actors clear while allowing isolated trial positions to repeat."""
    earlier = SceneNpc(200, 30, (2.5, 0.0, 0.0), 1, 2)
    permanent = SceneNpc(201, 31, (0.0, 0.0, 2.5), 1, 1)
    room = SimpleNamespace(
        spawn=(0.0, 0.0, 0.0),
        npcs=(earlier, permanent),
        ground=SimpleNamespace(resolve_entry=lambda point, **kwargs: point),
        ground_profile=None,
        accepts_saved_position=lambda position, profile: True,
    )
    monkeypatch.setattr(author, "route_to", lambda scene, origin, area, **kwargs: [area.position])
    assert tuple(author.trial_points(room, 2, reusable={earlier.server_id})) == (
        earlier.position,
        (-2.5, 0.0, 0.0),
    )
    assert permanent.position not in author.trial_points(room, 3)


def test_trial_allocation_preserves_the_original_positions_for_a_large_wave(monkeypatch):
    """Keep distinct ground slots for a pack of forty enemies and one leader."""
    room = SimpleNamespace(
        class_id=188,
        spawn=(0.0, 0.0, 0.0),
        npcs=(SceneNpc(202, 32, (2.5, 0.0, 2.5), 1, 1),),
        ground=SimpleNamespace(resolve_entry=lambda point, **kwargs: point),
        ground_profile=None,
        accepts_saved_position=lambda position, profile: position[0] <= 4.5,
    )
    monkeypatch.setattr(author, "route_to", lambda scene, origin, area, **kwargs: [area.position])
    original = tuple(author.trial_points(room, 12))
    wave = tuple(author.trial_points(room, 41))
    assert wave[:12] == original
    assert len(set(wave)) == 41
    assert room.npcs[0].position not in wave
    assert all(point[0] <= 4.5 for point in wave)
    assert min(author.dist(a, b) for a in wave for b in wave if a != b) >= 1


def test_workshop_followup_over_tcp(tmp_path, author_world):
    """Verify the authored workshop admission, two kills and one payout over TCP."""
    directory = Path(__file__).resolve().parents[2] / "config/acceptance"
    pack = tomllib.loads((directory / "quest-encounter-field.toml").read_text(encoding="utf-8"))
    spec = next(row for row in pack["encounters"] if row["mission_id"] == 5615)
    scenes, prior = author_world
    prior["mission_id"] = spec["prerequisite_id"]
    row = spec | {"scene_class": 11, "contact": 200, "anchor": [2.0, 0.0, 0.0]}
    rows, actors, targets, _ = author.build_encounters(
        pack | {"mission_count": 1, "encounters": [row]}, scenes, parse_missions([prior])
    )
    skill = 42001
    combat = {
        "attacks": [
            {"profession": 9, "skill_id": skill, "min_level": 1, "damage": 20, "radius": 4, "cooldown_ms": 1000}
        ],
        "targets": targets,
    }
    source = scenes[11]
    scene = Scene(11, source.spawn, npcs=(*source.npcs, *actors[11]))
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "encounter-workshop.db"
    with (
        patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
        case.serve(
            scene, quest=[prior, *rows], combat=combat, starting_stats=fixture.EARLY_CONQUEST_STARTING_STATS
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as allowed,
        case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as denied,
    ):
        clients = ((allowed, "FieldApproved", 9), (denied, "FieldDenied", 1))
        roles = []
        for client, name, profession in clients:
            case.take(client, LOGIN_RESULT)
            role = case.create(client, name, profession=profession)
            roles.append(role)
            case.read_scene(client, role)
            client.send(ENTER_SCENE_OK, integer(1, 1))
            practice.GlobalPracticeTest.replies(case, client)
        key = spec["mission_id"]
        allowed.send(MISSION_ACCEPT, integer(1, key))
        assert case.take(allowed, MISSION_ACCEPT_RESULT)[2] == 0
        practice.GlobalPracticeTest.replies(case, allowed)
        with web.transaction(write=True) as db:
            for role in roles:
                assert mission_store.accept(db, role, prior["mission_id"], mission_store.TURNED_IN, None)
            original_silver = wallet_balance(db, roles[0], SILVER_COIN, 0)
        denied.send(MISSION_ACCEPT, integer(1, key))
        assert case.take(denied, MISSION_ACCEPT_RESULT)[2] == 0
        allowed.send(MISSION_ACCEPT, integer(1, key))
        assert case.take(allowed, MISSION_ACCEPT_RESULT)[2] == 1
        practice.GlobalPracticeTest.replies(case, allowed)
        allowed.send(MISSION_COMMIT, integer(1, key))
        assert case.take(allowed, MISSION_COMMIT_RESULT)[2] == 0
        practice.GlobalPracticeTest.replies(case, allowed)
        for index, npc in enumerate(actors[11], 1):
            clock.return_value += 1_000_000_000
            allowed.send(USE_SKILL, integer(1, skill) + integer(2, npc.server_id))
            practice.GlobalPracticeTest.replies(case, allowed)
            expected = mission_store.COMPLETED if index == spec["count"] else mission_store.ACCEPTED
            with web.transaction() as db:
                assert (key, expected, index) in mission_store.snapshot(db, roles[0])
        allowed.send(MISSION_COMMIT, integer(1, key))
        assert case.take(allowed, MISSION_COMMIT_RESULT)[2] == 1
        practice.GlobalPracticeTest.replies(case, allowed)
        allowed.send(MISSION_COMMIT, integer(1, key))
        assert case.take(allowed, MISSION_COMMIT_RESULT)[2] == 0
        with web.transaction() as db:
            assert mission_store.mission_stage(db, roles[0], key) == mission_store.TURNED_IN
            assert mission_store.mission_stage(db, roles[1], key) is None
            assert wallet_balance(db, roles[0], SILVER_COIN, 0) - original_silver == spec["silver"]

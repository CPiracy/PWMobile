"""Exercise the acceptance gate replay independently from any mounted resources."""

import pytest
from acceptance_access import replay_access
from compile_quest_access import admission_witnesses, validate_witness

from pwm.config.mission_access import MissionAccess
from pwm.db import missions as mission_store


@pytest.fixture
def report():
    """Use a nontrivial gate and one deliberately held mission in a tiny report."""
    access = {"min_level": 2, "professions": [1, 3], "any_of": [2, 4], "all_of": [5], "excluded": [8]}
    gate = MissionAccess.parse(access, 10)
    tests = validate_witness(gate)
    return {
        "missions": {
            "10": {"access": access, "blocked": [], "tests": tests, "manual": True},
            "11": {"blocked": ["client_required"]},
        },
        "summary": {"missions": 2, "translated": 1, "held": 1, "synthetic_checks": tests},
    }


def test_replays_generated_boundaries_on_real_admission(report):
    """Confirm real role-scoped access, duplicate refusal and independent alternatives."""
    result = replay_access(report)
    assert result["gates"] == 1 and result["held"] == 1
    assert result["source_witnesses"] == 6
    assert result["accepted"] == 6
    assert result["denied"] == 12
    assert result["duplicate_refusals"] == 6
    assert result["missing_role_refusals"] == 1
    assert result["database_cases"] == 18


def test_witness_refactor_preserves_pure_boundaries(report):
    """The compiler keeps the original witness count and single-condition meaning."""
    gate = MissionAccess.parse(report["missions"]["10"]["access"], 10)
    rows = list(admission_witnesses(gate))
    assert [name for name, _, _ in rows] == [None, "min_level", "professions", "any_of", "all_of", "excluded"]
    assert validate_witness(gate) == len(rows)
    assert all(gate.reasons(role, stages) == (() if name is None else (name,)) for name, role, stages in rows)


@pytest.mark.parametrize(
    "problem", ["blocked_gate", "wrong_count", "wrong_summary", "invalid_key", "invalid_reference"]
)
def test_rejects_mixed_or_incomplete_witness_reports(report, problem):
    """Do not silently reduce the mass acceptance sample when the report disagrees."""
    if problem == "blocked_gate":
        report["missions"]["10"]["blocked"] = ["client_required"]
    elif problem == "wrong_count":
        report["missions"]["10"]["tests"] -= 1
    elif problem == "wrong_summary":
        report["summary"]["translated"] += 1
    elif problem == "invalid_key":
        report["missions"]["010"] = report["missions"].pop("10")
    else:
        report["missions"]["10"]["access"]["any_of"] = [8192]
    with pytest.raises(ValueError):
        replay_access(report)


def test_replay_detects_wrong_role_history(report, monkeypatch):
    """A leaked foreign prerequisite or exclusion must make the acceptance fail."""
    original = mission_store.access_stages
    monkeypatch.setattr(
        mission_store, "access_stages", lambda database, role_id, mission_ids: original(database, 2, mission_ids)
    )
    with pytest.raises(AssertionError, match="history"):
        replay_access(report)


@pytest.mark.parametrize(("level", "expected"), [(1, True), (2, False)])
def test_missing_progression_row_cannot_bypass_level_boundary(level, expected):
    """Use the production level-one fallback for a persisted role without initialized stats."""
    from acceptance_access import OWNER, initialize_roles
    from sqlalchemy import create_engine, delete

    from pwm.db.roles import Stats
    from pwm.db.transaction import transaction
    from pwm.game.global_missions import parse_mission

    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        initialize_roles(engine)
        with transaction(engine, write=True) as database:
            database.execute(delete(Stats).where(Stats.character_id == OWNER))
            mission = parse_mission(
                {
                    "scene_class": 1,
                    "mission_id": 10,
                    "prerequisite_id": None,
                    "npc": {"data_id": 1, "position": [1, 2, 3], "radius": 1},
                    "action": {"speak": True},
                    "access": {"min_level": level},
                },
                None,
            )
            assert mission.accept(database, OWNER) is expected
            assert mission_store.mission_stage(database, OWNER, 10) == (mission_store.ACCEPTED if expected else None)
    finally:
        engine.dispose()

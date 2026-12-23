"""Replay combined source and receipt conditions on disposable mission storage."""

import json
import os
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
from acceptance_access import (
    MISSING,
    OTHER,
    OWNER,
    assert_history,
    initialize_roles,
    replay_witnesses,
    seed_history,
    set_facts,
)
from compile_client_gate import current_configuration, reviewed_profile
from compile_quest_access import admission_witnesses, validate_witness
from sqlalchemy import create_engine, delete, update

from pwm.db import missions as mission_store
from pwm.db.accounts import Base
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, AreaReceipt, PickupReceipt, Progress
from pwm.db.transaction import transaction


def receipt_entries(mission):
    """Select exactly enough distinct current receipt identities for each objective."""
    if mission.area_prerequisite is not None:
        definition = mission.area_definition()
        return [(index, definition) for index in range(len(mission.area_prerequisite.areas))]
    pickup = mission.pickup_prerequisite
    return [
        (obj.object_id, pickup.definition(index, obj))
        for index, target in enumerate(pickup.targets)
        for obj in target.objects[: target.count]
    ]


def record_receipts(database, mission, role_id, step, entries):
    """Insert synthetic saved receipt fixtures through the real persistence API."""
    record = (
        mission_store.record_area_receipt
        if mission.area_prerequisite is not None
        else mission_store.record_pickup_receipt
    )
    return sum(record(database, role_id, step, key, definition) for key, definition in entries)


def admission_request(database, mission, role_id):
    """Replay the receipt checks and mission acceptance of a manual request."""
    return (
        mission.pickup_met(database, role_id)
        and mission.area_met(database, role_id)
        and mission.accept(database, role_id)
    )


def changed_operation(mission):
    """Change one mandatory contact radius while retaining every mission and step ID."""
    if mission.area_prerequisite is not None:
        area = mission.area_prerequisite
        point = replace(area.areas[0], radius=area.areas[0].radius + 1)
        return replace(mission, area_prerequisite=replace(area, areas=(point,) + area.areas[1:]))
    pickup = mission.pickup_prerequisite
    target = pickup.targets[0]
    obj = target.objects[0]
    changed = replace(obj, area=replace(obj.area, radius=obj.area.radius + 1))
    first = replace(target, objects=(changed,) + target.objects[1:])
    return replace(mission, pickup_prerequisite=replace(pickup, targets=(first,) + pickup.targets[1:]))


def replay_client_plan(plan, mission, parent):
    """Prove operation, role and history binding across real database transactions.

    Args:
        plan: Independently compiled client admission plan.
        mission: Current validated runtime mission.
        parent: Current validated runtime predecessor.

    Returns:
        Counts of exercised synthetic acceptance and denial cases. No objectives
        or rewards are executed.
    """
    candidate = reviewed_profile(plan, mission, parent)
    step = plan["receipt"]["step_id"]
    entries = receipt_entries(candidate)
    original = list(admission_witnesses(candidate.access))
    cases = list(replay_witnesses(candidate.access, original))
    _, facts, history = original[0]
    owner_history = {parent.mission_id: TURNED_IN} | history
    outcomes = Counter()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        initialize_roles(engine)
        with engine.begin() as database:
            Base.metadata.create_all(database, tables=[AreaReceipt.__table__, PickupReceipt.__table__])
        with transaction(engine, write=True) as database:
            set_facts(database, OWNER, facts)
            set_facts(database, OTHER, facts)
            seed_history(database, owner_history, owner_history)
            assert not admission_request(database, candidate, OWNER)
            outcomes["missing_receipts"] += 1
            assert record_receipts(database, candidate, OTHER, step, entries) == len(entries)
            assert not admission_request(database, candidate, OWNER)
            outcomes["foreign_receipts"] += 1
            assert not admission_request(database, candidate, MISSING)
            outcomes["missing_role"] += 1
            wrong_step = 1 if step != 1 else 2
            assert record_receipts(database, candidate, OWNER, wrong_step, entries) == len(entries)
            assert not admission_request(database, candidate, OWNER)
            outcomes["wrong_step"] += 1
            stale = [(key, definition + " changed") for key, definition in entries]
            assert record_receipts(database, candidate, OWNER, step, stale) == len(entries)
            assert not admission_request(database, candidate, OWNER)
            outcomes["wrong_definition"] += 1
            assert record_receipts(database, candidate, OWNER, step, entries[:-1]) == len(entries) - 1
            assert not admission_request(database, candidate, OWNER)
            outcomes["partial_receipts"] += 1
            assert record_receipts(database, candidate, OWNER, step, entries[-1:]) == 1
            assert record_receipts(database, candidate, OWNER, step, entries) == 0
            outcomes["duplicate_receipts"] += 1
            assert_history(database, OWNER, owner_history, "before complete receipts")
            assert_history(database, OTHER, owner_history, "foreign receipts")

        candidate = reviewed_profile(plan, mission, parent)
        changed = changed_operation(candidate)
        with pytest.raises(ValueError, match="operation differs"):
            reviewed_profile(plan, changed, parent)
        with transaction(engine, write=True) as database:
            assert candidate.pickup_met(database, OWNER) and candidate.area_met(database, OWNER)
            assert not admission_request(database, changed, OWNER)
            outcomes["changed_operation"] += 1
            database.execute(
                update(Progress)
                .where(Progress.character_id == OWNER, Progress.mission_id == parent.mission_id)
                .values(stage=COMPLETED)
            )
            assert not admission_request(database, candidate, OWNER)
            outcomes["unfinished_parent"] += 1
            database.execute(
                update(Progress)
                .where(Progress.character_id == OWNER, Progress.mission_id == parent.mission_id)
                .values(stage=TURNED_IN)
            )
            for reason, role, stages in cases:
                savepoint = database.begin_nested()
                try:
                    set_facts(database, OWNER, role)
                    database.execute(delete(Progress).where(Progress.character_id == OWNER))
                    seed_history(database, {parent.mission_id: TURNED_IN} | stages, {})
                    assert admission_request(database, candidate, OWNER) is (reason is None)
                    outcomes["source_admitted" if reason is None else reason] += 1
                finally:
                    savepoint.rollback()
            assert admission_request(database, candidate, OWNER)
            assert not admission_request(database, candidate, OWNER)
            outcomes["persisted_admitted"] += 1
            outcomes["duplicate_admission"] += 1
            assert_history(database, OWNER, owner_history | {mission.mission_id: ACCEPTED}, "after admission")
            assert_history(database, OTHER, owner_history, "foreign history unchanged")
            assert mission_store.mission_stage(database, OWNER, step) is None
            assert mission_store.mission_stage(database, OTHER, step) is None
    finally:
        engine.dispose()
    return outcomes


def replay_client_review(review, missions):
    """Replay every combined candidate and reject mismatched report coverage."""
    outcomes = Counter()
    rows = review["missions"]
    if any(("plan" in row) == bool(row.get("blocked")) for row in rows.values()):
        raise ValueError("Unaccounted combined admission review record")
    plans = {int(key): row["plan"] for key, row in rows.items() if "plan" in row}
    expected = {"requested": len(rows), "held": len(rows) - len(plans), "combined_candidates": len(plans)}
    if not plans or any(review["summary"].get(field) != count for field, count in expected.items()):
        raise ValueError("Invalid combined admission review count")
    source_witnesses = 0
    for key, plan in sorted(plans.items()):
        mission = missions[key]
        parent = missions[plan["receipt"]["parent_id"]]
        gate = reviewed_profile(plan, mission, parent).access
        witnesses = validate_witness(gate)
        if plan["server_witnesses"] != witnesses:
            raise ValueError(f"Incorrect server witness count for mission {key}")
        source_witnesses += witnesses
        outcomes.update(replay_client_plan(plan, mission, parent))
    if review["summary"]["server_witnesses"] != source_witnesses:
        raise ValueError("Combined admission review witness count differs")
    return {"plans": len(plans), "source_witnesses": source_witnesses, "outcomes": dict(outcomes)}


def test_client_gate_review_replayed():
    """Run a saved offline review with its unchanged runtime profiles on request."""
    source = os.environ.get("PWM_ACCEPTANCE_CLIENT_GATE")
    profiles = os.environ.get("PWM_ACCEPTANCE_CLIENT_PROFILES")
    if source is None or profiles is None:
        pytest.skip("Set PWM_ACCEPTANCE_CLIENT_GATE and PWM_ACCEPTANCE_CLIENT_PROFILES")
    filenames = [Path(path) for path in Path(profiles).read_text().strip().split(os.pathsep)]
    missions, _ = current_configuration(filenames)
    result = replay_client_review(json.loads(Path(source).read_text()), missions)
    print(json.dumps(result, sort_keys=True))

"""Replay generated admission conditions against disposable real mission storage."""

import json
import os
import time
from collections import Counter
from pathlib import Path

import pytest
from compile_quest_access import admission_witnesses, validate_witness
from sqlalchemy import create_engine, insert, update

from pwm.config.mission_access import MissionAccess
from pwm.db import missions as mission_store
from pwm.db.accounts import Base, Character
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, Progress
from pwm.db.roles import Role, Stats
from pwm.db.transaction import transaction
from pwm.game.global_missions import MAX_MISSION_ID, parse_mission

OWNER, OTHER, MISSING = 1, 2, 3


def checked_gates(report):
    """Validate complete coverage and every translated gate's original witness count.

    Args:
        report: Numeric offline admission-checks document with all held and translated IDs.

    Returns:
        Parsed gate rows and the exact number of held source records.

    Raises:
        ValueError: A selector, gate or summary does not match the saved evidence.
    """
    if (
        not isinstance(report, dict)
        or not isinstance(report.get("missions"), dict)
        or not isinstance(report.get("summary"), dict)
    ):
        raise ValueError("Invalid admission-checks document")
    rows = report["missions"]
    if any(
        not isinstance(key, str) or not key.isdecimal() or str(int(key)) != key or not 1 <= int(key) <= MAX_MISSION_ID
        for key in rows
    ):
        raise ValueError("Invalid admission-checks mission selector")
    result = []
    held = 0
    for raw, record in sorted(rows.items(), key=lambda item: int(item[0])):
        key = int(raw)
        if not isinstance(record, dict) or not isinstance(record.get("blocked"), list):
            raise ValueError(f"Invalid admission-checks record {key}")
        if "access" not in record:
            if not record["blocked"]:
                raise ValueError(f"Unaccounted admission-checks mission {key}")
            held += 1
            continue
        if record["blocked"]:
            raise ValueError(f"Translated gate is also blocked for mission {key}")
        gate = MissionAccess.parse(record["access"], key)
        if gate is None or any(reference > MAX_MISSION_ID for reference in gate.mission_ids):
            raise ValueError(f"Invalid translated gate references for mission {key}")
        count = validate_witness(gate)
        if type(record.get("tests")) is not int or count != record["tests"]:
            raise ValueError(f"Witness count differs for mission {key}")
        result.append((key, record["access"], gate, count))
    expected = {
        "missions": len(rows),
        "translated": len(result),
        "held": held,
        "synthetic_checks": sum(count for _, _, _, count in result),
    }
    if any(
        type(report["summary"].get(name)) is not int or report["summary"][name] != value
        for name, value in expected.items()
    ):
        raise ValueError("Admission-checks summary differs from its records")
    if not result:
        raise ValueError("No translated admission gates to replay")
    return result, held


def replay_witnesses(gate, original):
    """Extend compiler witnesses over independent professions and real database stages."""
    yield from original
    _, role, history = original[0]
    if gate.min_level < 2**31 - 1:
        yield None, role | {"level": gate.min_level + 1}, history
    for profession in gate.professions[1:]:
        yield None, role | {"profession": profession}, history
    for alternative in gate.any_of[1:]:
        yield (
            None,
            role,
            {key: stage for key, stage in history.items() if key != gate.any_of[0]} | {alternative: TURNED_IN},
        )
    for reason, current, stages in original[1:]:
        if reason in ("any_of", "all_of", "excluded"):
            changed = {key for key, stage in stages.items() if history.get(key) != stage}
            yield reason, current, stages | dict.fromkeys(changed, ACCEPTED)
            if reason == "excluded":
                yield reason, current, stages | dict.fromkeys(changed, TURNED_IN)
            else:
                yield reason, current, {key: stage for key, stage in stages.items() if key not in changed}


def initialize_roles(engine):
    """Create only the real storage tables needed for two synthetic characters."""
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        Base.metadata.create_all(
            connection, tables=[Character.__table__, Role.__table__, Stats.__table__, Progress.__table__]
        )
        connection.execute(
            insert(Character),
            [
                {"id": key, "name": name, "name_key": name, "account_id": name}
                for key, name in ((OWNER, "gate-owner"), (OTHER, "gate-other"))
            ],
        )
        connection.execute(
            insert(Role),
            [
                {
                    "character_id": key,
                    "sex": 0,
                    "profession": 0,
                    "hair": 0,
                    "face": 0,
                    "body": 0,
                    "x": 1.0,
                    "y": 1.0,
                    "z": 1.0,
                }
                for key in (OWNER, OTHER)
            ],
        )
        connection.execute(
            insert(Stats),
            [
                {
                    "character_id": key,
                    "level": 1,
                    "hp": 1,
                    "max_hp": 1,
                    "mp": 0,
                    "max_mp": 0,
                    "experience": 0,
                    "strength": 0,
                    "dexterity": 0,
                    "vitality": 0,
                    "magic": 0,
                }
                for key in (OWNER, OTHER)
            ],
        )


def set_facts(database, role_id, facts):
    """Set only the stored profession and level used by admission predicates."""
    database.execute(update(Role).where(Role.character_id == role_id).values(profession=facts["profession"]))
    database.execute(update(Stats).where(Stats.character_id == role_id).values(level=facts["level"]))


def seed_history(database, owner, other):
    """Insert synthetic history fixtures without simulating objectives, payments or rewards."""
    rows = [
        {"character_id": role_id, "mission_id": key, "stage": stage}
        for role_id, stages in ((OWNER, owner), (OTHER, other))
        for key, stage in stages.items()
    ]
    if rows:
        database.execute(insert(Progress), rows)


def assert_history(database, role_id, expected, label):
    """Check every stored record and confirm no objective progress was manufactured."""
    found = {key: (stage, count) for key, stage, count in mission_store.snapshot(database, role_id)}
    assert found == {key: (stage, 0) for key, stage in expected.items()}, f"Changed role history: {label}"


def replay_case(database, mission, reason, role, history, positive, unrelated, *, foreign_exclusion=ACCEPTED):
    """Exercise one real admission transaction with an opposing character history."""
    gate = mission.access
    owner = history | {unrelated: COMPLETED}
    other = dict.fromkeys((*gate.any_of, *gate.all_of), TURNED_IN) | {
        mission.mission_id: TURNED_IN,
        unrelated: ACCEPTED,
    }
    if reason is None:
        other.update(dict.fromkeys(gate.excluded, foreign_exclusion))
    label = f"mission {mission.mission_id}, condition {reason or 'admitted'}"
    expected = () if reason is None else (reason,)
    assert gate.reasons(role, history) == expected, f"Invalid replay witness: {label}"
    savepoint = database.begin_nested()
    try:
        if role != positive:
            set_facts(database, OWNER, role)
        seed_history(database, owner, other)
        references = set(gate.mission_ids)
        for role_id, stages in ((OWNER, owner), (OTHER, other)):
            scoped = {key: stage for key, stage in stages.items() if key in references}
            assert mission_store.access_stages(database, role_id, gate.mission_ids) == scoped, (
                f"Incorrect scoped history: {label}"
            )
        accepted = mission.accept(database, OWNER)
        assert accepted is (reason is None), f"Incorrect admission: {label}"
        if accepted:
            owner[mission.mission_id] = ACCEPTED
            assert not mission.accept(database, OWNER), f"Duplicate admission: {label}"
        assert_history(database, OWNER, owner, label)
        assert_history(database, OTHER, other, label)
        return accepted
    finally:
        savepoint.rollback()


def replay_missing_role(database, mission, history):
    """Refuse a nonexistent character even when another role satisfies every condition."""
    savepoint = database.begin_nested()
    try:
        seed_history(database, history, history)
        assert not mission.accept(database, MISSING), f"Missing role accepted mission {mission.mission_id}"
        assert mission_store.access_stages(database, MISSING, mission.access.mission_ids) == {}
        assert_history(database, MISSING, {}, f"missing role, mission {mission.mission_id}")
        assert_history(database, OWNER, history, f"owner after missing role, mission {mission.mission_id}")
        assert_history(database, OTHER, history, f"other after missing role, mission {mission.mission_id}")
    finally:
        savepoint.rollback()


def replay_access(report):
    """Replay every translated gate against real in-memory SQLite mission storage.

    Args:
        report: A generated admission-checks document, including all held source rows.

    Returns:
        Independent case counts for admission, denial, ownership and repeats.

    Raises:
        AssertionError: Actual mission storage disagrees with a synthetic witness.
        ValueError: Source gate evidence is incomplete or internally inconsistent.
    """
    gates, held = checked_gates(report)
    outcomes = Counter()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        initialize_roles(engine)
        with transaction(engine, write=True) as database:
            for key, access, gate, _ in gates:
                mission = parse_mission(
                    {
                        "scene_class": 1,
                        "mission_id": key,
                        "prerequisite_id": None,
                        "npc": {"data_id": 1, "position": [1, 2, 3], "radius": 1},
                        "action": {"speak": True},
                        "access": access,
                    },
                    None,
                )
                assert mission.access == gate, f"Parsed mission access differs for mission {key}"
                original = list(admission_witnesses(gate))
                _, positive, history = original[0]
                set_facts(database, OWNER, positive)
                set_facts(database, OTHER, positive)
                unrelated = next(
                    candidate for candidate in range(1, 8192) if candidate != key and candidate not in gate.mission_ids
                )
                for reason, role, stages in replay_witnesses(gate, original):
                    accepted = replay_case(database, mission, reason, role, stages, positive, unrelated)
                    outcomes["admitted" if accepted else reason] += 1
                if gate.excluded:
                    for foreign_stage in (COMPLETED, TURNED_IN):
                        replay_case(
                            database,
                            mission,
                            None,
                            positive,
                            history,
                            positive,
                            unrelated,
                            foreign_exclusion=foreign_stage,
                        )
                        outcomes["admitted"] += 1
                replay_missing_role(database, mission, history)
                outcomes["role"] += 1
    finally:
        engine.dispose()
    accepted = outcomes["admitted"]
    return {
        "gates": len(gates),
        "held": held,
        "source_witnesses": sum(count for _, _, _, count in gates),
        "database_cases": outcomes.total(),
        "accepted": accepted,
        "denied": outcomes.total() - accepted,
        "duplicate_refusals": accepted,
        "missing_role_refusals": outcomes["role"],
        "outcomes": dict(outcomes),
    }


def test_admission_checks_replayed():
    """Explicitly run the stored admission matrix without loading any playable profiles."""
    source = os.environ.get("PWM_ACCEPTANCE_ACCESS_CHECKS")
    if source is None:
        pytest.skip("Set PWM_ACCEPTANCE_ACCESS_CHECKS to the generated admission-checks JSON")
    started = time.monotonic()
    result = replay_access(json.loads(Path(source).read_text(encoding="utf-8-sig")))
    print(json.dumps(result | {"elapsed_seconds": round(time.monotonic() - started, 3)}, sort_keys=True))

"""Keep repeatable missions diagnostic until their real admission and report work."""

import csv
from pathlib import Path

import pytest
from compile_quest_balance import Goal
from quest_repeat_policy import RepeatPolicy, inspect_repeats, read_activity_evidence, read_mentor_task_evidence

from pwm.config.base import read_profile_document


@pytest.fixture
def inputs():
    """Two consecutive trade steps and one independent repeatable encounter."""

    def base(key, following):
        return {
            "m_Id": key,
            "m_LimitID": key,
            "m_BonusID": key,
            "m_MisType": 9,
            "m_LogicType": 3,
            "m_LogicID": [key * 10, -1, -1],
            "m_NextMisID": [following],
            "m_AutoAccept": 1,
            "m_AutoComit": 0,
            "m_AutoAcceptTrigerType": 1,
            "m_ScriptID": -1,
            "m_EventTriggerID": -1,
        }

    bases = {10: base(10, 11), 11: base(11, -1), 12: base(12, -1) | {"m_LogicType": 7}}
    mounted = {
        key: {
            field.removeprefix("m_"): value
            for field, value in row.items()
            if field != "m_Id" and not isinstance(value, list)
        }
        | {"LogicID0": key * 10, "LogicID1": -1, "LogicID2": -1}
        for key, row in bases.items()
    }
    limits = {
        key: {
            "m_Id": key,
            "m_IsLoop": 1,
            "m_LowLevel": 1,
            "m_RaceID": -1,
            "m_ProfessionID": -1,
            "m_PreMisIDAnd": [-1],
            "m_PreMisIDOr": [10 if key == 11 else -1],
            "m_PreMisIDNot": [-1],
        }
        for key in bases
    }
    graph = {10: (False, {"NextMisID0": 11}, (9, 3)), 11: (False, {}, (9, 3)), 12: (False, {}, (9, 7))}
    goals = {
        key: Goal(ids=[key], kind=kind, pay="journey", counts=[1])
        for key, kind in ((10, "exchange"), (11, "speak"), (12, "combat_encounter"))
    }
    contacts = {
        key: {
            f"{prefix}{field}{suffix}": "-1"
            for prefix, suffix in (("Acept", ""), ("Tar", "0"), ("Comit", ""))
            for field in ("NpcSceneID", "NpcDataID")
        }
        | {"AceptIsFly": "0", "ComitIsFly": "0", "TarPosIsFly0": "0"}
        for key in bases
    }
    policy = RepeatPolicy.model_validate(
        {
            "families": [
                {
                    "name": "trade",
                    "layout": "sequence",
                    "variants": [[10, 11]],
                    "mechanics": {"9:3": ["exchange", "speak"]},
                    "period": "daily",
                    "period_source": "activity",
                    "activity": {"id": 2010, "min_level": 25, "type_id": 26, "enter_rule_id": 2},
                    "quota": 2,
                    "quota_scope": "stages",
                    "quota_source": "reviewed_run",
                    "requirements": ["receipt", "route"],
                    "selection": "one_variant_per_period",
                },
                {
                    "name": "hunt",
                    "layout": "pool",
                    "variants": [[12]],
                    "mechanics": {"9:7": ["combat_encounter"]},
                    "requirements": ["encounter"],
                },
            ]
        }
    )
    return dict(
        policy=policy,
        goals=goals,
        payout_keys={"journey"},
        bases=bases,
        limits=limits,
        bonuses={key: {"m_Id": key, "m_Exp": 100} for key in bases},
        mounted=mounted,
        graph=graph,
        contacts=contacts,
        counts={key: [1] for key in bases},
        activities={2010: []},
        narrative=set(),
    )


def test_sequence_and_pool_have_distinct_verified_facts(inputs):
    """Keep the exact chain order, confirmed schedule, and pending reward boundary."""
    records = inspect_repeats(**inputs)
    assert set(records) == {10, 11, 12}
    assert records[10]["position"] == {"variant": 1, "step": 1, "terminal": False}
    assert records[11]["position"] == {"variant": 1, "step": 2, "terminal": True}
    assert records[11]["limit"]["any_of"] == [10]
    assert records[11]["period"]["reset_hour"] == 4
    assert records[11]["automatic"]["commit"] == 0
    assert records[10]["period"]["verified"] is True
    assert records[10]["reward"]["reference_fields"] == ["Exp"]
    assert records[12]["position"] == {"variant": 1}
    assert records[12]["period"]["verified"] is False
    assert "period_unverified" in records[12]["blocked"]
    assert all(not row["runtime_ready"] and not row["reward_ready"] for row in records.values())


@pytest.mark.parametrize(
    "problem, reason",
    [
        ("limit", "not_repeatable"),
        ("level", "missing_level"),
        ("unknown_gate", "unknown_condition"),
        ("parent", "dependency_mismatch"),
        ("graph", "dependency_mismatch"),
        ("goal", "mechanic_mismatch"),
        ("count", "counter_mismatch"),
        ("activity", "activity_schedule"),
        ("bonus", "missing_bonus"),
        ("source", "source_mismatch"),
        ("timer", "ScriptID"),
        ("unclassified", "unclassified_repeat"),
    ],
)
def test_repeat_refuses_conflicting_sources(inputs, problem, reason):
    """No changed requirement can turn a local assumption into a grant."""
    key = 11
    if problem == "limit":
        inputs["limits"][key]["m_IsLoop"] = 0
    elif problem == "level":
        inputs["limits"][key]["m_LowLevel"] = -1
    elif problem == "unknown_gate":
        inputs["limits"][key]["m_Unknown"] = 1
    elif problem == "parent":
        inputs["limits"][key]["m_PreMisIDOr"] = [12]
    elif problem == "graph":
        inputs["graph"][12] = (False, {"NextMisID0": key}, (9, 7))
    elif problem == "goal":
        inputs["goals"][key] = Goal(ids=[key], kind="defeat", pay="journey", counts=[1])
    elif problem == "count":
        inputs["counts"][key] = [2]
    elif problem == "activity":
        inputs["activities"][2010] = ["activity_schedule"]
    elif problem == "bonus":
        del inputs["bonuses"][key]
    elif problem == "source":
        inputs["mounted"][key]["LogicID0"] = 123
    elif problem == "timer":
        inputs["bases"][key]["m_ScriptID"] = 15
        inputs["mounted"][key]["ScriptID"] = 15
    elif problem == "unclassified":
        key = 12
        inputs["policy"] = RepeatPolicy(families=inputs["policy"].families[:1])
    row = inspect_repeats(**inputs)[key]
    assert reason in row["blocked"]
    assert not row["runtime_ready"] and not row["reward_ready"]


def test_duplicate_family_membership_is_invalid(inputs):
    """One character step cannot belong to two independent repeatable counters."""
    policy = inputs["policy"].model_dump()
    policy["families"][1]["variants"] = [[11, 12]]
    with pytest.raises(ValueError):
        RepeatPolicy.model_validate(policy)


def test_missing_offline_field_does_not_hide_mounted_script_or_commit(inputs):
    """The active CDN may contain flags absent from the embedded table schema."""
    for field in ("m_ScriptID", "m_AutoComit"):
        del inputs["bases"][11][field]
    inputs["mounted"][11].update(ScriptID=500, AutoComit=1)
    row = inspect_repeats(**inputs)[11]
    assert row["automatic"]["commit"] == 1
    assert {"ScriptID", "automatic_commit_unverified"} <= set(row["blocked"])


def test_missing_limit_fields_are_diagnostic(inputs):
    """An incomplete known condition cannot abort the diagnostic inventory or become a gate."""
    del inputs["limits"][11]["m_LowLevel"]
    records = inspect_repeats(**inputs)
    assert "missing_condition_fields" in records[11]["blocked"]
    assert not records[11]["runtime_ready"]


def test_missing_counter_and_explicit_timer_remain_unverified(inputs):
    """A mounted timer or missing counter never permits automatic completion."""
    inputs["timers"] = {10}
    del inputs["counts"][11]
    records = inspect_repeats(**inputs)
    assert "timer_unverified" in records[10]["blocked"]
    assert "counter_unverified" in records[11]["blocked"]


def test_authored_policy_contains_the_reviewed_families():
    """Keep the real baseline's 243 mission IDs distinct across eleven families."""
    path = Path(__file__).parents[2] / "config/acceptance/quest-repeat.toml"
    policy = RepeatPolicy.model_validate(read_profile_document(path))
    members = {family.name: sum(map(len, family.variants)) for family in policy.families}
    assert len(members) == 11 and sum(members.values()) == 243
    assert members["paperclip"] == 40 and members["guild_quests"] == 51 and members["mentor_tasks"] == 43


@pytest.mark.parametrize("problem", [None, "route_missing", "different_variant", "activity_missing"])
def test_trade_route_requires_existing_checked_numeric_handoff(inputs, problem):
    """The sequential family may reuse its already verified NPC exchange proof."""
    policy = inputs["policy"].model_dump()
    policy["families"][0]["route_source"] = "npc_exchange"
    inputs["policy"] = RepeatPolicy.model_validate(policy)
    route = dict(
        reason=None,
        statistics_id=2000,
        equivalent_roots=[10],
        activity={"activity_id": 2010},
        source_price=None,
        steps=[
            {"mission_id": key, "receipt_input": index, "receipt_output": index + 1 if index == 0 else None}
            for index, key in enumerate((10, 11))
        ],
    )
    if problem == "different_variant":
        route["equivalent_roots"] = [10, 20]
    elif problem == "activity_missing":
        route["activity"] = None
    inputs["trade_routes"] = {10: route} if problem != "route_missing" else {}
    row = inspect_repeats(**inputs)[11]
    assert row.get("trade_route", {}).get("verified", False) is (problem is None)
    assert ("trade_route_unverified" in row["blocked"]) is bool(problem)


@pytest.mark.parametrize("problem", [None, "locale", "different_level", "missing_task"])
def test_mentor_metadata_preserves_incomplete_reference(tmp_path, inputs, problem):
    """Teaching requirements are facts only when the exact numeric row agrees."""
    policy = inputs["policy"].model_dump()
    policy["families"][1]["eligibility_source"] = "mentor_apprentice"
    policy = RepeatPolicy.model_validate(policy)
    for language in ("EN", "ES"):
        directory = tmp_path / "UpdateResPackage" / "ResData" / language / "Table"
        directory.mkdir(parents=True)
        (directory / "MisBase_JD.txt").write_text("Id\n12\n", encoding="utf-8")
        if problem == "locale" and language == "ES":
            continue
        row = dict(
            Id=99 if problem == "missing_task" else 12,
            UnlockTeachingLevel=2 if problem == "different_level" and language == "EN" else 1,
            Type=0,
            UnlockLevel=35,
        )
        with (directory / "MentorApprenticeTask_JD.txt").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, row.keys(), delimiter="\t")
            writer.writeheader()
            writer.writerow(row)
    result = read_mentor_task_evidence(tmp_path, policy)
    assert result[12]["verified"] is (problem is None)
    if problem in (None, "locale"):
        assert result[12]["unlock_level"] == 35
    else:
        assert "unlock_level" not in result[12]
    assert bool(result[12]["blocked"]) == bool(problem)


@pytest.mark.parametrize("problem", [None, "level", "schedule", "locale"])
def test_activity_schedule_requires_agreeing_numeric_and_localized_sources(tmp_path, inputs, problem):
    """Four o'clock daily is accepted only with a matched reference in every locale."""
    for language, period, reset, hours in (("EN", "Every Day", "4AM", "All Day"), ("CN", "每天", "凌晨4点", "全天")):
        directory = tmp_path / "UpdateResPackage" / "ResData" / language / "Table"
        directory.mkdir(parents=True)
        (directory / "MisBase_JD.txt").write_text("Id\n1\n", encoding="utf-8")
        if problem == "locale" and language == "CN":
            continue
        row = dict(
            Id=2010,
            JionLevel=26 if problem == "level" and language == "CN" else 25,
            Type=26,
            ActivityEnterRuleID=2,
            ActivityOpenDate=period,
            ActivityResetTime="5AM" if problem == "schedule" and language == "EN" else reset,
            ActivityTime=hours,
        )
        with (directory / "ActivityInfo_JD.txt").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, row.keys(), delimiter="\t")
            writer.writeheader()
            writer.writerow(row)
    result = read_activity_evidence(tmp_path, inputs["policy"])
    assert bool(result[2010]) == bool(problem)

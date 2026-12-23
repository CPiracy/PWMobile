"""Check bulk mission gates against the same rules used by the game server."""

import tomllib

import pytest
import tomlkit
from compile_quest_access import GatePolicy, apply_gates, compile_gate, export_plan, validate_witness

from pwm.config.mission_access import MissionAccess


@pytest.fixture
def inputs():
    """Keep mission and limit references distinct and include profession zero."""
    catalog = {key: (key == 17, {}, (2, 5)) for key in range(10, 21)}
    base = {"m_Id": 20, "m_LimitID": 8, "m_LogicID": [321]}
    row = {"LimitID": 8, "LogicID0": 321}
    limit = dict(
        m_Id=8,
        m_LowLevel=12,
        m_IsLoop=0,
        m_RaceID=0,
        m_ProfessionID=-1,
        m_PreMisIDOr=[11, 12],
        m_PreMisIDAnd=[13],
        m_PreMisIDNot=[14],
    )
    return dict(
        key=20,
        base=base,
        row=row,
        limit=limit,
        catalog=catalog,
        races={0: 0, 1: 1, 2: 0},
        incoming={11, 12, 13},
        policy=GatePolicy(),
    )


def test_emit_conditions_and_verify_positive_and_negative_histories(inputs):
    """Require one alternative, every positive, no excluded state and the correct profession."""
    data = compile_gate(**inputs)
    assert data["blocked"] == []
    assert data["relation"] == "same_parents"
    assert data["access"] == dict(min_level=12, professions=[0, 2], any_of=[11, 12], all_of=[13], excluded=[14])
    gate = MissionAccess.parse(data["access"], 20)
    assert validate_witness(gate) >= 6
    inputs["limit"]["m_ProfessionID"] = 0
    assert compile_gate(**inputs)["access"]["professions"] == [0]


@pytest.mark.parametrize(
    "changes,reason",
    [
        (dict(m_LowLevel=-1), "missing_level"),
        (dict(m_SeasonLimit=77), "SeasonLimit"),
        (dict(m_ServerStartTime=3), "ServerStartTime"),
        (dict(m_UnlockNewFunId=5), "UnlockNewFunId"),
        (dict(m_Camp=0), "Camp"),
        (dict(m_IsLoop=1), "IsLoop"),
        (dict(m_RechargeCase=10), "RechargeCase"),
        (dict(m_LowXiuZhenLevel=4), "LowXiuZhenLevel"),
        (dict(m_NewRule=1), "unknown_condition"),
        (dict(m_ProfessionID=1), "profession_race"),
        (dict(m_PreMisIDAnd=[17]), "client_required"),
        (dict(m_PreMisIDOr=[17]), "client_required"),
        (dict(m_PreMisIDNot=[17]), "client_exclusion"),
        (dict(m_PreMisIDOr=[50]), "missing_reference"),
        (dict(m_PreMisIDAnd=[13, 20]), "contradiction"),
        (dict(m_PreMisIDAnd=[11]), "contradiction"),
        (dict(m_PreMisIDNot=[13]), "contradiction"),
    ],
)
def test_block_untranslated_or_inconsistent_conditions(inputs, changes, reason):
    """Never strip unsupported requirements to make a plan appear executable."""
    inputs["limit"].update(changes)
    record = compile_gate(**inputs)
    assert reason in record["blocked"] and "access" not in record


def test_missing_levels_and_stricter_reduced_or_are_explicit_local_decisions(inputs):
    """Allow a real server alternative only under a declared conservative policy."""
    inputs["limit"].update(m_LowLevel=-1, m_PreMisIDOr=[17, 11, 11])
    inputs["policy"] = GatePolicy(level_if_unset=1, allow_server_subset=True)
    record = compile_gate(**inputs)
    assert record["access"]["any_of"] == [11]
    assert record["access"]["min_level"] == 1
    assert set(record["local"]) == {"level_if_unset", "server_subset"}
    assert record["duplicates"] == ["PreMisIDOr"]


def test_quarantine_different_versions_and_keep_nonvisible_predecessors(inputs):
    """Separate an omitted transition from a changed source reference."""
    inputs["incoming"] = set()
    assert compile_gate(**inputs)["relation"] == "hidden_parents"
    inputs["row"]["LogicID0"] = 322
    assert compile_gate(**inputs)["blocked"] == ["source_mismatch"]


@pytest.mark.parametrize(
    "mode,trigger,selected", [(0, 0, True), (0, 1, True), (1, 1, False), (0, 11, False), (0, 3, False)]
)
def test_select_complete_manual_handoffs_without_downgrading_existing_gates(inputs, mode, trigger, selected):
    """Apply the family to exact full mission references regardless of objective readiness."""
    inputs["base"].update(m_AutoAccept=mode, m_AutoAcceptTrigerType=trigger)
    inputs["row"].update(AutoAccept=mode, AutoAcceptTrigerType=trigger)
    inputs["limit"].update(m_LowLevel=1, m_PreMisIDAnd=[])
    inputs["incoming"] = {11, 12}
    rule = compile_gate(**inputs)
    policy = GatePolicy(manual_handoffs=True)
    gates = apply_gates(policy, {}, {20: rule}, {})
    assert gates == ({"20": rule["access"]} if selected else {})
    assert not apply_gates(GatePolicy(), {}, {20: rule}, {})
    for changed in (
        {"local": ["server_subset"]},
        {"access": {"any_of": [11], "min_level": 2}},
        {"access": {"min_level": 1, "any_of": [11], "all_of": [12]}},
        {"blocked": ["client_required"]},
        {"relation": "different_parents"},
    ):
        assert not apply_gates(policy, {}, {20: rule | changed}, {})
    if selected:
        with pytest.raises(ValueError, match="overwrite"):
            apply_gates(policy, {}, {20: rule}, {"20": {"min_level": 18}})


def test_apply_only_approved_complete_family_with_matching_sources(inputs):
    """Reject missing members, stale gates and implicit rewrites."""
    policy = GatePolicy(activate=["private_walk"])
    inputs["limit"].update(m_LowLevel=1, m_PreMisIDOr=[11], m_PreMisIDAnd=[], m_PreMisIDNot=[])
    inputs["incoming"] = {11}
    records = {20: compile_gate(**inputs)}
    gates = apply_gates(policy, {20: "private_walk", 21: "rescue"}, records, {})
    assert gates == {"20": records[20]["access"]}
    assert not apply_gates(GatePolicy(), {20: "private_walk"}, records, {})
    for bad in ({}, {20: {"blocked": ["missing_level"]}}, {20: records[20] | {"relation": "hidden_parents"}}):
        with pytest.raises(ValueError):
            apply_gates(policy, {20: "private_walk"}, bad, {})
    with pytest.raises(ValueError):
        apply_gates(policy, {20: "private_walk"}, records, {"20": {"min_level": 8}})


def test_root_selection_requires_explicit_professions_without_extra_limit(inputs):
    """Keep local entries disabled until a full role-only gate can be enforced."""
    inputs["base"].update(m_AutoAccept=0, m_AutoAcceptTrigerType=1)
    inputs["row"].update(AutoAccept=0, AutoAcceptTrigerType=1)
    inputs["limit"].update(m_PreMisIDAnd=[], m_PreMisIDOr=[], m_PreMisIDNot=[], m_LowLevel=1)
    inputs["incoming"] = set()
    row = compile_gate(**inputs)
    assert not apply_gates(GatePolicy(), {}, {20: row}, {})
    policy = GatePolicy(profession_starts=True)
    assert apply_gates(policy, {}, {20: row}, {}) == {"20": {"min_level": 1, "professions": [0, 2]}}
    for changed in (
        {"manual": False},
        {"local": ["level_if_unset"]},
        {"relation": "hidden_parents"},
        {"access": {"min_level": 1}},
        {"access": row["access"] | {"excluded": [15]}},
    ):
        assert not apply_gates(policy, {}, {20: row | changed}, {})


@pytest.mark.parametrize(
    "changes",
    [
        dict(m_PreMisIDOr=[-2]),
        dict(m_PreMisIDOr=[0]),
        dict(m_PreMisIDAnd=14),
        dict(m_PreMisIDNot=[False]),
        dict(m_LowLevel=True),
        dict(m_IsLoop=False),
        dict(m_Camp=-2),
    ],
)
def test_invalid_limit_fields_are_held_before_translating(inputs, changes):
    """Keep broken slots separate from genuine negative sentinels."""
    inputs["limit"].update(changes)
    assert compile_gate(**inputs)["blocked"] == ["malformed_condition"]


def test_upper_level_report_families_require_a_matching_operator_selection():
    """Preparing a later manual handoff must not change earlier ordinary dialogues."""
    plan = GatePolicy(manual_handoffs=True)
    record = dict(
        manual=True,
        local=[],
        blocked=[],
        relation="same_parents",
        pair=[12, 3],
        access={"min_level": 59, "any_of": [8]},
    )
    rows = {10: record, 11: record | {"pair": [3, 3]}, 12: record | {"pair": [12, 5]}, 13: record | {"manual": False}}
    assert not apply_gates(plan, {}, rows, {})
    assert apply_gates(plan, {}, rows, {}, manual_report_types=[12]) == {"10": record["access"]}
    assert not apply_gates(GatePolicy(), {}, rows, {}, manual_report_types=[12])


def test_export_preserves_author_choices_and_isolates_held_rules(tmp_path, inputs):
    """Write a review with complete coverage and apply only the approved condition."""
    plan = tomlkit.parse("""# Human balance
[[goals]]
kind = "speak"
pay = "local"
ids = [20, 21, 22]
[payouts.local]
experience = 25
silver = 10
[offers.20]
""")
    current = compile_gate(**inputs)
    records = {20: current, 21: {"blocked": ["IsLoop"]}, 22: {"blocked": [], "access": {"min_level": 18}}}
    out = tmp_path / "compiled"
    with pytest.raises(ValueError, match="Unverified"):
        export_plan(out, plan.copy(), records, {"21": {"min_level": 1}})
    assert not out.exists()
    gates = {"20": current["access"]}
    info = export_plan(out, plan, records, gates)
    assert info["translated"] == 2 and info["selected"] == [20]
    saved = (out / "balance.toml").read_text(encoding="utf-8")
    assert saved.startswith("# Human balance") and tomllib.loads(saved)["access"] == gates
    review = tomllib.loads((out / "admission-review.toml").read_text(encoding="utf-8"))
    assert review["held"] == {"21": ["IsLoop"]}
    assert review["candidates"] == gates | {"22": {"min_level": 18}}

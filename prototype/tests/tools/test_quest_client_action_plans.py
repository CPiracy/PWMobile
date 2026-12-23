"""Validate persisted numeric client action plans against the mounted graph."""

import json

import pytest
from quest_client_action_plans import compile_client_action_plans, load_client_action_plans
from test_quest_actions import action_catalog


def test_exact_action_plan_round_trips(tmp_path):
    root = tmp_path / "catalog"
    action_catalog(root)
    report = compile_client_action_plans(root, {2, 3, 4})
    plan = report.plans[0]
    assert plan.client_mission_id == 2
    assert plan.source_complete is True
    assert plan.incoming[0].mission_id == 1
    assert plan.outgoing[0].mission_id == 3
    assert plan.outgoing[0].client is False
    assert [op.logic_id for op in plan.operations] == [810, 811]
    assert [(op.radius, op.seconds, op.target.position) for op in plan.operations] == [
        (2, 2, [4, 2, 3]),
        (3, 0, [6, 2, 3]),
    ]
    assert plan.operations[0].target.scene_class == 92
    assert report.plans[1].operations[0].target.npc_id == 20
    assert report.rejected[0].client_mission_id == 3
    file = tmp_path / "plan.json"
    file.write_text(report.model_dump_json(), encoding="utf-8")
    assert load_client_action_plans(root, file) == report
    data = json.loads(file.read_text())
    data["plans"][0]["operations"][0]["seconds"] = 0
    file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="mounted"):
        load_client_action_plans(root, file)


@pytest.mark.parametrize(
    "problem, reason",
    [
        ("script_event_item", "script_required"),
        ("count", "progress_unverified"),
        ("animation", "animation_unreviewed"),
        ("effect", "action_effect"),
    ],
)
def test_additional_requirements_cannot_be_completed_by_contact(tmp_path, problem, reason):
    action_catalog(tmp_path, problem=problem)
    plan = compile_client_action_plans(tmp_path, {2}).plans[0]
    assert not plan.source_complete
    assert reason in plan.requirements
    assert len(plan.operations) == 2
    assert plan.operations[0].logic_id == 810
    if problem == "script_event_item":
        assert plan.script_id == 3302
        assert plan.event_id == 2
        assert plan.operations[0].action.item_id == 500


def test_conflicting_target_has_no_plan(tmp_path):
    action_catalog(tmp_path, problem="target_conflict")
    report = compile_client_action_plans(tmp_path, {2})
    assert not report.plans
    assert "action_position_mismatch" in report.rejected[0].reasons


def test_changed_source_invalidates_previous_plan(tmp_path):
    root = tmp_path / "catalog"
    action_catalog(root)
    file = tmp_path / "plan.json"
    file.write_text(compile_client_action_plans(root, {2}).model_dump_json(), encoding="utf-8")
    for path in root.glob("UpdateResPackage/ResData/*/Table/MisAction_JD.txt"):
        old = path.read_text(encoding="utf-8")
        rows = old.splitlines()
        index = rows[0].split("\t").index("ActionTime")
        cells = rows[1].split("\t")
        cells[index] = "5"
        rows[1] = "\t".join(cells)
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mounted"):
        load_client_action_plans(root, file)


def test_expected_selection_and_receipt_identity(tmp_path):
    root = tmp_path / "catalog"
    action_catalog(root)
    report = compile_client_action_plans(root, iter([2, 2]))
    assert report.selected_ids == [2]
    plan = report.plans[0]
    clone = plan.model_copy(deep=True)
    clone.operations[0].seconds += 1
    assert clone.receipt_definition() != plan.receipt_definition()
    file = tmp_path / "plan.json"
    file.write_text(report.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="selection"):
        load_client_action_plans(root, file, expected_ids={2, 4})

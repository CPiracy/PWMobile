import pytest
from audit_quest_balance import audit, group_mechanics, summarize_graph


def test_mechanic_groups_separate_modes_and_count_downstream_goals_once():
    """Group similar entries without counting descendants as immediate work."""
    manual = {"goal": {"kind": "speak"}, "mis_type": 4, "logic_type": 3, "possible_mode": "manual"}
    step = manual | {"goal": {"kind": "reach"}, "logic_type": 5}
    groups = group_mechanics(
        [
            manual | {"mission_id": 45, "frontier_path": [45]},
            manual | {"mission_id": 20, "frontier_path": [20]},
            step | {"mission_id": 23, "frontier_path": [23, 22, 20]},
            manual | {"mission_id": 55, "frontier_path": [55], "possible_mode": "automatic_both"},
            step | {"mission_id": 61, "frontier_path": []},
        ]
    )
    assert groups == [
        dict(goal="speak", mis_type=4, logic_type=3, mode="manual", count=2, entries=[20, 45], paths_via_entries=3),
        dict(goal="speak", mis_type=4, logic_type=3, mode="automatic_both", count=1, entries=[55], paths_via_entries=1),
        dict(goal="reach", mis_type=4, logic_type=5, mode="manual", count=2, entries=[], paths_via_entries=0),
    ]


def test_catalog_structure_and_cycle():
    """Keep structural admission hypotheses distinct from graph evidence."""
    server, client = False, True
    pair = (4, 3)
    catalog = {
        1: (server, {"NextMisID0": 2}, pair),
        2: (client, {"NextMisID0": 3}, pair),
        3: (server, {"NextMisID0": 4}, pair),
        4: (server, {}, pair),
        5: (server, {"NextMisID0": 6}, pair),
        6: (server, {"NextMisID0": 5}, pair),
        7: (server, {}, pair),
        8: (server, {"NextMisID0": 9}, pair),
        9: (server, {}, pair),
        10: (server, {"NextMisID1": 9, "NextMisID0": 11}, pair),
        11: (server, {}, pair),
    }
    missing = {3, 4, 5, 6, 7, 9, 10, 11}
    rows = summarize_graph(catalog, missing, {1, 8})
    assert rows[3]["structure"] == "configured_client_route"
    assert rows[3]["client_route"] == {"parent": 1, "client_steps": [2]}
    assert rows[4]["structure"] == "pending_server_parent"
    assert rows[4]["frontier_path"] == [4, 3]
    assert rows[5]["cycle_member"]
    assert rows[6]["cycle_member"]
    assert not rows[5]["frontier_path"]
    assert rows[7]["structure"] == "no_catalog_parent"
    assert rows[9]["structure"] == "configured_parent"
    assert rows[9]["multiple_parents"]
    assert rows[9]["parent_branches"]
    assert rows[11]["parent_branches"]


def test_unresolved_client_parent_is_not_a_verified_route():
    """Detect the missing server boundary behind an unverified client step."""
    pair = (4, 3)
    catalog = {
        1: (False, {"NextMisID0": 2}, pair),
        2: (True, {"NextMisID0": 3}, pair),
        3: (False, {}, pair),
        4: (True, {"NextMisID0": 5}, pair),
        5: (False, {}, pair),
    }
    rows = summarize_graph(catalog, {1, 3, 5}, set())
    assert rows[3]["structure"] == "unresolved_client_parent"
    assert rows[3]["frontier_path"] == [3, 2, 1]
    assert rows[5]["structure"] == "unresolved_client_parent"
    assert rows[5]["frontier_path"] == []


def test_cycle_upstream_is_not_cycle_membership():
    """Identify members of a directed cycle independently from downstream nodes."""
    pair = (4, 3)
    catalog = {
        1: (False, {"NextMisID0": 2}, pair),
        2: (False, {"NextMisID0": 1, "NextMisID1": 3}, pair),
        3: (False, {}, pair),
    }
    rows = summarize_graph(catalog, {1, 2, 3}, set())
    assert rows[1]["cycle_member"] and rows[2]["cycle_member"]
    assert not rows[3]["cycle_member"]
    assert rows[3]["upstream_cycle_ids"] == [1, 2]


@pytest.fixture
def audit_inputs(tmp_path):
    """Build a numeric catalog and one priced offer from independent test data.

    Args:
        tmp_path: Disposable mounted table root.

    Returns:
        Audit arguments representing an original plan and a loaded overlay.
    """
    from inspect_missing_missions import missing_missions

    from pwm.config.mission_catalog import read_mission_links

    table = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    table.parent.mkdir(parents=True)
    table.write_text(
        "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\tAutoAccept\tAutoComit\tAutoAcceptTrigerType\tLimitID\tLogicID0\tBonusID\n"
        "11\t0\t21\t4\t3\t0\t0\t1\t1\t2\t3\n"
        "21\t0\t0\t4\t3\t0\t0\t1\t4\t5\t6\n"
        "22\t0\t0\t2\t3\t0\t0\t1\t7\t8\t9\n",
        encoding="utf-8",
    )
    catalog = read_mission_links(tmp_path)
    baseline = missing_missions(tmp_path, catalog, {11}, include_references=True)
    remaining = missing_missions(tmp_path, catalog, {11, 21}, include_references=True)
    plan = {
        "payouts": {"basic": {"experience": 1, "silver": 2}},
        "goals": [{"kind": "speak", "pay": "basic", "ids": [21, 22]}],
        "offers": {"21": {"open_at_npc": True}},
    }
    return tmp_path, catalog, baseline, remaining, plan


def test_audit_reports_actual_loaded_set(audit_inputs):
    """Use remaining omissions as evidence even when plan offers disagree.

    Args:
        audit_inputs: Synthetic audit arguments.
    """
    root, catalog, baseline, remaining, plan = audit_inputs
    plan["completion"] = {"speak": {"proof": "Contact the recipient."}}
    result = audit(*audit_inputs)
    assert result["missions"][0]["completion"] == "Contact the recipient."
    assert result["remaining_missing"] == 1
    assert result["mechanics"][0]["entries"] == [22]
    assert result["newly_configured"] == 1
    assert not result["offered_but_missing"]
    assert not result["configured_without_offer"]
    result = audit(root, catalog, baseline, baseline, plan)
    assert result["remaining_missing"] == 2
    assert result["newly_configured"] == 0
    assert result["offered_but_missing"] == [21]
    assert set(row["mission_id"] for row in result["missions"]) == {21, 22}
    assert result["admission"] == "unverified"


@pytest.mark.parametrize(
    "change",
    [
        lambda report: report.update(selected=0),
        lambda report: report["missions"][0].update(logic_type=99),
        lambda report: report["missions"][0].update(possible_mode="unsupported_type"),
        lambda report: report["missions"][0]["references"].update(bonus_id=99),
    ],
)
def test_audit_rejects_filtered_or_stale_reports(audit_inputs, change):
    """Reject omitted rows and changed type, trigger or reference values.

    Args:
        audit_inputs: Synthetic audit arguments.
        change: A mutation that conflicts with the report contract.
    """
    change(audit_inputs[3])
    with pytest.raises(ValueError):
        audit(*audit_inputs)

"""List missing server rows without claiming their admission conditions are known."""

import json

import pytest
from inspect_missing_missions import main, missing_missions

from pwm.config.mission_catalog import read_mission_links


@pytest.fixture
def catalog_root(tmp_path):
    """Provide one entirely synthetic numeric mission catalog.

    Args:
        tmp_path: Disposable directory for the table.

    Returns:
        Local table root in the mounted catalog layout.
    """
    table = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    table.parent.mkdir(parents=True)
    records = [
        (11, 0, 21, 21, 21, 2, 3, 0, 0, 1),
        (12, 0, 0, 21, 0, 7, 7, 0, 0, 1),
        (13, 1, 0, 21, 0, 2, 3, 0, 0, 1),
        (14, 1, 0, 22, 0, 2, 3, 0, 0, 1),
        (21, 0, 0, 0, 0, 2, 3, 0, 0, 1),
        (22, 0, 0, 0, 0, 2, 3, 1, 0, 1),
        (23, 0, 0, 0, 0, 2, 3, 0, 1, 1),
        (24, 0, 0, 0, 0, 2, 3, 1, 1, 1),
        (25, 0, 0, 0, 0, 2, 3, 2, 0, 1),
        (26, 0, 0, 0, 0, 2, 6, 1, 0, 1),
        (27, 0, 0, 0, 0, 2, 3, 1, 0, 3),
        (28, 0, 0, 0, 0, 2, 6, 0, 1, 1),
        *((key, 0, 0, 0, 0, 2, 3, 0, 0, 1) for key in range(31, 51)),
    ]
    table.write_text(
        "Id\tIsClientMis\tNextJobMisID0\tNextMisID0\tNextMisID1\tMisType\tLogicType\t"
        "AutoAccept\tAutoComit\tAutoAcceptTrigerType\n"
        + "".join("\t".join(map(str, row)) + "\n" for row in reversed(records)),
        encoding="utf-8",
    )
    return tmp_path


def test_all_missing_server_rows_include_every_direct_predecessor(catalog_root):
    """Return all missing rows in ID order, preserving client and branch distinctions.

    Args:
        catalog_root: Isolated catalog containing multiple action and trigger modes.
    """
    catalog = read_mission_links(catalog_root)
    report = missing_missions(catalog_root, catalog, {11, 14})
    expected = [12, *range(21, 29), *range(31, 51)]
    assert report["server_missing"] == report["selected"] == len(expected)
    assert report["admission"] == "unverified"
    rows = {row["mission_id"]: row for row in report["missions"]}
    assert list(rows) == expected
    assert rows[21]["predecessors"] == [
        {
            "mission_id": 11,
            "columns": ["NextJobMisID0", "NextMisID0", "NextMisID1"],
            "configured": True,
            "client_only": False,
        },
        {"mission_id": 12, "columns": ["NextMisID0"], "configured": False, "client_only": False},
        {"mission_id": 13, "columns": ["NextMisID0"], "configured": False, "client_only": True},
    ]
    assert rows[22]["predecessors"] == [
        {"mission_id": 14, "columns": ["NextMisID0"], "configured": True, "client_only": True}
    ]
    assert rows[31]["predecessors"] == []
    assert [rows[key]["possible_mode"] for key in [12, *range(21, 29)]] == [
        "unsupported_type",
        "manual",
        "automatic_delivery",
        "area_interaction",
        "automatic_both",
        "unknown",
        "unsupported_automatic",
        "unsupported_trigger",
        "unsupported_turn_in",
    ]


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"supported_types_only": True}, [*range(21, 29), *range(31, 51)]),
        ({"configured_parent_only": True}, [21, 22]),
        ({"predecessor": 13}, [21]),
        ({"predecessor": 99}, []),
        ({"modes": ["manual", "area_interaction"]}, [21, 23, *range(31, 51)]),
        ({"modes": ["unsupported_type"]}, [12]),
        ({"supported_types_only": True, "configured_parent_only": True, "modes": ["manual"]}, [21]),
    ],
)
def test_filters_do_not_change_total_or_assume_admission(catalog_root, filters, expected):
    """Combine review filters without changing the unconfigured total.

    Args:
        catalog_root: Isolated catalog containing several possible trigger modes.
        filters: Optional selection criteria.
        expected: Missing mission IDs that match the filters.
    """
    report = missing_missions(catalog_root, read_mission_links(catalog_root), {11, 14}, **filters)
    assert report["server_missing"] == 29
    assert report["selected"] == len(expected)
    assert [row["mission_id"] for row in report["missions"]] == expected
    assert report["admission"] == "unverified"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, [31]),
        ({11: {"NextMisID1": 13}}, []),
        ({12: {"NextMisID0": 14}}, []),
        ({14: {"NextMisID0": 13}}, []),
        ({13: {"NextMisID0": 14, "NextMisID1": 22}}, []),
    ],
)
def test_configured_routes_through_client_steps(catalog_root, change, expected):
    """Report only unambiguous client paths accepted by the rule loader.

    Args:
        catalog_root: Isolated trigger table.
        change: Override links for a branch, join or cycle.
        expected: Missing server destinations for the edited graph.
    """
    catalog = read_mission_links(catalog_root)
    links = {11: {"NextMisID0": 13}, 13: {"NextMisID0": 14}, 14: {"NextMisID0": 31}}
    for key, edges in (links | change).items():
        client, _, pair = catalog[key]
        catalog[key] = client, edges, pair
    report = missing_missions(catalog_root, catalog, {11}, client_routes_only=True)
    assert [row["mission_id"] for row in report["missions"]] == expected
    assert report["server_missing"] == 29
    if expected:
        assert report["missions"][0]["client_route"] == {"parent": 11, "client_steps": [13, 14]}
        assert report["admission"] == "unverified"
        assert not missing_missions(catalog_root, catalog, {11, 14}, client_routes_only=True)["missions"]


def test_missing_type_fields_remain_unknown(tmp_path):
    """Keep unknown action types in the default report and exclude them by type filter.

    Args:
        tmp_path: Disposable catalog omitting the optional pair of type columns.
    """
    table = tmp_path / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    table.parent.mkdir(parents=True)
    table.write_text("Id\tIsClientMis\tNextMisID0\n11\t0\t21\n21\t0\t0\n", encoding="utf-8")
    catalog = read_mission_links(tmp_path)
    report = missing_missions(tmp_path, catalog, {11})
    assert report["missions"][0]["possible_mode"] == "unknown_type"
    assert report["missions"][0]["mis_type"] is None
    assert not missing_missions(tmp_path, catalog, {11}, supported_types_only=True)["missions"]


def test_reference_report_uses_distinct_rule_and_reward_ids(catalog_root):
    """Report authored configuration keys independently of the mission ID.

    Args:
        catalog_root: Isolated catalog containing synthetic mission rows.
    """
    table = catalog_root / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    header, *rows = table.read_text(encoding="utf-8").splitlines()
    references = {"21": (501, 701, 901), "22": (502, 0, -1)}
    table.write_text(
        header
        + "\tLimitID\tLogicID0\tBonusID\n"
        + "".join(
            row + "\t" + "\t".join(map(str, references.get(row.split("\t")[0], (0, 0, 0)))) + "\n" for row in rows
        ),
        encoding="utf-8",
    )
    catalog = read_mission_links(catalog_root)
    default = missing_missions(catalog_root, catalog, {11, 14}, configured_parent_only=True)
    assert all("references" not in row for row in default["missions"])
    assert "reference_summary" not in default
    report = missing_missions(catalog_root, catalog, {11, 14}, configured_parent_only=True, include_references=True)
    assert report["server_missing"] == 29 and report["selected"] == 2
    assert report["admission"] == "unverified"
    assert [(row["mission_id"], row["references"]) for row in report["missions"]] == [
        (21, {"limit_id": 501, "logic_id": 701, "bonus_id": 901}),
        (22, {"limit_id": 502, "logic_id": None, "bonus_id": None}),
    ]
    assert report["reference_summary"] == {
        "ambiguous_limit_ids": [],
        "reused_bonus_ids": [],
        "missing_reference_rows": [],
        "missing_ids": {"limit_id": [], "logic_id": [22], "bonus_id": [22]},
    }
    null_report = missing_missions(catalog_root, catalog, {11, 14}, modes=["area_interaction"], include_references=True)
    assert null_report["reference_summary"]["missing_reference_rows"] == []
    assert null_report["reference_summary"]["missing_ids"] == {"limit_id": [23], "logic_id": [23], "bonus_id": [23]}


def test_reference_report_keeps_absent_metadata_unknown(catalog_root):
    """Keep unknown reference groups explicit without inventing configuration keys.

    Args:
        catalog_root: Isolated catalog omitting the numeric reference fields.
    """
    catalog = read_mission_links(catalog_root)
    report = missing_missions(catalog_root, catalog, {11}, predecessor=11, include_references=True)
    assert report["admission"] == "unverified"
    assert report["missions"][0]["references"] is None
    assert report["reference_summary"] == {
        "ambiguous_limit_ids": [],
        "reused_bonus_ids": [],
        "missing_reference_rows": [21],
        "missing_ids": {"limit_id": [], "logic_id": [], "bonus_id": []},
    }
    empty = missing_missions(catalog_root, catalog, {11}, predecessor=99, include_references=True)
    assert empty["selected"] == 0
    assert empty["reference_summary"] == report["reference_summary"] | {"missing_reference_rows": []}


def test_reference_report_rejects_partially_defined_columns(catalog_root):
    """Reject an incomplete reference schema instead of assuming missing rule values.

    Args:
        catalog_root: Isolated catalog containing synthetic mission rows.
    """
    table = catalog_root / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    header, *rows = table.read_text(encoding="utf-8").splitlines()
    table.write_text(
        header + "\tLimitID\n" + "".join(row + "\t501\n" for row in rows),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Missing or duplicate MisBase columns"):
        missing_missions(catalog_root, read_mission_links(catalog_root), {11}, include_references=True)


@pytest.mark.parametrize(
    ("left", "right", "expected", "error"),
    [
        (("93", "701", "901"), ("93", "701", "901"), (93, 701, 901), None),
        (("93", "701", "901"), ("093", "0701", "+901"), (93, 701, 901), None),
        (("0", "-1", "0"), ("0", "-1", "0"), (None, None, None), None),
        (("0", "-1", "0"), ("-0", "-01", "00"), (None, None, None), None),
        (("93", "701", "901"), ("94", "701", "901"), None, "inconsistent MisBase records"),
        (("93", "0", "-1"), ("93", "-1", "-1"), None, "inconsistent MisBase records"),
        (None, None, None, None),
        (None, ("93", "701", "901"), None, "inconsistent MisBase records"),
        (("93", "701", "901"), None, None, "Inconsistent MisBase columns"),
        (("93", "701", "901"), ("93",), None, "Missing or duplicate MisBase columns"),
        (("93", "701", "901"), ("93", "", "901"), None, "Invalid MisBase field LogicID0"),
        (("93", "701", "901"), ("93", "unknown", "901"), None, "Invalid MisBase field LogicID0"),
    ],
)
def test_reference_locales_require_numeric_agreement(tmp_path, left, right, expected, error):
    """Report agreed numeric references and reject incomplete or incompatible evidence.

    Args:
        tmp_path: Disposable directory for two synthetic localized tables.
        left: Reference strings in the first table, or None for absent metadata.
        right: Reference strings in the second table, or None for absent metadata.
        expected: Normalized positive references, or None for an absent group.
        error: Expected diagnostic for an inconsistent or malformed table.
    """
    header = "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\tAutoAccept\tAutoComit"
    for language, refs in (("EN", left), ("RU", right)):
        table = tmp_path / f"UpdateResPackage/ResData/{language}/Table/MisBase_JD.txt"
        table.parent.mkdir(parents=True)
        suffix = ("LimitID", "LogicID0", "BonusID")[: len(refs)] if refs is not None else ()
        rows = [
            ("11", "0", "21", "2", "3", "0", "0", *("1" for _ in suffix)),
            ("21", "0", "0", "2", "3", "0", "0", *(refs or ())),
        ]
        table.write_text(
            "\t".join((header, *suffix)) + "\n" + "".join("\t".join(row) + "\n" for row in rows),
            encoding="utf-8",
        )
    catalog = read_mission_links(tmp_path)
    if error is not None:
        with pytest.raises(ValueError, match=error):
            missing_missions(tmp_path, catalog, {11}, include_references=True)
        return
    report = missing_missions(tmp_path, catalog, {11}, include_references=True)
    assert report["admission"] == "unverified"
    (row,) = report["missions"]
    normalized = (
        dict(zip(("limit_id", "logic_id", "bonus_id"), expected, strict=True)) if expected is not None else None
    )
    assert row["references"] == normalized


@pytest.mark.parametrize("include_references", [False, True])
def test_cli_resolves_ordered_profile_documents(catalog_root, capsys, include_references):
    """Use the normal configuration loader and report JSON without opening listeners.

    Args:
        catalog_root: Isolated catalog and profile directory.
        capsys: Capture the sole JSON output document.
        include_references: Whether to request the optional reference report.
    """
    world = catalog_root / "world.toml"
    world.write_text(
        "[scenario.inputs]\nsend_mask_file='mask.bin'\n[scenario.profiles.scene]\nclass_id=41\nspawn=[0,0,0]\n",
        encoding="utf-8",
    )
    (catalog_root / "mask.bin").write_bytes(b"synthetic")
    quests = catalog_root / "quests.toml"
    quests.write_text(
        "[[scenario.profiles.quest]]\nmission_id=11\nscene_class=41\n"
        "npc={data_id=1,position=[0,0,0],radius=1}\naction={complete_on_accept=true}\n",
        encoding="utf-8",
    )
    main(
        [
            "--profile",
            str(world),
            "--profile",
            str(quests),
            "--catalog-root",
            str(catalog_root),
            "--configured-parent-only",
        ]
        + (["--references"] if include_references else [])
    )
    report = json.loads(capsys.readouterr().out)
    assert report["server_missing"] == 29
    assert report["selected"] == 1
    assert report["missions"][0]["mission_id"] == 21
    assert ("references" in report["missions"][0]) is include_references
    assert ("reference_summary" in report) is include_references
    if include_references:
        assert report["missions"][0]["references"] is None
        assert report["reference_summary"]["missing_reference_rows"] == [21]


@pytest.mark.parametrize(
    ("filters", "selected"),
    [({"configured_parent_only": True}, [21, 22]), ({"predecessor": 11}, [21])],
)
def test_reference_summary_counts_matches_outside_filters(catalog_root, filters, selected):
    """Identify ambiguous rules and shared bonuses without exposing unselected mission references.

    Args:
        catalog_root: Isolated catalog containing synthetic mission rows.
        filters: Optional selection criteria.
        selected: Mission IDs selected by those criteria.
    """
    table = catalog_root / "UpdateResPackage/ResData/EN/Table/MisBase_JD.txt"
    header, *rows = table.read_text(encoding="utf-8").splitlines()
    references = {"21": (501, 701, 901), "22": (501, 0, 901), "31": (501, 702, 0)}
    table.write_text(
        header
        + "\tLimitID\tLogicID0\tBonusID\n"
        + "".join(
            row + "\t" + "\t".join(map(str, references.get(row.split("\t")[0], (0, 0, 0)))) + "\n" for row in rows
        ),
        encoding="utf-8",
    )
    report = missing_missions(
        catalog_root, read_mission_links(catalog_root), {11, 14}, include_references=True, **filters
    )
    assert report["admission"] == "unverified"
    assert [row["mission_id"] for row in report["missions"]] == selected
    assert report["reference_summary"] == {
        "ambiguous_limit_ids": [{"limit_id": 501, "selected_mission_ids": selected, "catalog_matches": 3}],
        "reused_bonus_ids": [{"bonus_id": 901, "selected_mission_ids": selected, "catalog_matches": 2}],
        "missing_reference_rows": [],
        "missing_ids": {"limit_id": [], "logic_id": [22] if 22 in selected else [], "bonus_id": []},
    }

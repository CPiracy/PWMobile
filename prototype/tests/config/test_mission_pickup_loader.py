"""Exercise local bindings of client-only pickups against mounted numeric data."""

import pytest

from pwm.config.mission_pickups import load_pickup_prerequisites


def table(root, locale, name, columns, rows):
    """Write a synthetic localized table containing only relevant numeric columns.

    Args:
        root: Isolated mounted resource root.
        locale: Table language.
        name: Mounted numeric table name.
        columns: Mandatory fields in the fixture.
        rows: Records in the table.

    Returns:
        The path to the written table.
    """
    folder = root / "UpdateResPackage" / "ResData" / locale / "Table"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}_JD.txt"
    path.write_text("\n".join("\t".join(map(str, row)) for row in [columns, *rows]) + "\n")
    return path


BASE_COLUMNS = (
    "Id",
    "MisType",
    "LogicType",
    "IsClientMis",
    "LogicID0",
    "LogicID1",
    "LogicID2",
    "ScriptID",
    "EventTriggerID",
    "AutoAccept",
    "AutoAcceptTrigerType",
    "AutoComit",
)
TARGET_COLUMNS = (
    "Id",
    *(
        f"Tar{field}{index}"
        for index in range(3)
        for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ", "PosIsFly")
    ),
)
OBJECT_COLUMNS = (
    "Id",
    "SceneID",
    "TriggerId",
    "TriggerMisId",
    "Index",
    "PickUpTime",
    "PickUpRadius",
    "PosX",
    "PosY",
    "PosZ",
    "FlyState",
    "IsAutoLife",
    "AutoLifeTime",
    "ActionId",
    "MissionID",
    "QiYuTargetID",
)
INACTIVE = (-1, -1, -1, -1, -1, 0)


def fixture_catalog(root):
    """Create one single-index collection and one three-target collection.

    Args:
        root: Isolated mounted root.

    Returns:
        Paths for each localized table.
    """
    base = [
        (3379, 3, 9, 1, 100, -1, -1, -1, -1, 0, 0, 1),
        (328, 2, 9, 1, 37, 38, 39, -1, -1, 0, 1, 0),
    ]
    targets = [
        (3379, 6, -1, 10, 2.5, 5, 0, *INACTIVE, *INACTIVE),
        (328, 11, -1, 1, 2.5, 2, 0, 11, -1, 3, 2.5, 4, 0, 11, -1, 5, 2.5, 6, 0),
    ]
    objects = [
        (298, 6, -1, -1, 21, 1, 2, 10, 2.5, 6.04, 0, 1, 30, -1, 3379, -1),
        (299, 6, -1, -1, 21, 1, 2, 20, 2.5, 5, 0, 1, 30, -1, 3379, -1),
        (300, 6, -1, -1, 21, 1, 2, 30, 2.5, 5, 0, 1, 30, -1, 3379, -1),
        (45, 11, -1, -1, 3, 2, 2, 5, 2.5, 6, 0, 1, 20, -1, 328, -1),
        (43, 11, -1, -1, 1, 2, 2, 1, 2.5, 2, 0, 1, 20, -1, 328, -1),
        (44, 11, -1, -1, 2, 2, 2, 3, 2.5, 4, 0, 1, 20, -1, 328, -1),
        (999, 11, -1, -1, 1, 2, 2, 1, 2.5, 2, 0, 1, 20, -1, 9999, -1),
    ]
    paths = {}
    for locale in ("en", "fr", "cn"):
        paths[locale, "MisBase"] = table(root, locale, "MisBase", BASE_COLUMNS, base)
        paths[locale, "MisDictionary"] = table(root, locale, "MisDictionary", TARGET_COLUMNS, targets)
        if locale != "en":
            paths[locale, "PickItems"] = table(root, locale, "PickItems", OBJECT_COLUMNS, objects)
    return paths


def change_field(path, key, field, value):
    """Replace one numeric fixture field.

    Args:
        path: Localized numeric table.
        key: Record ID.
        field: Column name.
        value: Conflicting value to insert.
    """
    header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
    row = next(item for item in rows if int(item[0]) == key)
    row[header.index(field)] = str(value)
    path.write_text("\n".join("\t".join(item) for item in [header, *rows]) + "\n")


def test_bind_single_index_to_multiple_distinct_objects(tmp_path):
    """Keep the original object positions and require exactly three distinct pickups.

    Args:
        tmp_path: Isolated mounted resource root.
    """
    fixture_catalog(tmp_path)
    assert load_pickup_prerequisites(tmp_path, {3379: [3]}) == {
        3379: {
            "pickup_mission_id": 3379,
            "scene_class": 6,
            "targets": [
                {
                    "count": 3,
                    "objects": [
                        {"object_id": 298, "position": [10, 2.5, 6.04], "radius": 2, "seconds": 1},
                        {"object_id": 299, "position": [20, 2.5, 5], "radius": 2, "seconds": 1},
                        {"object_id": 300, "position": [30, 2.5, 5], "radius": 2, "seconds": 1},
                    ],
                }
            ],
        }
    }


def test_three_target_bindings_follow_mounted_coordinates(tmp_path):
    """Bind distinct Index groups to Tar0, Tar1 and Tar2 without relying on row order.

    Args:
        tmp_path: Isolated mounted resource root.
    """
    fixture_catalog(tmp_path)
    result = load_pickup_prerequisites(tmp_path, {328: [1, 1, 1], 3379: [3]})
    assert result[328] == {
        "pickup_mission_id": 328,
        "scene_class": 11,
        "targets": [
            {"count": 1, "objects": [{"object_id": 43, "position": [1, 2.5, 2], "radius": 2, "seconds": 2}]},
            {"count": 1, "objects": [{"object_id": 44, "position": [3, 2.5, 4], "radius": 2, "seconds": 2}]},
            {"count": 1, "objects": [{"object_id": 45, "position": [5, 2.5, 6], "radius": 2, "seconds": 2}]},
        ],
    }
    assert set(result) == {328, 3379}


@pytest.mark.parametrize(
    ("counts", "error"),
    [
        ({3379: [4]}, "Insufficient distinct pickup objects"),
        ({3379: [0]}, "explicit positive target counts"),
        ({3379: [True]}, "explicit positive target counts"),
        ({3379: []}, "explicit positive target counts"),
        ({3379: [1, 1]}, "Unsupported client-only pickup mission"),
        ({9999: [1]}, "Missing or inconsistent MisBase"),
        ({"3379": [3]}, "explicit positive target counts"),
    ],
)
def test_requires_explicit_attainable_counts(tmp_path, counts, error):
    """Refuse absent or impossible counts rather than assuming more objects or respawns.

    Args:
        tmp_path: Isolated catalog fixture.
        counts: Invalid or unattainable explicit target counts.
        error: Diagnostic identifying the invalid requirement.
    """
    fixture_catalog(tmp_path)
    with pytest.raises(ValueError, match=error):
        load_pickup_prerequisites(tmp_path, counts)


@pytest.mark.parametrize(
    ("name", "object_id", "field", "value"),
    [
        ("MisBase", 3379, "IsClientMis", 0),
        ("MisBase", 3379, "LogicType", 8),
        ("MisBase", 3379, "ScriptID", 42),
        ("MisBase", 3379, "EventTriggerID", 42),
        ("MisBase", 3379, "AutoAccept", 1),
        ("MisBase", 3379, "AutoAcceptTrigerType", 3),
        ("MisBase", 3379, "LogicID1", 1),
        ("MisDictionary", 3379, "TarNpcDataID0", 42),
        ("MisDictionary", 3379, "TarPosIsFly0", 1),
        ("MisDictionary", 3379, "TarPosZ0", 40),
        ("MisDictionary", 3379, "TarPosX1", 1),
        ("PickItems", 298, "SceneID", 11),
        ("PickItems", 298, "TriggerId", 42),
        ("PickItems", 298, "QiYuTargetID", 42),
        ("PickItems", 298, "ActionId", 42),
        ("PickItems", 298, "FlyState", 1),
        ("PickItems", 298, "PickUpRadius", 0),
        ("PickItems", 298, "PickUpTime", "nan"),
        ("PickItems", 298, "PosZ", "nan"),
        ("PickItems", 298, "Index", -1),
    ],
)
def test_rejects_unproven_pickup_metadata(tmp_path, name, object_id, field, value):
    """Fail closed on hidden conditions or invalid target and object attributes.

    Args:
        tmp_path: Isolated catalog fixture.
        name: Mounted table with changed metadata.
        object_id: Record ID to change.
        field: Numeric field conflicting with the pickup shape.
        value: Conflicting source value.
    """
    paths = fixture_catalog(tmp_path)
    for (locale, current), path in paths.items():
        if current == name:
            change_field(path, object_id, field, value)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {3379: [3]})


def test_refuses_ambiguous_target_to_index_binding(tmp_path):
    """Two separate groups cannot match the same target coordinate.

    Args:
        tmp_path: Isolated catalog fixture.
    """
    paths = fixture_catalog(tmp_path)
    for (locale, name), path in paths.items():
        if name == "PickItems":
            change_field(path, 44, "PosX", 1)
            change_field(path, 44, "PosZ", 2)
    with pytest.raises(ValueError, match="Ambiguous pickup target"):
        load_pickup_prerequisites(tmp_path, {328: [1, 1, 1]})


def test_refuses_target_groups_with_duplicate_index(tmp_path):
    """Preserve distinct Index groups for the three mounted targets.

    Args:
        tmp_path: Isolated catalog fixture.
    """
    paths = fixture_catalog(tmp_path)
    for (locale, name), path in paths.items():
        if name == "PickItems":
            change_field(path, 44, "Index", 1)
    with pytest.raises(ValueError, match="Missing or ambiguous pickup Index groups"):
        load_pickup_prerequisites(tmp_path, {328: [1, 1, 1]})


def test_requires_mission_id_not_just_trigger_reference(tmp_path):
    """A trigger reference without the actual owning mission cannot become a pickup.

    Args:
        tmp_path: Isolated catalog fixture.
    """
    paths = fixture_catalog(tmp_path)
    for (locale, name), path in paths.items():
        if name == "PickItems":
            change_field(path, 298, "MissionID", -1)
            change_field(path, 298, "TriggerMisId", 3379)
    with pytest.raises(ValueError, match="Invalid pickup object"):
        load_pickup_prerequisites(tmp_path, {3379: [3]})


@pytest.mark.parametrize("field", ["MissionID", "PickUpTime", "PickUpRadius", "PosX"])
def test_refuses_disagreement_between_available_pickup_versions(tmp_path, field):
    """Require the numeric fields to agree between every mounted PickItems table.

    Args:
        tmp_path: Isolated catalog fixture containing two PickItems versions.
        field: Numeric field to change in only one version.
    """
    paths = fixture_catalog(tmp_path)
    change_field(paths["fr", "PickItems"], 298, field, 99)
    with pytest.raises(ValueError, match="inconsistent PickItems"):
        load_pickup_prerequisites(tmp_path, {3379: [3]})


def test_refuses_duplicate_pickup_object_id(tmp_path):
    """Require exactly one record for each object identity in the mounted table.

    Args:
        tmp_path: Isolated catalog fixture.
    """
    paths = fixture_catalog(tmp_path)
    for (locale, name), path in paths.items():
        if name == "PickItems":
            line = next(row for row in path.read_text().splitlines() if row.startswith("298\t"))
            path.write_text(path.read_text() + line + "\n")
    with pytest.raises(ValueError, match="Invalid PickItems row"):
        load_pickup_prerequisites(tmp_path, {3379: [3]})


def test_refuses_cross_map_target_groups(tmp_path):
    """All targets of one server pickup prerequisite must share a map.

    Args:
        tmp_path: Isolated catalog fixture.
    """
    paths = fixture_catalog(tmp_path)
    for (locale, name), path in paths.items():
        if name == "MisDictionary":
            change_field(path, 328, "TarNpcSceneID1", 38)
    with pytest.raises(ValueError, match="requires one target scene"):
        load_pickup_prerequisites(tmp_path, {328: [1, 1, 1]})


def test_empty_selection_needs_no_mounted_inputs(tmp_path):
    """Do not load pickup tables for a profile without explicit approvals.

    Args:
        tmp_path: Empty directory representing an unused catalog.
    """
    assert load_pickup_prerequisites(tmp_path, {}) == {}


def progress_fixture(root):
    """Add the displayed counters to each mounted dictionary.

    Args:
        root: Test directory.

    Returns:
        Synthetic tables with the same maxima in each locale.
    """
    paths = fixture_catalog(root)
    for (locale, name), path in paths.items():
        if name != "MisDictionary":
            continue
        header, single, multiple = path.read_text().splitlines()
        path.write_text(
            header
            + "\tProgressText0\tProgressText1\tProgressText2\n"
            + single
            + f"\t{locale} {{0}}{{1}}/3\t\t\n"
            + multiple
            + "\t{0}{1}/1\t{0}{1}/1\t{0}{1}/1\n"
        )
    return paths


def test_bind_quantities_from_each_mounted_slot(tmp_path):
    """Use matching localized maxima and reject any local override of the counts."""
    progress_fixture(tmp_path)
    verified = load_pickup_prerequisites(tmp_path, {3379: "cdn", 328: "cdn"})
    assert [row["count"] for row in verified[3379]["targets"]] == [3]
    assert [row["count"] for row in verified[328]["targets"]] == [1, 1, 1]
    with pytest.raises(ValueError, match="counter"):
        load_pickup_prerequisites(tmp_path, {3379: [1]})


@pytest.mark.parametrize("value", ["", "{0}/2", "{0}/0", "unknown"])
def test_disagreement_cannot_lower_or_fallback_to_a_local_count(tmp_path, value):
    """Reject missing or different maxima within any one locale.

    Args:
        tmp_path: Temporary mounted catalog.
        value: Conflicting display field for one required slot.
    """
    paths = progress_fixture(tmp_path)
    change_field(paths["fr", "MisDictionary"], 328, "ProgressText1", value)
    with pytest.raises(ValueError, match="counter"):
        load_pickup_prerequisites(tmp_path, {328: [1, 1, 1]})


def test_absent_counts_need_an_explicit_fallback(tmp_path):
    """A missing counter is not proof that one object is sufficient."""
    fixture_catalog(tmp_path)
    with pytest.raises(ValueError, match="counter"):
        load_pickup_prerequisites(tmp_path, {328: "cdn"})
    assert load_pickup_prerequisites(tmp_path, {328: [1, 1, 1]})


def automatic_fixture(root):
    """Add an unconditional server predecessor to the collection catalog.

    Args:
        root: Isolated mounted resource root.

    Returns:
        Paths for the synthetic localized tables.
    """
    paths = progress_fixture(root)
    for (_, name), path in paths.items():
        if name != "MisBase":
            continue
        header, *rows = path.read_text().splitlines()
        parent = (7010, 3, 5, 0, 100, -1, -1, -1, -1, 0, 1, 1, 3379, -1)
        path.write_text(
            header
            + "\tNextMisID0\tNextMisID1\n"
            + "\n".join(row + "\t-1\t-1" for row in rows)
            + "\n"
            + "\t".join(map(str, parent))
            + "\n"
        )
        change_field(path, 3379, "AutoAccept", 1)
        change_field(path, 3379, "AutoAcceptTrigerType", 1)
        change_field(path, 3379, "AutoComit", 0)
    return paths


def test_automatic_pickup_requires_verified_unconditional_predecessor(tmp_path):
    """Admit an automatic pickup only with its known server predecessor.

    Args:
        tmp_path: Isolated catalog fixture.
    """
    automatic_fixture(tmp_path)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {3379: "cdn"})
    config = load_pickup_prerequisites(tmp_path, {3379: "cdn", 328: "cdn"}, predecessors={3379: 7010})
    assert config[3379]["targets"][0]["count"] == 3
    assert [row["object_id"] for row in config[3379]["targets"][0]["objects"]] == [298, 299, 300]
    assert len(config[328]["targets"]) == 3


@pytest.mark.parametrize(
    ("key", "field", "value"),
    [
        (3379, "AutoAcceptTrigerType", 0),
        (3379, "AutoAcceptTrigerType", 3),
        (3379, "AutoAccept", 0),
        (7010, "IsClientMis", 1),
        (7010, "NextMisID0", -1),
        (7010, "NextMisID1", 328),
        (328, "NextMisID0", 3379),
    ],
)
def test_automatic_pickup_rejects_conflicting_route(tmp_path, key, field, value):
    """Reject missing, branched or conflicting predecessor evidence.

    Args:
        tmp_path: Isolated catalog fixture.
        key: Record with modified evidence.
        field: Source field conflicting with the approved route.
        value: Conflicting field value.
    """
    for (_, name), path in automatic_fixture(tmp_path).items():
        if name == "MisBase":
            change_field(path, key, field, value)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {3379: "cdn"}, predecessors={3379: 7010})


@pytest.mark.parametrize("predecessors", [{}, {3379: 328}, {3379: True}, {328: 7010}, {3379: 0}])
def test_automatic_pickup_rejects_invalid_predecessor_approval(tmp_path, predecessors):
    """Refuse an absent, unselected or incorrectly typed predecessor.

    Args:
        tmp_path: Isolated catalog fixture.
        predecessors: Invalid local route evidence.
    """
    automatic_fixture(tmp_path)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {3379: "cdn"}, predecessors=predecessors)

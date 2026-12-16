"""Exercise the client activity catalog's scene and copy identifiers."""

import pytest
from inspect_dungeon_catalog import activity_scene_class_aliases, read_overlay


@pytest.mark.parametrize(
    ("activity_id", "platform_id", "scene_id", "copy_id"),
    [
        (15, 1, 43, 15),
        (377, 82, 434, 377),
        (378, 92, 435, 378),
        (418, 126, 477, 418),
        (564, 224, 636, 564),
    ],
)
def test_activity_class_numbers_do_not_identify_copy_rows(activity_id, platform_id, scene_id, copy_id):
    """Resolve the actual copy through the scene class on the Global JD route."""
    tables = {
        "ActivityInfo": {activity_id: {"m_TeamPlateformID": platform_id, "m_GoBtn": 1, "m_MatchBtn": 1}},
        "TeamPlatform": {platform_id: {"m_SceneID": scene_id, "m_ShowEnterScene": 1}},
        "SceneClass": {scene_id: {"m_CopySceneID": copy_id}},
        "CopyScene": {scene_id: {"m_IsOpen": 1}, copy_id: {}},
    }

    assert activity_scene_class_aliases(tables, [scene_id, 48, 86]) == [
        {
            "activity_id": activity_id,
            "team_platform_id": platform_id,
            "scene_class_id": scene_id,
            "copy_scene_id": copy_id,
            "go_button": 1,
            "match_button": 1,
            "show_enter_scene": 1,
        },
    ]


def test_battle_activity_does_not_assign_waiting_room_copy():
    """Keep the Celestial Clash battle route out of the waiting-room aliases."""
    tables = {
        "ActivityInfo": {2090: {"m_TeamPlateformID": 51, "m_GoBtn": 1, "m_MatchBtn": 1}},
        "TeamPlatform": {51: {"m_SceneID": 3508, "m_ShowEnterScene": 1}},
        "SceneClass": {3508: {"m_CopySceneID": 637}},
        "CopyScene": {636: {"m_IsOpen": 1}, 637: {}},
    }

    assert activity_scene_class_aliases(tables, [636]) == []


@pytest.mark.parametrize(
    ("table", "row_id", "header", "fields"),
    [
        ("ActivityInfo", 378, "TeamPlateformID\tGoBtn\tMatchBtn", {"TeamPlateformID": 92, "GoBtn": 1, "MatchBtn": 1}),
        ("TeamPlatform", 92, "sceneID\tShowEnterScene", {"SceneID": 435, "ShowEnterScene": 1}),
    ],
)
def test_dungeon_overlay_keeps_client_route_fields(table, row_id, header, fields):
    """Read the fields from numeric overlay rows under the corresponding binary names."""
    values = "\t".join(map(str, fields.values()))
    columns = "\t".join("int" for _ in fields)
    options = "\t".join("0" for _ in fields)
    body = f"Id\t{header}\nint\t{columns}\n0\t{options}\n#{row_id}\t{values}\n{row_id}\t{values}\n"
    base = {row_id: {f"m_{field}": 0 for field in fields}}

    entries, evidence = read_overlay(body.encode(), table, base)

    assert entries == {row_id: fields}
    assert evidence["records"] == 1

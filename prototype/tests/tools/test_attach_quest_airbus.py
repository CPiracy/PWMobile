"""Compile an AirBus choice package without replacing legacy admissions."""

import tomllib
from pathlib import Path

import pytest
import tomlkit


@pytest.fixture
def airbus_pack():
    """Use the authored branch IDs and rewards in the acceptance pack."""
    path = Path(__file__).parents[2] / "config/acceptance/quest-race-three-airbus.toml"
    return tomllib.loads(path.read_text(encoding="utf-8-sig"))


def test_airbus_choices_keep_legacy_quest_order_and_fields(airbus_pack):
    """Keep old scene access, reports, payouts and explicit null gates intact."""
    from attach_quest_airbus import attach_quests

    row = {
        "scene_class": 11,
        "npc": {"data_id": 6387, "position": [108.4, 299.18, 43.19], "radius": 0.8},
        "turn_in_npc": {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 0.8},
        "action": {"speak": True},
        "experience": 2,
        "silver": 3,
    }
    links = {720: (721, 722), 726: (727, 728), 732: (733, 734), 738: (739, 740)}
    old = [
        row | {"mission_id": key, "prerequisite_id": {"json_null": True} if key == 734 else previous}
        for key, previous in (
            (721, 719),
            (722, 721),
            (724, 722),
            (725, 724),
            (727, 725),
            (728, 727),
            (730, 728),
            (731, 730),
            (733, 731),
            (734, 0),
            (736, 734),
            (737, 736),
            (739, 737),
            (740, 739),
            (742, 740),
            (743, 742),
            (753, 743),
            (5637, 5636),
            (5640, 5636),
            (5644, 5636),
            (5645, 5636),
        )
    ]
    doc = tomlkit.document()
    doc["quest"] = old
    contacts = {
        2189: {"data_id": 5417, "position": [44.44, 300.45, 53.43], "radius": 2.0},
        2484: {"data_id": 9625, "position": [36.12, 300.45, 38.76], "radius": 2.0},
    }

    original = doc["quest"].unwrap()
    with pytest.raises(ValueError, match="2080"):
        attach_quests(doc["quest"], airbus_pack, 93, contacts, set())
    assert doc["quest"].unwrap() == original

    new, heirs = attach_quests(doc["quest"], airbus_pack, 93, contacts, {2080})
    compiled = tomllib.loads(tomlkit.dumps(doc))["quest"]
    overlap = {heir: choice for choice, pair in links.items() for heir in pair}
    assert new == [386, 720, 726, 732, 738]
    assert heirs == list(overlap)
    assert compiled[: len(old)] == [
        original | ({"choice_alternative": True, "choice_prerequisite": overlap[key]} if key in overlap else {})
        for original in old
        for key in [original["mission_id"]]
    ]
    bridge = compiled[len(old)]
    assert bridge["airbus_prerequisite"] == 4
    assert bridge["prerequisite_any_of"] == [5637, 5640, 5644, 5645]
    assert bridge["npc"] == contacts[2189]
    assert bridge["items"] == [{"item_id": 2080, "quantity": 1}]
    for menu, profession in zip(compiled[len(old) + 1 :], (9, 10, 11, 13), strict=True):
        assert menu["scene_class"] == 93 and menu["npc"] == contacts[2484]
        assert menu["prerequisite_id"] == 386 and menu["access"]["professions"] == [profession]
        left, right = links[menu["mission_id"]]
        choice = menu["action"]["choose_branch"]
        assert (choice["left_mission_id"], choice["right_mission_id"]) == (left, right)


def test_airbus_uses_source_coordinates_and_author_save_points(airbus_pack):
    """Keep airborne anchors distinct from persisted positions at both boundaries."""
    from attach_quest_airbus import riding_profile

    def node(index, scene, point):
        """Enter a single numerical fixture row with the catalog's field names."""
        return {
            "m_PathID": 5,
            "m_PathIndex": index,
            "m_SceneClassId": scene,
            **{f"m_Pos{axis}": value for axis, value in zip("XYZ", point, strict=True)},
        }

    unlock = [2020, 5637, 5640, 5644, 5645]
    tables = {
        "AirLine": {4: {"m_AirPathID": 5, "m_UnlockMisID": [-1, *unlock]}},
        "AirPath": {
            4: node(4, 93, (73.78, 300.03, 60.60)),
            2: node(2, 213, (294.5, 390, 224.9)),
            0: node(0, 592, (126.9, 410, 349.1)),
            3: node(3, 93, (6.4, 390, 209.5)),
            1: node(1, 213, (115.8, 408, 44.7)),
        },
    }
    route, classes = riding_profile(airbus_pack, tables)
    assert classes == [592, 213, 93]
    assert route["unlock_missions"] == unlock
    assert route["transfers"] == [
        {
            "scene_class": 213,
            "position": [113.75, 299.26, 45.25],
            "radius": 2.0,
            "min_travel_ms": 3000,
            "next_index": 1,
            "checkpoint_position": [126.9, 410, 349.1],
            "resume_position": [115.8, 408, 44.7],
        },
        {
            "scene_class": 93,
            "position": [6.4, 253.73, 209.5],
            "radius": 2.0,
            "min_travel_ms": 5400,
            "next_index": 3,
            "checkpoint_position": [294.5, 390, 224.9],
            "resume_position": [6.4, 390, 209.5],
        },
    ]
    assert route["arrival"] == {
        "position": [73.78, 300.04, 60.60],
        "radius": 2.0,
        "min_travel_ms": 7000,
        "last_index": 4,
    }


def test_airbus_contacts_extend_configured_scene_without_replacing_settings():
    """Keep authored placement, recovery and existing actors when the destination is inline."""
    from attach_quest_airbus import append_scene_profiles

    previous_npc = {"server_id": 5190, "data_id": 111, "position": [60, 300.04, 90], "level": 9, "force": 3}
    new_npc = {"server_id": 2189, "data_id": 5417, "position": [44.44, 300.45, 53.43], "level": 10, "force": 1}
    existing = {
        "class_id": 93,
        "spawn": [74, 300.04, 60],
        "ground_poles": "airbus.poles",
        "move_speed": 3.6,
        "safe_point_fallback": [74.5, 300.04, 60],
        "npcs": [previous_npc],
    }
    doc = tomlkit.document()
    doc["profiles"] = {"scene": {"class_id": 91}, "extra_scene": [existing]}
    append_scene_profiles(doc["profiles"], [{"class_id": 93, "spawn": [1, 2, 3], "npcs": [new_npc]}])
    assert tomllib.loads(tomlkit.dumps(doc))["profiles"]["extra_scene"] == [
        existing | {"npcs": [previous_npc, new_npc]}
    ]

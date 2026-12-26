"""Use the mission's own interaction request for ordered private puzzle stations."""

import pytest

from pwm.game.global_missions import parse_missions

SOURCE = 11
CONTACT = {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 0.8}


def puzzle(key, parent, room, *, timed=False):
    """Provide an actual mission whose local station ID is its own ID."""
    stations = [
        {"position": [66.06, 37.65, 23.0], "radius": 0.55, "seconds": 3 if timed else 0},
        {"position": [64.06, 37.65, 23.0], "radius": 0.55, "seconds": 7 if timed else 0},
    ]
    return {
        "mission_id": key,
        "prerequisite_id": parent,
        "scene_class": SOURCE,
        "npc": CONTACT,
        "turn_in_npc": CONTACT,
        "action": {"arrival_scene": room},
        "area_in_arrival": True,
        "area_prerequisite": {"area_mission_id": key, "scene_class": room, "areas": stations},
    }


@pytest.mark.parametrize(
    ("key", "parent", "room", "timed"),
    [(4339, 4338, 479, False), (4340, 4339, 479, True), (4341, 4340, 479, False), (4348, 4347, 478, False)],
)
def test_owned_station_trial_uses_its_own_mission_id(key, parent, room, timed):
    """Each authored puzzle retains its native room and identifies its own request."""
    rules = [
        {
            "mission_id": parent,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "action": {"complete_on_accept": True},
        },
        puzzle(key, parent, room, timed=timed),
    ]
    quest = parse_missions(rules)[key]
    assert quest.arrival_station_activity
    assert quest.area_after_entry
    assert quest.manual_arrival_report
    assert quest.arrival_scene == room
    assert [stop.seconds for stop in quest.area_prerequisite.areas] == ([3, 7] if timed else [0, 0])


@pytest.mark.parametrize("change", [{"can_abandon": True}, {"area_in_arrival": False}, {"turn_in_on_return": True}])
def test_owned_station_trial_rejects_an_unrelated_receipt_path(change):
    """A local station cannot reuse a public, automatic or abandoned attempt."""
    first = {"mission_id": 4338, "scene_class": SOURCE, "npc": CONTACT, "action": {"complete_on_accept": True}}
    with pytest.raises(ValueError):
        parse_missions([first, puzzle(4339, 4338, 479) | change])


def test_last_station_can_open_the_configured_battle_without_leaving():
    """An automatic station result can admit a child in the same private scene."""
    first = {"mission_id": 4981, "scene_class": SOURCE, "npc": CONTACT, "action": {"complete_on_accept": True}}
    entrance = puzzle(4982, 4981, 660) | {"auto_report_stations": True, "auto_accept_next": 4983}
    battle = {
        "mission_id": 4983,
        "prerequisite_id": 4982,
        "scene_class": 660,
        "npc": None,
        "action": {"loot": {"npc_data_id": 9256, "count": 8, "per_defeat": 1}},
        "turn_in_on_defeat": True,
    }
    mission = parse_missions([first, entrance, battle])[4982]
    assert mission.arrival_station_activity
    assert mission.auto_report_stations
    assert mission.auto_accept_next == 4983
    assert not mission.manual_arrival_report

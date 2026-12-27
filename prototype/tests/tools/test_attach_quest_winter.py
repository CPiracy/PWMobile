"""Keep seasonal combat tied to the native scene, roster and release constraints."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from attach_quest_winter import WinterRoster, WinterTrials, admission, encounter_binding

from pwm.config.base import read_profile_document

PACK = read_profile_document(Path(__file__).parents[2] / "config/acceptance/quest-winter-trials.toml")


def test_roster_validates_templates_and_locations_before_reserving_an_enemy():
    """Keep admission hosts friendly and prevent mission IDs or occupants overlapping in a room."""
    room = SimpleNamespace(class_id=419, npcs=())
    actors = {20542: {"ForceId": "1", "Level": "1"}, 20543: {"ForceId": "2", "Level": "20", "CombatNPC": "1"}}
    roster = WinterRoster(74_200_000, [room], actors)
    origin = (12.0, 325.0, 27.0)
    there = (13.0, 325.0, 28.0)
    roster.place(7751, 0, room, 20542, origin)
    for slot, model, point in [(0, 20543, there), (1, 20543, origin), (1, 20542, there), (16, 20543, there)]:
        with pytest.raises(ValueError, match="7751"):
            roster.place(7751, slot, room, model, point, 36)
    assert not roster.targets
    actor = roster.place(7751, 1, room, 20543, there, 36)
    assert [row.server_id for row in roster.actors[419]] == [actor - 1, actor]
    assert roster.targets == [
        {"scene_class": 419, "server_id": actor, "hp": 36, "experience": 0, "requires_mission": 7751}
    ]


def test_winter_layers_share_unique_assignments():
    """Reject duplicate invitations, rooms and shifted participant counts."""
    pack = WinterTrials.model_validate(PACK)
    assert pack.ids == {7737, 7739, 7745, 7751, 7756, 7757, 7758, 7792}
    for path in ("id", "room"):
        rooms = [dict(row) for row in PACK["episodes"]]
        rooms[1][path] = rooms[0][path]
        with pytest.raises(ValueError, match="unique"):
            WinterTrials.model_validate(PACK | {"episodes": rooms})
    with pytest.raises(ValueError, match="unique"):
        WinterTrials.model_validate(PACK | {"dig": PACK["dig"] | {"id": 7757}})


def test_season_does_not_replace_a_native_prerequisite_or_change_its_category():
    """Validate mission links and minimum level before applying the winter calendar."""
    source = {"AutoAccept": "0", "AutoComit": "0", "LogicID1": "-1", "LogicID2": "-1"}
    rule = {"m_LowLevel": 20, "m_IsLoop": 1}
    link = (False, {}, (8, 2))
    assert admission(7737, 2, source, link, rule) == 20
    for changes in ({"m_IsLoop": 0}, {"m_PreMisIDAnd": [-1, 12]}, {"m_LowLevel": 0}):
        with pytest.raises(ValueError, match="7737"):
            admission(7737, 2, source, link, rule | changes)
    for wrong in ((False, {1: 7738}, (8, 2)), (True, {}, (8, 2)), (False, {}, (8, 7))):
        with pytest.raises(ValueError, match="7737"):
            admission(7737, 2, source, wrong, rule)


def test_rabbit_contact_is_distinct_from_the_creatures_inside():
    """Bind the host to the entrance and the enemy to the native progress marker."""
    episode = next(e for e in WinterTrials.model_validate(PACK).episodes if e.id == 7751)
    route = {
        "m_SceneID": 419,
        "m_EnterSceneID": 6,
        "m_EnterNpcDataID": 20542,
        "m_EnterNpcIsFly": 0,
        "m_EnterPosX": 281.23,
        "m_EnterPosY": 300.07,
        "m_EnterPosZ": 286.67,
    }
    marker = {
        "TarNpcDataID0": "20543",
        "TarNpcSceneID0": "6",
        "TarPosIsFly0": "0",
        "TarPosX0": "281.23",
        "TarPosY0": "300.07",
        "TarPosZ0": "286.67",
    }
    assert encounter_binding(episode, route, marker) == (20542, (281.23, 300.07, 286.67))
    for changes in ({"m_SceneID": 420}, {"m_EnterSceneID": 11}, {"m_EnterPosX": 0}, {"m_EnterNpcDataID": 20543}):
        with pytest.raises(ValueError, match="7751"):
            encounter_binding(episode, route | changes, marker)
    with pytest.raises(ValueError, match="7751"):
        encounter_binding(episode, route, marker | {"TarNpcDataID0": "20549"})

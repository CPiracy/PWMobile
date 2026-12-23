"""Validate opt-in mounted portal rules."""

import pytest
from pydantic import ValidationError

from pwm.config.mission_rules import Rule


@pytest.mark.parametrize("fields", [{}, {"client_steps": [23], "area_action": True}])
def test_portal_rule_accepts_explicit_arrival(fields):
    """Allow a checked portal with an optional mounted action."""
    rule = Rule(limit_id=10, logic_id=11, mission_id=24, action={"arrival_scene": 90}, portal_entry=True, **fields)
    assert rule.portal_entry


@pytest.mark.parametrize(
    "fields",
    [
        {"open_at_npc": True},
        {"prerequisite_id": 22},
        {"script_id": 5},
        {"event_id": 24},
        {"client_steps": [23]},
        {"client_steps": [23], "area_action": True, "area_radius": 0.5},
        {"area_action": True},
        {"client_steps": [22, 23], "area_action": True},
        {"automatic_from": [{"mission_id": 22, "column": "NextMisID0"}]},
        {"move_recipient": True},
    ],
)
def test_portal_rule_rejects_competing_admission(fields):
    """Refuse competing entry routes and locally supplied action radii."""
    with pytest.raises(ValidationError):
        Rule(limit_id=10, logic_id=11, mission_id=24, action={"arrival_scene": 90}, portal_entry=True, **fields)


def test_area_action_requires_portal_rule():
    """Reject an area request without an explicit consumer."""
    with pytest.raises(ValidationError):
        Rule(limit_id=10, logic_id=11, mission_id=24, action={"arrival_scene": 90}, client_steps=[23], area_action=True)


@pytest.mark.parametrize("has_step", [False, True])
@pytest.mark.parametrize(
    "problem", [None, "inactive_parent", "automatic_parent", "competing_link", "bad_portal", "wrong_exit"]
)
def test_load_portal_arrival(tmp_path, monkeypatch, has_step, problem):
    """Keep exact catalog routes and numeric validation in the portal loader."""
    from types import SimpleNamespace

    from pwm.config import mission_rules as loader

    mission_id, parent_id, step_id, successor, city, destination = 24, 22, 23, 25, 92, 93
    parent_next = step_id if has_step else mission_id
    catalog = {
        parent_id: (False, {"NextMisID0": parent_next}, (3, 3)),
        step_id: (True, {"NextMisID0": mission_id} if has_step else {}, (3, 14)),
        mission_id: (False, {"NextMisID0": successor}, (3, 7)),
        successor: (False, {}, (3, 5)),
    }
    if problem == "competing_link":
        catalog[parent_id][1]["NextMisID1"] = successor
    placement = {
        "AceptNpcSceneID": str(city),
        "AceptNpcDataID": "16",
        "AceptIsFly": "0",
        "ComitNpcSceneID": "-1",
        "ComitNpcDataID": "-1",
        "ComitIsFly": "-1",
        "TarNpcSceneID0": str(city),
        "TarNpcDataID0": "16",
        "TarPosIsFly0": "0",
    }
    for axis, value in zip("XYZ", (1, 2, 3), strict=True):
        placement.update({f"AceptPos{axis}": str(value), f"ComitPos{axis}": "-1", f"TarPos{axis}0": str(value)})
    row = dict(
        LimitID="10",
        LogicID0="11",
        LogicID1="-1",
        LogicID2="-1",
        BonusID="75",
        ScriptID="-1",
        EventTriggerID="-1",
        AutoAccept="0",
        AutoComit="1",
        IsCanAbandon="1",
    )
    tables = loader.MissionTables(catalog, {mission_id: row}, {mission_id: placement}, {16: {}})
    rule = Rule(
        limit_id=10,
        logic_id=11,
        mission_id=mission_id,
        action={"arrival_scene": destination},
        portal_entry=True,
        **({"client_steps": [step_id], "area_action": True} if has_step else {}),
    )
    parent = {
        "mission_id": parent_id,
        "scene_class": city,
        "start_professions": [1],
        "prerequisite_id": None,
        "turn_in_npc": {"data_id": 9, "position": [2, 2, 3], "radius": 1},
        "action": {"speak": True},
    }
    if problem == "automatic_parent":
        parent["auto_accept_next"] = mission_id
    quests = [] if problem == "inactive_parent" else [parent]
    giver = {"data_id": 16, "position": [1, 2, 3], "radius": 1}
    area = {
        "area_mission_id": step_id,
        "scene_class": city,
        "areas": [{"position": [2, 2, 3], "radius": 0.5, "seconds": 2}],
    }
    calls = []

    def areas(root, routes, *, catalog):
        """Return verified source areas while checking the loader inputs."""
        assert routes == ({mission_id: (parent_id, step_id)} if has_step else {})
        if problem == "competing_link":
            raise ValueError("Ambiguous mounted area route")
        return {mission_id: area} if has_step else {}

    def portal(root, key, source, target, *, catalog):
        """Require the loader to call the shared source validator with exact IDs."""
        calls.append((key, source, target))
        if problem == "bad_portal":
            raise ValueError("Incompatible mounted portal entry")

    def scene_entry(*args):
        """Allow the grounded entries in this scene fixture."""
        return True

    source = SimpleNamespace(
        arrival_only=False,
        supports_public_return=True,
        require_ground_contact=True,
        spawn=(1, 2, 3),
        ground_profile=None,
        accepts_entry_position=scene_entry,
    )
    target = SimpleNamespace(
        arrival_only=True,
        require_ground_contact=True,
        npcs=(),
        mission_portals=(),
        exit_to=city if problem != "wrong_exit" else 91,
        spawn=(4, 5, 6),
        exit_position=None,
        ground_profile=None,
        accepts_entry_position=scene_entry,
    )
    scenes = {city: source, destination: target}
    monkeypatch.setattr(loader, "load_area_prerequisites", areas)
    monkeypatch.setattr(loader, "validate_portal_arrival", portal)
    monkeypatch.setattr(
        loader,
        "localized_rows",
        lambda *args: {
            destination: {
                "Type": "2",
                "CopySceneID": "1",
                "SourceSceneClass": "-1",
                "Entry_x": "4",
                "Entry_y": "5",
                "Entry_z": "6",
            }
        },
    )
    monkeypatch.setattr(loader, "contact", lambda *args, **kwargs: giver)
    if problem:
        with pytest.raises(ValueError):
            loader.load_continuations(
                tmp_path,
                {(10, mission_id): rule},
                {"75": {"experience": 1, "silver": 2}},
                quests,
                scenes,
                tables=tables,
            )
        return
    [raw] = loader.load_continuations(
        tmp_path, {(10, mission_id): rule}, {"75": {"experience": 1, "silver": 2}}, quests, scenes, tables=tables
    )
    assert calls == [(mission_id, city, destination)]
    assert raw["action"] == {"arrival_scene": destination}
    assert raw["npc"] == giver and "turn_in_npc" not in raw
    assert raw["prerequisite_any_of"] == [parent_id]
    assert raw["can_abandon"] is True
    assert raw.get("area_prerequisite") == (area if has_step else None)

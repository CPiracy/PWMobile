"""Compile hosted quest actions with their existing admissions and contacts."""

from types import SimpleNamespace

import attach_quest_stations as stations
import pytest

from pwm.game.global_game import SceneNpc


@pytest.mark.parametrize("gate", ({"prerequisite_id": 10}, {"prerequisite_any_of": [10, 11]}))
def test_world_reset_station_keeps_the_entry_gate_and_profession(monkeypatch, gate):
    contact = SceneNpc(200, 30, (0.0, 0.0, 0.0), 1, 1)
    scene = SimpleNamespace(
        class_id=11, spawn=contact.position, npcs=(contact,), require_ground_contact=True, arrival_only=False
    )
    monkeypatch.setattr(stations, "contact_point", lambda scene, origin, npc, radius: npc.position)
    access = {"professions": [7]}
    wait = {"action": {"next_world_reset": True}, "experience": 0, "silver": 2, "access": access}
    policy = {
        "mission_count": 2,
        "chains": [
            {
                **gate,
                "scene_class": 11,
                "contact": 200,
                "contact_radius": 0.8,
                "steps": [dict(wait, mission_id=12), dict(wait, mission_id=13)],
            }
        ],
    }

    first, second = stations.build_station_quests(policy, {11: scene})
    assert {key: first[key] for key in gate} == gate
    assert second["prerequisite_id"] == 12
    assert first["access"] == second["access"] == access
    assert first["action"] == second["action"] == {"next_world_reset": True}


@pytest.mark.parametrize("problem", [None, "server", "branch", "cycle", "orphan", "wrong_type", "mixed_root"])
def test_calendar_reports_require_every_client_path_to_join_the_last_paid_step(problem):
    """Keep both profession paths and reject a bypass or an unfinished client detour."""
    catalog = {
        1962: (False, {"NextMisID0": 7900}, (2, 13)),
        7900: (True, {"NextMisID0": 7939}, (14, 5)),
        7939: (False, {"NextMisID0": 7844}, (14, 19)),
        7844: (True, {"NextFirstMisID0": 7845, "NextSecondMisID0": 7846}, (14, 3)),
        7845: (True, {"NextMisID0": 7850}, (14, 5)),
        7846: (True, {"NextMisID0": 7850}, (14, 5)),
        7850: (True, {"NextMisID0": 7944}, (14, 3)),
        7944: (False, {}, (14, 19)),
    }
    if problem == "server":
        catalog[7845] = (False, catalog[7845][1], (14, 5))
    elif problem == "branch":
        del catalog[7844][1]["NextSecondMisID0"]
        del catalog[7846]
    elif problem == "cycle":
        catalog[7850][1]["NextMisID1"] = 7845
    elif problem == "orphan":
        catalog[7939][1].clear()
    elif problem == "wrong_type":
        catalog[7944] = (False, {}, (14, 5))
    elif problem == "mixed_root":
        catalog[1962][1]["NextMisID1"] = 7846
    policy = {
        "prerequisite_id": 1962,
        "reports": [7939, 7944],
        "profession_paths": 2,
        "silver": 2,
    }
    if problem:
        with pytest.raises(ValueError):
            stations.calendar_steps(policy, catalog)
    else:
        steps = stations.calendar_steps(policy, catalog)
        assert [step["mission_id"] for step in steps] == [7939, 7944]
        assert all(step["action"] == {"next_world_reset": True} and step["experience"] == 0 for step in steps)

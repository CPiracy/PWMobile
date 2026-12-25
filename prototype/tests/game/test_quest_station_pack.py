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

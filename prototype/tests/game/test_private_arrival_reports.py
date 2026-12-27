"""Check route-scoped private hunts and separated movement reports."""

import struct
from dataclasses import replace

import pytest

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import parse_mission, validate_arrival_defeat, validate_arrival_walk
from pwm.game.navigation import PoleGrid

ROOM = 185
CONTACT = {"data_id": 7003, "position": [2.25, 2.5, 0.25], "radius": 0.2}
OBJECTIVE = {
    "mission_id": 84,
    "prerequisite_id": 83,
    "scene_class": ROOM,
    "arrival_route": 83,
    "npc": None,
    "turn_in_npc": CONTACT,
}
WALK = {**OBJECTIVE, "arrival_report": True, "action": {"position": [1.25, 2.5, 0.25], "radius": 0.2}}
TARGET = {"npc_data_id": 7001, "per_defeat": 1, "count": 2}
HUNT = {**OBJECTIVE, "action": {"loot": TARGET}}


@pytest.mark.parametrize(
    "change",
    [
        {"turn_in_npc": {**CONTACT, "scene_class": 11}},
        {"npc": {**CONTACT, "scene_class": 11}},
        {"action": {"loot": {**TARGET, "personal_targets": True}}},
        {"action": {"loot": {**TARGET, "per_defeat": 2}}},
        {"can_abandon": True},
    ],
)
def test_private_hunt_disallows_foreign_contacts_and_open_credit(change):
    """Refuse cross-map credit, personal field targets or multi-credit kills."""
    with pytest.raises(ValueError):
        parse_mission(HUNT | change, None)


@pytest.mark.parametrize("record, check", [(HUNT, validate_arrival_defeat), (WALK, validate_arrival_walk)])
def test_private_delivery_requires_a_friendly_actor_on_the_correct_floor(record, check):
    """Prove that a private action cannot be published without a usable local report."""
    quest = parse_mission(record, None)
    npc = SceneNpc(604, 7003, tuple(CONTACT["position"]), 1, 1)
    cell = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 950, 900)
    floor = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 4.0, 0.5, 0.0, 8, 1) + cell * 8)
    room = Scene(
        ROOM, (0.25, 2.5, 0.25), arrival_only=True, exit_to=11, npcs=(npc,), ground=floor, require_ground_contact=True
    )
    check(quest, {ROOM: room})
    for actors in ((), (replace(npc, force=3),), (replace(npc, position=(2.25, 9.5, 0.25)),)):
        with pytest.raises(ValueError, match="contact"):
            check(quest, {ROOM: replace(room, npcs=actors)})

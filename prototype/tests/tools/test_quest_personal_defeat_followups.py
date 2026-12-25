"""Verify prerequisite admission for checked personal defeats."""

from types import SimpleNamespace

import attach_quest_defeats as defeats
import pytest

from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions


def test_personal_defeat_retains_a_local_mounted_prerequisite(monkeypatch):
    """Keep the old mission and gate the new personal targets behind its same-scene report."""
    giver = SceneNpc(20001, 1, (0, 0, 0), 1, 1)
    scene = SimpleNamespace(
        class_id=11,
        npcs=(giver,),
        spawn=giver.position,
        ground=SimpleNamespace(resolve_entry=tuple),
        require_ground_contact=True,
        supports_public_return=True,
        move_speed=4,
    )
    contact = {"data_id": giver.data_id, "position": list(giver.position), "radius": 0.8}
    prior = {"mission_id": 60, "scene_class": 11, "npc": contact, "action": {"speak": True}}
    previous = parse_missions([prior])
    row = {
        "mission_id": 61,
        "scene_class": 11,
        "contact": giver.server_id,
        "opponent": 10,
        "count": 2,
        "anchor": [10, 0, 0],
        "experience": 2,
        "silver": 3,
        "prerequisite_id": 60,
    }
    policy = {
        "encounters": [row],
        "mission_count": 1,
        "slots_per_mission": 3,
        "actor_base": 20_000,
        "spawn_radius": 2,
        "spawn_spacing": 1,
        "opponent_hp": 40,
        "opponent_level": 1,
    }

    def dry_walk(_scene, start, area, **_kwargs):
        """Use distinct synthetic endpoints to check route compilation."""
        return [] if start == area.position else [area.position]

    monkeypatch.setattr(defeats, "route_to", dry_walk)
    monkeypatch.setattr(defeats, "contact_point", lambda _scene, _start, actor, _radius: actor.position)
    monkeypatch.setattr(defeats, "dry_step", lambda *_: True)
    native, actors, targets, _ = defeats.build_encounters(policy, {11: scene}, previous)
    combined = parse_missions([prior, *native])
    actual = combined[61]
    assert combined[60] == previous[60]
    assert actual.prerequisites == (60,)
    assert actual.loot.personal_targets and actual.loot.count == 2
    assert {actor.server_id for actor in actors[11]} == {target["server_id"] for target in targets}
    assert all(target["requires_mission"] == 61 for target in targets)
    with pytest.raises(ValueError, match="mounted public prerequisite"):
        defeats.build_encounters(policy, {11: scene}, {})

"""Check the geometry of the complete synthetic trade family without enabling it."""

import struct
from dataclasses import replace

import pytest
from quest_trade_routes import audit_trade_routes
from test_compile_quest_trade_plan import compile_plan
from test_compile_quest_trade_plan import inputs as inputs

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.navigation import PoleGrid


def world(inputs, *, cross=False, gap=False, wall=False, water=False):
    """Place the ten exact peaceful reports on mapped public ground."""
    _, source, _, _, _ = inputs
    for variant in source.values():
        for index, step in enumerate(variant["steps"]):
            for field, offset in (("giver", index), ("recipient", (index + 1) % 10)):
                contact = step[field]
                contact.update(
                    scene_id=4 + (offset % 2 if cross else 0),
                    position=[offset + 0.25 if wall or water else (offset + 0.5) * 0.5, 2.5, 0.25],
                    radius=0.1,
                )
    plan = compile_plan(inputs)
    width = 20 if wall or water else 10
    cells = [struct.pack("<IBBHH", 0, 1, 0, 250, 200)] * width
    if gap:
        cells[4] = struct.pack("<IBB", 0, 0, 0)
    if wall:
        cells[1] = struct.pack("<IBB", 0, 0, 0)
    if water:
        cells[1] = struct.pack("<IBBHH", 0, 0, 1, 250, 150)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, width * 0.5, 0.5, 10.0, width, 1) + b"".join(cells))
    scenes = {}
    for key in (4, 5) if cross else (4,):
        actors = tuple(
            SceneNpc(index + 1, step.giver.npc_id, tuple(step.giver.position), 1, 1)
            for index, step in enumerate(plan.variants[0].steps)
            if step.giver.scene_id == key
        )
        scenes[key] = Scene(
            key, (0.25, 2.5, 0.25), npcs=actors, ground=ground, require_ground_contact=True, allow_pole_swim=water
        )
    return plan, scenes


def test_all_four_routes_keep_checked_actors_and_a_continuous_witness(inputs):
    """Produce forty verified steps and reuse the actual prior endpoint, not a teleport."""
    plan, scenes = world(inputs)
    result = audit_trade_routes(plan, scenes)
    assert result["summary"] == {"walk_verified": 40}
    assert result["ready_variants"] == [31, 51, 71, 91]
    assert result["blocked_variants"] == []
    for offset in range(0, 40, 10):
        steps = result["steps"][offset : offset + 10]
        assert all(row["chain_reachable"] for row in steps)
        assert all(row["giver"]["actor_server_id"] > 0 and row["recipient"]["actor_server_id"] > 0 for row in steps)
        assert all(before["endpoint"] == after["start"] for before, after in zip(steps, steps[1:]))
        assert steps[0]["walk_steps"] > 0


@pytest.mark.parametrize(
    "problem, reason",
    [
        ("missing", "npc_missing"),
        ("wrong_position", "npc_position_mismatch"),
        ("ambiguous", "npc_ambiguous"),
        ("hostile", "npc_not_peaceful"),
    ],
)
def test_bad_contact_has_priority_and_keeps_cross_scene_requirement(inputs, problem, reason):
    """Retain the contact failure independently from unavailable public travel."""
    plan, scenes = world(inputs, cross=True)
    original = scenes[4]
    actor, *others = original.npcs
    if problem == "wrong_position":
        others.append(replace(actor, position=(0.75, 2.5, 0.25)))
    elif problem == "ambiguous":
        others += [actor, replace(actor, server_id=99)]
    elif problem == "hostile":
        others.append(replace(actor, force=2))
    scenes[4] = replace(original, npcs=tuple(others))
    report = audit_trade_routes(plan, scenes)
    first = report["steps"][0]
    assert first["status"] == "contact_unverified"
    assert first["giver"]["status"] == reason
    assert first["requires_public_transition"] is True
    assert first["recipient"]["actor_server_id"] == 2
    assert report["ready_variants"] == []


def test_trade_walk_rejects_a_second_actor_even_at_a_different_position(inputs):
    """Keep dry-run and runtime merchant uniqueness checks consistent."""
    plan, scenes = world(inputs)
    city = scenes[4]
    second = replace(city.npcs[0], server_id=96, position=city.npcs[5].position)
    scenes[4] = replace(city, npcs=(*city.npcs, second))
    result = audit_trade_routes(plan, scenes)
    assert result["steps"][0]["giver"]["status"] == "npc_ambiguous"
    assert not result["ready_variants"]


def test_cross_scene_mission_portal_never_proves_general_public_travel(inputs):
    """Do not use an unrelated mission portal or guess an intercity transition."""
    plan, scenes = world(inputs, cross=True)
    scenes[4] = replace(
        scenes[4],
        mission_portal={
            "portal_id": 9,
            "mission_id": 999,
            "source": [0.25, 2.5, 0.25],
            "radius": 0.1,
            "destination": [0.75, 2.5, 0.25],
            "destination_scene": 5,
        },
    )
    result = audit_trade_routes(plan, scenes)
    assert result["summary"] == {"public_transition_unverified": 40}
    assert all(step["giver"]["actor_server_id"] and step["requires_public_transition"] for step in result["steps"])
    assert not result["ready_variants"]


def test_missing_ground_and_unreachable_prefix_do_not_adjust_points(inputs):
    """Diagnose absent terrain and stop marking the chain reachable beyond its first failure."""
    plan, scenes = world(inputs, gap=True)
    result = audit_trade_routes(plan, scenes)
    step = result["steps"][3]
    assert step["recipient"]["status"] == "contact_ground_unverified"
    assert not step["chain_reachable"]
    assert all(not row["chain_reachable"] for row in result["steps"][3:10])
    assert result["steps"][5]["status"] == "walk_verified"
    assert not result["ready_variants"]


@pytest.mark.parametrize("water", [False, True])
def test_contacts_on_both_sides_of_barrier_are_not_a_walk(inputs, water):
    """Two healthy NPC contacts cannot establish passage through a gap or swim-only water."""
    plan, scenes = world(inputs, wall=not water, water=water)
    result = audit_trade_routes(plan, scenes)
    first = result["steps"][0]
    assert first["giver"]["status"] == first["recipient"]["status"] == "verified"
    assert first["status"] == "walk_unverified" and not first["chain_reachable"]
    assert result["steps"][1]["status"] == "walk_verified"
    assert not result["steps"][1]["chain_reachable"]


def test_trade_search_goes_around_a_submerged_floor(inputs):
    """Keep dry walking possible when the shortest route follows a river bed.

    Args:
        inputs: Ten nearby merchant contacts in one public scene.
    """
    plan, scenes = world(inputs, water=True)
    dry = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    bed = struct.pack("<IBBHHHH", 0, 1, 1, 250, 200, 300, 250)
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 10.0, 1.0, 10.0, 20, 2)
    ground = PoleGrid(header + dry * 2 + bed + dry * 37)
    scenes[4] = replace(scenes[4], ground=ground)
    result = audit_trade_routes(plan, scenes)
    first = result["steps"][0]
    assert first["status"] == "walk_verified"
    assert any(point[2] == 0.75 for point in first["waypoints"])
    assert not any(ground.in_water(point) for point in first["waypoints"])


def test_missing_destination_scene_is_reported_as_contact_failure(inputs):
    """The cross-scene requirement remains explicit with the missing actual contact."""
    plan, scenes = world(inputs, cross=True)
    scenes.pop(5)
    result = audit_trade_routes(plan, scenes)
    assert result["steps"][0]["giver"]["actor_server_id"] == 1
    assert result["steps"][0]["recipient"]["status"] == "scene_unconfigured"
    assert result["steps"][0]["status"] == "contact_unverified"
    assert result["steps"][0]["requires_public_transition"]

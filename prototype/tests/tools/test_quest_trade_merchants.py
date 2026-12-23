"""Verify author-owned trade world construction from exact catalog and loaded actor evidence."""

import csv
import struct
from dataclasses import replace

import pytest
from compile_quest_trade_plan import TradePlan
from quest_trade_merchants import prepare_trade_merchants
from test_compile_quest_trade_plan import inputs as inputs
from test_quest_trade_routes import world

from pwm.config.mission_trade_cycle import TradeCycle
from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid

FIRST = 2000


def catalog(root, plan, *, patch=None):
    """Write localized agreeing author fixture NPC metadata for the exact ten contacts."""
    rows = []
    for step in plan.variants[0].steps:
        contact = step.giver
        row = dict(
            Id=contact.npc_id,
            Level=1,
            ForceId=1,
            DialogRadius=contact.radius,
            NpcType=0,
            CombatNPC=0,
            IsBoss=0,
            ScriptID=-1,
            SkillstrategyIndex=-1,
            MissionNpcFlag=0,
        )
        if patch and contact.npc_id == plan.variants[0].steps[0].giver.npc_id:
            row.update(patch)
        rows.append(row)
    for language in ("CN", "EN"):
        path = root / "UpdateResPackage" / "ResData" / language / "Table/NpcAttr_JD.txt"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)


def move_contact(plan, npc_id, *, position=None, radius=None):
    """Make an independent coherent synthetic plan with an alternate source point."""
    document = plan.model_dump()
    for variant in document["variants"]:
        for step in variant["steps"]:
            for field in ("giver", "recipient"):
                contact = step[field]
                if contact["npc_id"] == npc_id:
                    if position is not None:
                        contact["position"] = list(position)
                    if radius is not None:
                        contact["radius"] = radius
    return TradePlan.model_validate(document)


def test_create_only_missing_exact_public_merchants(inputs):
    """Allocate stable IDs in first-variant order, preserve inputs, and return a concrete cycle."""
    root = inputs[0]
    plan, scenes = world(inputs, cross=True)
    catalog(root, plan)
    empty = {key: replace(scene, npcs=()) for key, scene in scenes.items()}
    original = plan.model_dump()
    cycle, updated = prepare_trade_merchants(root, plan, empty, first_server_id=FIRST)
    assert type(cycle) is TradeCycle
    assert cycle.model_dump() == plan.model_dump(include=set(TradeCycle.model_fields))
    assert plan.model_dump() == original
    assert all(not scene.npcs for scene in empty.values())
    assert updated is not empty
    actors = {npc.data_id: (key, npc) for key, scene in updated.items() for npc in scene.npcs}
    assert len(actors) == 10
    for index, step in enumerate(cycle.variants[0].steps):
        giver = step.giver
        scene_id, actor = actors[giver.npc_id]
        assert scene_id == giver.scene_id and actor.server_id == FIRST + index
        assert actor.position == tuple(giver.position) and actor.level == actor.force == 1
    assert all(scene.ground is empty[key].ground for key, scene in updated.items())


def test_keep_existing_same_xz_actor_and_normalize_every_contract_reference(inputs):
    """Reuse a single existing checked same-surface actor instead of creating a duplicate."""
    root = inputs[0]
    plan, scenes = world(inputs)
    actor = scenes[4].npcs[6]
    expected = (actor.position[0], actor.position[1] + 0.32, actor.position[2])
    plan = move_contact(plan, actor.data_id, position=expected, radius=1)
    catalog(root, plan)
    original = plan.model_dump()
    origin = {4: replace(scenes[4], npcs=(actor,))}
    cycle, updated = prepare_trade_merchants(root, plan, origin, first_server_id=FIRST)
    assert plan.model_dump() == original and origin[4].npcs == (actor,)
    assert len(updated[4].npcs) == 10
    assert next(item for item in updated[4].npcs if item.data_id == actor.data_id) is actor
    references = [
        contact
        for variant in cycle.variants
        for step in variant.steps
        for contact in (step.giver, step.recipient)
        if contact.npc_id == actor.data_id
    ]
    assert len(references) == 8
    assert all(tuple(contact.position) == actor.position and contact.radius == 1 for contact in references)
    assert {item.server_id for item in updated[4].npcs} == set(range(FIRST, FIRST + 10)) - {FIRST + 6} | {
        actor.server_id
    }


@pytest.mark.parametrize(
    "problem",
    [
        "radius",
        "force",
        "combat",
        "level",
        "other_map",
        "other_xz",
        "ambiguous",
        "collision",
        "no_scene",
        "no_ground",
        "source_off_surface",
        "missing_locale",
    ],
)
def test_refuse_inconsistent_actor_or_scene_without_mutation(inputs, problem):
    """A different actor, floor or source attribute cannot authorize world construction."""
    root = inputs[0]
    plan, scenes = world(inputs, cross=True)
    original_actor = scenes[4].npcs[0]
    scenes = {key: replace(scene, npcs=()) for key, scene in scenes.items()}
    patch = {"radius": {"DialogRadius": 2}, "force": {"ForceId": 2}, "combat": {"CombatNPC": 1}}.get(problem)
    if problem == "level":
        scenes[4] = replace(scenes[4], npcs=(replace(original_actor, level=2),))
    elif problem == "other_map":
        scenes[5] = replace(scenes[5], npcs=(original_actor,))
    elif problem == "other_xz":
        scenes[4] = replace(scenes[4], npcs=(replace(original_actor, position=(0.75, 2.5, 0.25)),))
    elif problem == "ambiguous":
        scenes[4] = replace(scenes[4], npcs=(original_actor, replace(original_actor, server_id=99)))
    elif problem == "collision":
        scenes[5] = replace(scenes[5], npcs=(replace(original_actor, data_id=999, server_id=FIRST),))
    elif problem == "no_scene":
        scenes.pop(5)
    elif problem == "no_ground":
        scenes[4] = Scene(4, scenes[4].spawn)
    elif problem == "source_off_surface":
        plan = move_contact(plan, original_actor.data_id, position=(0.25, 4.0, 0.25), radius=1)
    catalog(root, plan, patch=patch)
    if problem == "missing_locale":
        (root / "UpdateResPackage/ResData/EN/Table/NpcAttr_JD.txt").unlink()
    before = plan.model_dump()
    current = scenes.copy()
    with pytest.raises(ValueError):
        prepare_trade_merchants(root, plan, scenes, first_server_id=FIRST)
    assert plan.model_dump() == before and scenes == current


def test_same_xz_different_floor_is_not_a_legal_correction(inputs):
    """Reject distinct supported layers even when both fit the authored interaction radius."""
    root = inputs[0]
    plan, scenes = world(inputs)
    actor = scenes[4].npcs[0]
    plan = move_contact(plan, actor.data_id, radius=2)
    catalog(root, plan)
    cell = struct.pack("<IBBHHHH", 0, 2, 0, 250, 200, 300, 290)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 5, 0.5, 10.0, 10, 1) + cell * 10)
    original = replace(scenes[4], ground=ground, npcs=(replace(actor, position=(0.25, 3.0, 0.25)),))
    with pytest.raises(ValueError):
        prepare_trade_merchants(root, plan, {4: original}, first_server_id=FIRST)

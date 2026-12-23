"""Require exact, authored local pickup actions and mounted counts."""

import pytest
from compile_quest_balance import Offer
from quest_batch_routes import Admissions, resolve_routes
from test_mission_pickup_loader import automatic_fixture, change_field, fixture_catalog, progress_fixture

from pwm.config.mission_pickups import load_pickup_prerequisites
from pwm.game.global_missions import parse_pickup_prerequisite

STEP = 3379
ACTION = {"action_id": 20, "object_ids": [298, 299, 300]}


def action_fixture(root, *, counters=True, automatic=False):
    """Model the ordinary type-four local action with a two-second hold."""
    paths = automatic_fixture(root) if automatic else progress_fixture(root) if counters else fixture_catalog(root)
    for (_, name), path in paths.items():
        if name == "MisBase":
            change_field(path, STEP, "MisType", 4)
            change_field(path, STEP, "AutoComit", 0)
        elif name == "PickItems":
            header, *rows = path.read_text().splitlines()
            path.write_text(
                header
                + "\tEffectId\tSoundId\tDefaultEffectId\tDelayDestoryTime\n"
                + "\n".join(row + "\t-1\t-1\t0\t-1" for row in rows)
                + "\n"
            )
            for key in ACTION["object_ids"]:
                change_field(path, key, "ActionId", 20)
                change_field(path, key, "PickUpTime", 2)
    return paths


def test_local_action_is_explicit_and_persisted_in_the_runtime_definition(tmp_path):
    """Preserve the exact mounted count, time and identity of the verified action."""
    action_fixture(tmp_path)
    with pytest.raises(ValueError, match="pickup object"):
        load_pickup_prerequisites(tmp_path, {STEP: "cdn"})
    config = load_pickup_prerequisites(tmp_path, {STEP: "cdn"}, actions={STEP: ACTION})[STEP]
    target = parse_pickup_prerequisite(config).targets[0]
    assert target.count == 3
    assert [obj.object_id for obj in target.objects] == ACTION["object_ids"]
    assert all(obj.local_action_id == 20 and obj.seconds == 2 for obj in target.objects)
    pickup = parse_pickup_prerequisite(config)
    plain = config["targets"][0]["objects"][0].copy()
    plain.pop("local_action_id")
    original = parse_pickup_prerequisite(
        {"pickup_mission_id": STEP, "scene_class": 6, "targets": [{"count": 1, "objects": [plain]}]}
    )
    assert pickup.definition(0, target.objects[0]) != original.definition(0, original.targets[0].objects[0])


@pytest.mark.parametrize(
    "problem", ["objects", "different_action", "short_duration", "trigger", "effect", "respawn", "missing_counter"]
)
def test_local_action_never_replaces_missing_or_conflicting_evidence(tmp_path, problem):
    """Refuse an action approval if any mounted evidence changes or disappears."""
    paths = action_fixture(tmp_path, counters=problem != "missing_counter")
    approval = ACTION.copy()
    if problem == "objects":
        approval["object_ids"] = [298, 299]
    conflicts = {
        "different_action": ("ActionId", 142),
        "short_duration": ("PickUpTime", 1),
        "trigger": ("TriggerId", 1),
        "effect": ("EffectId", 42),
        "respawn": ("AutoLifeTime", 0),
    }
    if problem in conflicts:
        for (_, name), path in paths.items():
            if name == "PickItems":
                field, value = conflicts[problem]
                change_field(path, 298, field, value)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {STEP: [3]}, actions={STEP: approval})


def test_type_four_bridge_retains_exact_action_approval():
    """Pass the local action through only the declared client-only pickup edge."""
    graph = {
        11: (False, {"NextMisID0": STEP}, (4, 3)),
        STEP: (True, {"NextMisID0": 13}, (4, 9)),
        13: (False, {}, (4, 2)),
    }
    rows = {13: {"AutoAccept": "0", "AutoComit": "0", "AutoAcceptTrigerType": "1"}}
    policy = Admissions.model_validate({"pickups": {str(STEP): "cdn"}, "pickup_actions": {str(STEP): ACTION}})
    route = resolve_routes(graph, rows, policy, {11})[13]
    assert route.fields == {"client_steps": [STEP], "pickup_counts": "cdn", "pickup_action": ACTION}
    offer = Offer(**route.fields)
    assert not policy.remaining({"13": offer}).pickup_actions
    with pytest.raises(ValueError, match="pickup action"):
        policy.remaining({"13": Offer(client_steps=[STEP], pickup_counts="cdn")})
    with pytest.raises(ValueError, match="pickup action"):
        Admissions.model_validate({"pickup_actions": {str(STEP): ACTION}})


PASSIVE_EFFECT = 887
MARKED_ACTION = ACTION | {"default_effect_id": PASSIVE_EFFECT}


def marked_action_fixture(root):
    """Provide an automatic collection action with a separate passive visual effect.

    Args:
        root: Isolated catalog directory.

    Returns:
        Paths for the synthetic mounted tables.
    """
    paths = action_fixture(root, automatic=True)
    for (_, name), path in paths.items():
        if name != "PickItems":
            continue
        header, *rows = path.read_text().splitlines()
        path.write_text(header + "\tDefaultEffectYPos\n" + "\n".join(row + "\t0" for row in rows) + "\n")
        for key in ACTION["object_ids"]:
            change_field(path, key, "DefaultEffectId", PASSIVE_EFFECT)
    return paths


def test_explicit_passive_effect_preserves_an_automatic_timed_pickup(tmp_path):
    """Approve an exact passive marker without silently acknowledging a gameplay effect.

    Args:
        tmp_path: Isolated mounted fixture.
    """
    marked_action_fixture(tmp_path)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {STEP: "cdn"}, actions={STEP: ACTION}, predecessors={STEP: 7010})
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {STEP: "cdn"}, actions={STEP: MARKED_ACTION})
    result = load_pickup_prerequisites(
        tmp_path, {STEP: "cdn"}, actions={STEP: MARKED_ACTION}, predecessors={STEP: 7010}
    )[STEP]
    target = parse_pickup_prerequisite(result).targets[0]
    assert target.count == 3
    assert [obj.object_id for obj in target.objects] == ACTION["object_ids"]
    assert all(obj.local_action_id == 20 and obj.seconds == 2 for obj in target.objects)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("DefaultEffectId", 888),
        ("DefaultEffectId", -1),
        ("DefaultEffectYPos", 1),
        ("DefaultEffectYPos", "nan"),
        ("EffectId", 9),
        ("SoundId", 9),
        ("DelayDestoryTime", 1),
        ("TriggerId", 9),
        ("TriggerMisId", 9),
        ("PickUpTime", 1),
        ("ActionId", 19),
    ],
)
def test_passive_marker_does_not_override_other_object_requirements(tmp_path, field, value):
    """Refuse an action when any exact visual or interaction condition changes.

    Args:
        tmp_path: Isolated mounted fixture.
        field: Conflicting field in the mounted object.
        value: Conflicting value to insert.
    """
    for (_, name), path in marked_action_fixture(tmp_path).items():
        if name == "PickItems":
            change_field(path, 298, field, value)
    with pytest.raises(ValueError):
        load_pickup_prerequisites(tmp_path, {STEP: "cdn"}, actions={STEP: MARKED_ACTION}, predecessors={STEP: 7010})


def test_actor_marker_approval_survives_the_batch_route():
    """Preserve the exact optional marker in an authored automatic pickup route."""
    graph = {
        11: (False, {"NextMisID0": STEP}, (2, 5)),
        STEP: (True, {"NextMisID0": 13}, (2, 9)),
        13: (False, {}, (2, 7)),
    }
    rows = {13: {"AutoAccept": "0", "AutoComit": "1", "AutoAcceptTrigerType": "1"}}
    policy = Admissions.model_validate({"pickups": {str(STEP): "cdn"}, "pickup_actions": {str(STEP): MARKED_ACTION}})
    route = resolve_routes(graph, rows, policy, {11})[13]
    assert route.fields == {"client_steps": [STEP], "pickup_counts": "cdn", "pickup_action": MARKED_ACTION}
    offer = Offer(**route.fields)
    assert not policy.remaining({"13": offer}).pickup_actions
    with pytest.raises(ValueError, match="pickup action"):
        policy.remaining({"13": Offer(**(route.fields | {"pickup_action": ACTION}))})

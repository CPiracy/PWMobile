"""Preserve authored missions and typed event sequences across migration."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pwm.config.convert import convert_legacy
from pwm.config.scenario import Profiles, resolve_scenario
from pwm.game.global_missions import parse_mission, parse_missions


@pytest.mark.parametrize(
    "action",
    [
        {"complete_on_accept": 1},
        {"loot": {"npc_data_id": 88, "count": 2, "per_defeat": False}},
        {"position": [1, 2], "radius": 4},
        {"countdown_seconds": "4"},
        {"next_world_reset": False},
        {"next_world_reset": "true"},
        {"next_world_reset": True, "countdown_seconds": 4},
        {
            "copy_scene": {
                "scene_class": 13,
                "min_level": 5,
                "profession": 1,
                "excluded_missions": [],
                "events": [{"trigger": [1]}],
            }
        },
    ],
)
def test_invalid_objectives(action):
    """Reject malformed nested values and incomplete event triggers."""
    with pytest.raises(ValidationError):
        Profiles(quest={"scene_class": 11, "mission_id": 3, "npc": {"json_null": True}, "action": action})


def test_world_reset_objective_passes_from_typed_profile_to_runtime():
    profile = {
        "scene_class": 11,
        "mission_id": 3,
        "npc": {"data_id": 65, "position": [1, 2, 3], "radius": 1},
        "action": {"next_world_reset": True},
    }
    authored = Profiles(quest=profile).quest.model_dump(exclude_none=True)
    mission = parse_mission(authored, None)
    assert mission.timed_objective and mission.wait_for_world_reset and mission.countdown_seconds is None


@pytest.mark.parametrize(
    "source",
    sorted((Path(__file__).resolve().parents[3] / "experiments/mission_profiles").glob("*.json")),
    ids=lambda path: path.name,
)
def test_authored_missions(tmp_path, source):
    """Compare every authored mission file with the same game loader after migration."""
    original = json.loads(source.read_text(encoding="utf-8"))
    options = [
        "--state",
        "test.db",
        "--game-port",
        "0",
        "--game-scene",
        "main.json",
        "--game-send-mask-file",
        "mask.bin",
        "--game-quest",
        str(source),
    ]
    files = convert_legacy(tmp_path / "mission.toml", options, inline=["quest"])
    loaded = resolve_scenario(files)["game_quest"]
    assert loaded == original
    if isinstance(original, dict) and original.get("prerequisite_id") in (5604, 5605):
        assert parse_mission(loaded, None) == parse_mission(original, None)
        for profile in (original, loaded):
            with pytest.raises(ValueError, match="earlier mission"):
                parse_missions(profile)
    else:
        assert parse_missions(loaded) == parse_missions(original)


@pytest.mark.parametrize("profession", range(15))
def test_starting_mission_profile_profession(profession):
    """Preserve every nonnegative profession in an authored starter."""
    profile = {
        "mission_id": 1,
        "scene_class": 1,
        "npc": {"json_null": True},
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
        "start_professions": [profession],
    }
    assert Profiles(quest=profile).quest.start_professions == [profession]


@pytest.mark.parametrize("profession", range(15))
def test_starting_mission_selection(profession):
    """Select a starter for its configured profession, including zero."""
    from types import SimpleNamespace

    from pwm.game.global_game import GlobalGameServer

    profile = {
        "mission_id": 1,
        "scene_class": 1,
        "npc": None,
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
        "start_professions": [profession],
    }
    missions = parse_missions(profile)
    server = SimpleNamespace(missions=missions)
    assert GlobalGameServer.starting_missions(server, profession) == (missions[1],)
    assert GlobalGameServer.starting_missions(server, (profession + 1) % 15) == ()


@pytest.mark.parametrize("profession", [-1, 2**31, True, "0"])
def test_starting_missions_reject_invalid_profession(profession):
    """Keep the typed and runtime bounds strict when admitting zero."""
    profile = {
        "mission_id": 1,
        "scene_class": 1,
        "npc": {"json_null": True},
        "action": {"complete_on_accept": True},
        "turn_in_npc": {"data_id": 1, "position": [0, 0, 0], "radius": 1},
        "start_professions": [profession],
    }
    with pytest.raises(ValidationError):
        Profiles(quest=profile)
    with pytest.raises(ValueError):
        parse_missions(dict(profile, npc=None))


def quest_route(profession):
    """Build matching invitation and instance restrictions for one profession."""
    return {
        "scene_class": 11,
        "mission_id": 110,
        "prerequisite_id": 109,
        "npc": None,
        "client_accept": {"logic_id": 1100, "min_level": 1, "profession": profession},
        "turn_in_npc": {"data_id": 77, "position": [1, 0, 0], "radius": 2},
        "action": {
            "copy_scene": {
                "scene_class": 41,
                "min_level": 1,
                "profession": profession,
                "excluded_missions": [],
                "events": [{"cutscene": 2}],
                "return_position": [1, 0, 0],
            }
        },
    }


@pytest.mark.parametrize("profession", (0, 1, 14))
def test_profession_is_consistent_across_start_invitation_and_instance(profession):
    """Permit the same class at every stage without allowing another class into its room."""
    profile = quest_route(profession)
    scene = {"class_id": 11, "spawn": [1, 0, 0], "start_professions": [profession]}
    parsed = Profiles(scene=scene, quest=profile | {"npc": {"json_null": True}})
    assert parsed.scene.start_professions == [profession]
    mission = parse_mission(profile, 109)
    for job in (profession, profession + 1):
        role = {"profession": job, "level": 1}
        assert mission.client_accept.admits(role) is (job == profession)
        assert mission.copy_scene.admits(None, role) is (job == profession)


@pytest.mark.parametrize("value", [-1, 2**31, True, "0"])
@pytest.mark.parametrize("section", ["client_accept", "copy_scene"])
def test_invalid_profession_in_mission_route(value, section):
    """Reject invalid identifiers at both the model and runtime boundaries."""
    profile = quest_route(1)
    target = profile["client_accept"] if section == "client_accept" else profile["action"]["copy_scene"]
    target["profession"] = value
    with pytest.raises(ValidationError):
        Profiles(quest=profile | {"npc": {"json_null": True}})
    with pytest.raises(ValueError):
        parse_mission(profile, 109)


@pytest.mark.parametrize("restriction", [{"profession": 0}, {"professions": [0, 2, 14]}])
def test_profession_admission_survives_settings_validation(restriction):
    """Preserve both admission forms when settings serialize unused defaults.

    Args:
        restriction: Single profession or an explicit group including profession zero.
    """
    profile = quest_route(0)
    for admission in (profile["client_accept"], profile["action"]["copy_scene"]):
        del admission["profession"]
        admission.update(restriction)
    settings = Profiles(quest=profile | {"npc": {"json_null": True}})
    restored = Profiles.model_validate(settings.model_dump())
    assert restored.model_dump(exclude_none=True) == settings.model_dump(exclude_none=True)


def test_quest_admission_accepts_an_explicit_profession_group():
    """Use the same grouped admission at the client invitation and copy entrance."""
    profile = quest_route(1)
    for admission in (profile["client_accept"], profile["action"]["copy_scene"]):
        del admission["profession"]
        admission["professions"] = [0, 2, 14]
    typed = Profiles(quest=profile | {"npc": {"json_null": True}})
    assert typed.quest.client_accept.professions == [0, 2, 14]
    assert typed.quest.action.copy_scene.professions == [0, 2, 14]
    mission = parse_mission(profile, 109)
    for job in range(15):
        role = {"profession": job, "level": 1}
        allowed = job in (0, 2, 14)
        assert mission.client_accept.admits(role) is allowed
        assert mission.copy_scene.admits(None, role) is allowed


@pytest.mark.parametrize("section", ["client_accept", "copy_scene"])
@pytest.mark.parametrize("professions", [[], [0, 0], [True], [-1], [2**31], "0"])
def test_quest_admission_rejects_malformed_profession_groups(section, professions):
    """Keep the typed and runtime boundaries strict for explicit profession lists."""
    profile = quest_route(1)
    target = profile["client_accept"] if section == "client_accept" else profile["action"]["copy_scene"]
    del target["profession"]
    target["professions"] = professions
    with pytest.raises(ValidationError):
        Profiles(quest=profile | {"npc": {"json_null": True}})
    with pytest.raises(ValueError):
        parse_mission(profile, 109)


@pytest.mark.parametrize("section", ["client_accept", "copy_scene"])
def test_quest_admission_rejects_two_profession_fields(section):
    """Reject ambiguous admission instead of choosing one of two configured restrictions."""
    profile = quest_route(1)
    target = profile["client_accept"] if section == "client_accept" else profile["action"]["copy_scene"]
    target["professions"] = [1, 2]
    with pytest.raises(ValidationError):
        Profiles(quest=profile | {"npc": {"json_null": True}})
    with pytest.raises(ValueError):
        parse_mission(profile, 109)


@pytest.mark.parametrize("problem", [None, "no_targets", "no_prerequisite", "immediate_entry", "missing_return"])
def test_client_invitation_can_admit_a_delayed_battle_without_a_script(problem):
    """Allow an explicit client request for a real battle while preserving admission restrictions."""
    profile = quest_route(1)
    copy = profile["action"]["copy_scene"]
    del copy["events"]
    if problem != "no_targets":
        copy["defeat_targets"] = [901]
    if problem == "no_prerequisite":
        profile["prerequisite_id"] = None
    if problem == "immediate_entry":
        copy["enter_on_accept"] = True
    if problem == "missing_return":
        del copy["return_position"]
    if problem:
        with pytest.raises(ValueError):
            parse_mission(profile, 109)
        return
    mission = parse_mission(profile, 109)
    assert mission.prerequisites == (109,) and mission.copy_scene.defeat_targets == (901,)
    assert not mission.copy_scene.enter_on_accept and not mission.copy_scene.events
    assert mission.client_accept.allowed_professions == mission.copy_scene.allowed_professions == (1,)


@pytest.mark.parametrize(
    ("target_profession", "excluded", "valid"),
    [(0, [], True), (1, [], True), (0, [109], False), (1, [109], True), (2, [], False), (2, [109], False)],
)
def test_prerequisite_route_requires_one_profession_and_compatible_exclusions(target_profession, excluded, valid):
    """Use a single viable route through starter jobs and instance admission.

    Args:
        target_profession: Profession required by the destination.
        excluded: Earlier missions that prevent admission.
        valid: Whether a single profession can complete this route.
    """
    contact = {"data_id": 77, "position": [1, 0, 0], "radius": 2}
    starters = [
        {
            "mission_id": key,
            "scene_class": 11,
            "npc": None,
            "prerequisite_id": None,
            "start_professions": [profession],
            "turn_in_npc": contact,
            "action": {"complete_on_accept": True},
        }
        for key, profession in ((109, 0), (111, 1))
    ]
    target = quest_route(target_profession)
    target.pop("prerequisite_id")
    intermediate = {
        "mission_id": 112,
        "scene_class": 11,
        "npc": contact,
        "prerequisite_any_of": [109, 111],
        "action": {"complete_on_accept": True},
    }
    target["prerequisite_id"] = 112
    target["action"]["copy_scene"]["excluded_missions"] = excluded
    if valid:
        assert parse_missions([*starters, intermediate, target])[110].prerequisites == (112,)
    else:
        with pytest.raises(ValueError, match="prerequisite route"):
            parse_missions([*starters, intermediate, target])


@pytest.mark.parametrize(
    ("restrictions", "valid"),
    [
        ({"prerequisite_any_of": [101]}, True),
        ({"prerequisite_any_of": [101, 102]}, True),
        ({"prerequisite_any_of": []}, False),
        ({"prerequisite_any_of": [101, 101]}, False),
        ({"prerequisite_id": 101, "prerequisite_any_of": [102]}, False),
        ({"prerequisite_id": {"json_null": True}, "prerequisite_any_of": [102]}, False),
    ],
)
def test_prerequisite_alternatives_match_runtime_validation(restrictions, valid):
    """Check distinct nonempty alternatives and their exclusive use in authored profiles."""
    profile = {
        "scene_class": 11,
        "mission_id": 103,
        "npc": {"data_id": 1, "position": [1, 0, 0], "radius": 1},
        "action": {"complete_on_accept": True},
        **restrictions,
    }
    runtime = profile.copy()
    if runtime.get("prerequisite_id") == {"json_null": True}:
        runtime["prerequisite_id"] = None
    if valid:
        assert Profiles(quest=profile).model_dump(exclude_none=True)["quest"] == profile
        assert parse_mission(runtime, None).prerequisites == tuple(restrictions["prerequisite_any_of"])
    else:
        with pytest.raises(ValueError, match="prerequisite alternatives"):
            parse_mission(runtime, None)
        with pytest.raises(ValidationError, match="prerequisite alternatives"):
            Profiles(quest=profile)


@pytest.mark.parametrize("enabled", [True, False, 1])
def test_immediate_objective_matches_runtime(enabled):
    """Require an actual true boolean when completion is the objective."""
    profile = {
        "scene_class": 11,
        "mission_id": 103,
        "npc": {"data_id": 1, "position": [1, 0, 0], "radius": 1},
        "action": {"complete_on_accept": enabled},
    }
    if enabled is True:
        assert Profiles(quest=profile).quest.action.complete_on_accept is True
        assert parse_mission(profile, None).complete_on_accept is True
    else:
        with pytest.raises(ValidationError):
            Profiles(quest=profile)
        with pytest.raises(ValueError):
            parse_mission(profile, None)


@pytest.mark.parametrize("events", [[{"cutscene": 2}], []])
def test_scripted_event_list_matches_runtime(events):
    """Require a nonempty event sequence whenever events are configured."""
    profile = quest_route(0)
    profile["action"]["copy_scene"]["events"] = events
    typed = profile | {"npc": {"json_null": True}}
    if events:
        assert len(Profiles(quest=typed).quest.action.copy_scene.events) == len(events)
        assert len(parse_mission(profile, 109).copy_scene.events) == len(events)
    else:
        with pytest.raises(ValidationError):
            Profiles(quest=typed)
        with pytest.raises(ValueError, match="ordered events"):
            parse_mission(profile, 109)


@pytest.mark.parametrize(
    ("scope", "field"),
    [("mission", "excluded_missions"), ("copy", "excluded_missions"), ("copy", "defeat_targets"), ("event", "npcs")],
)
@pytest.mark.parametrize("values", [[], [81, 82], [81, 81]])
def test_objective_id_lists_match_runtime(scope, field, values):
    """Preserve empty or distinct ID lists while rejecting duplicate targets and exclusions."""
    profile = quest_route(0)
    copy = profile["action"]["copy_scene"]
    targets = {"mission": profile, "copy": copy, "event": copy["events"][0]}
    targets[scope][field] = values
    typed = profile | {"npc": {"json_null": True}}
    if len(set(values)) == len(values):
        assert Profiles(quest=typed).model_dump(exclude_none=True)["quest"] == typed
        assert parse_mission(profile, 109).mission_id == profile["mission_id"]
    else:
        with pytest.raises(ValidationError):
            Profiles(quest=typed)
        with pytest.raises(ValueError):
            parse_mission(profile, 109)

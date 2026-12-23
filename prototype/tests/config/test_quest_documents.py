"""Check separate JSON profile sources without sharing implicit prerequisites."""

import json

import pytest
from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import Profiles, resolve_scenario
from pwm.config.world import game_options, parse_options, read_quest_profile
from pwm.game.global_missions import parse_missions


def quest(mission_id, **extra):
    """Build a minimal independent synthetic mission object."""
    return {
        "scene_class": 11,
        "mission_id": mission_id,
        "npc": {"data_id": 1, "position": [1, 0, 0], "radius": 1},
        "action": {"complete_on_accept": True},
        **extra,
    }


def test_quest_path_list_is_resolved_relative_to_owner(tmp_path, monkeypatch):
    """Resolve each relative reference from the document defining the list."""
    folder = tmp_path / "profiles"
    folder.mkdir()
    source = folder / "scenario.toml"
    source.write_text('[scenario.profiles]\nquest = ["a.json", "../b.json"]\n')
    other = tmp_path / "server.toml"
    other.write_text("[server]\napi_port = 0\n")
    files = ConfigFiles.load([other, source])
    monkeypatch.chdir(tmp_path)
    assert resolve_scenario(files)["game_quest"] == [folder / "a.json", tmp_path / "b.json"]


def write_json(path, value):
    """Write one isolated JSON document and return its path."""
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_separate_quest_paths_preserve_chain_boundaries(tmp_path):
    """Keep implicit local links and explicitly authored cross-file prerequisites."""
    paths = [
        write_json(tmp_path / "first.json", [quest(101), quest(102)]),
        write_json(tmp_path / "second.json", [quest(201), quest(202)]),
        write_json(tmp_path / "third.json", quest(301, prerequisite_id=102)),
        write_json(tmp_path / "fourth.json", [quest(401, prerequisite_any_of=[102, 202]), quest(402)]),
        write_json(tmp_path / "fifth.json", quest(501)),
    ]
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    source = tmp_path / "scenario.toml"
    source.write_text(
        "[server]\ngame_port=0\n"
        "[scenario.inputs]\nsend_mask_file='mask.bin'\n"
        "[scenario.profiles]\nscene={class_id=11,spawn=[0,0,0]}\nquest = " + json.dumps([path.name for path in paths])
    )
    files = ConfigFiles.load([source])
    resolved = resolve_scenario(files)
    assert resolved["game_quest"] == paths
    _, args = parse_options(
        [],
        database=tmp_path / "unused.db",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=False,
        scenario=resolved,
    )
    _, options = game_options(args)
    assert options["quest"] == read_quest_profile(paths)
    missions = parse_missions(options["quest"])
    assert {mission_id: row.prerequisites for mission_id, row in missions.items()} == {
        101: (),
        102: (101,),
        201: (),
        202: (201,),
        301: (102,),
        401: (102, 202),
        402: (401,),
        501: (),
    }
    assert files.model.scenario.profiles.quest == [path.name for path in paths]
    assert json.loads(paths[1].read_text()) == [quest(201), quest(202)]
    assert json.loads(paths[-1].read_text()) == quest(501)


def test_single_and_inline_quest_profiles_preserve_shape(tmp_path):
    """Maintain the original single-source and inline interpretations."""
    single = quest(101)
    chain = [quest(101), quest(102)]
    for value in (single, chain):
        path = write_json(tmp_path / "profile.json", value)
        assert read_quest_profile(path) == value
        assert read_quest_profile(value) is value
        assert Profiles(quest=value).model_dump(exclude_none=True)["quest"] == value
    assert parse_missions(read_quest_profile(chain))[102].prerequisites == (101,)


@pytest.mark.parametrize("value", [[], [""], [quest(101), "second.json"]])
def test_quest_path_lists_must_be_nonempty_and_homogeneous(value):
    """Reject ambiguous or empty input lists during TOML model validation."""
    with pytest.raises(ValidationError):
        Profiles(quest=value)


@pytest.mark.parametrize("document", [None, [], {}, [quest(201), 4]])
def test_reject_invalid_quest_document_with_path(tmp_path, document):
    """Refuse an invalid document in the middle of otherwise valid sources."""
    first = write_json(tmp_path / "first.json", quest(101))
    broken = write_json(tmp_path / "broken.json", document)
    last = write_json(tmp_path / "last.json", quest(301))
    before = [path.read_bytes() for path in (first, broken, last)]
    with pytest.raises(ValueError, match="broken.json.*nonempty quest"):
        read_quest_profile([first, broken, last])
    assert [path.read_bytes() for path in (first, broken, last)] == before


def test_reject_duplicate_paths_and_quest_ids(tmp_path):
    """Reject both aliases of a source and overlapping records in different files."""
    first = write_json(tmp_path / "first.json", [quest(101), quest(102)])
    second = write_json(tmp_path / "second.json", quest(102))
    folder = tmp_path / "other"
    folder.mkdir()
    with pytest.raises(ValueError, match="first.json.*Duplicate quest profile file"):
        read_quest_profile([first, folder / ".." / first.name])
    with pytest.raises(ValueError, match="second.json.*Duplicate quest mission ID 102"):
        read_quest_profile([first, second])
    duplicate_fields = tmp_path / "duplicate.json"
    duplicate_fields.write_text('{"mission_id":101,"mission_id":102}')
    with pytest.raises(ValueError, match="duplicate.json.*Duplicate JSON field"):
        read_quest_profile([first, duplicate_fields])


def test_reorder_quest_paths_with_document_comments(tmp_path):
    """Keep ordered references and their comments through a source edit."""
    source = tmp_path / "scenario.toml"
    source.write_text('[scenario.profiles]\nquest = [\n  "left.json", # left\n  "right.json", # right\n]\n')
    files = ConfigFiles.load([source])
    files.model.scenario.profiles.quest.reverse()
    files.save()
    assert source.read_text().index('"right.json", # right') < source.read_text().index('"left.json", # left')
    assert ConfigFiles.load([source]).model == files.model


def test_inline_quest_reordering_preserves_comments_and_chain_order(tmp_path):
    """Retain the original implicit predecessor rule for inline objects."""
    source = tmp_path / "scenario.toml"
    source.write_text(
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=1,position=[1,0,0],radius=1}\naction={complete_on_accept=true}\n"
        "mission_id=101 # first\n"
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=1,position=[1,0,0],radius=1}\naction={complete_on_accept=true}\n"
        "mission_id=102 # second\n"
    )
    files = ConfigFiles.load([source])
    files.model.scenario.profiles.quest.reverse()
    files.save()
    assert source.read_text().index("102 # second") < source.read_text().index("101 # first")
    missions = parse_missions(resolve_scenario(ConfigFiles.load([source]))["game_quest"])
    assert list(missions) == [102, 101]
    assert missions[102].prerequisites == () and missions[101].prerequisites == (102,)
    old = source.read_bytes()
    inline = files.model.scenario.profiles.quest
    inline[0] = inline[0].model_copy(update={"mission_id": 103})
    with pytest.raises(ValueError, match="Cannot infer source comments for replaced rows"):
        files.save()
    assert source.read_bytes() == old


@pytest.mark.parametrize("enabled", [True, False])
def test_inline_dialogue_objective_preserves_arrival_settings(enabled, tmp_path):
    """Pass dialogue configuration through TOML into the runtime mission unchanged."""
    source = tmp_path / "scenario.toml"
    source.write_text(
        "[scenario.profiles.quest]\n"
        "scene_class=11\nmission_id=101\n"
        "npc={data_id=1,position=[1,0,0],radius=1}\n"
        f"action={{position=[1,0,0],radius=0.5,allow_npc_talk={str(enabled).lower()}}}\n"
    )
    files = ConfigFiles.load([source])
    profile = resolve_scenario(files)["game_quest"]
    mission = parse_missions(profile)[101]
    assert mission.allow_npc_talk is enabled
    assert mission.action.radius == 0.5


def test_inline_quest_public_walk_destination_is_preserved(tmp_path):
    """Preserve the authored destination scene independently of the giver.

    Args:
        tmp_path: Directory for the synthetic mission document.
    """
    source = tmp_path / "scenario.toml"
    source.write_text(
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=1,position=[1,0,0],radius=1}\naction={complete_on_accept=true}\n"
        "mission_id=101\n"
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=1,position=[1,0,0],radius=1}\n"
        "action={position=[2,0,0],radius=1}\n"
        "mission_id=102\nturn_in_on_public_move=true\npublic_walk_scene=12\n"
    )
    files = ConfigFiles.load([source])
    missions = parse_missions(resolve_scenario(files)["game_quest"])
    assert missions[102].scene_class == 11
    assert missions[102].public_walk_scene == 12


def test_inline_automatic_arrival_preserves_the_explicit_source_area(tmp_path):
    """Keep the entrance and destination in the authored mission after TOML resolution.

    Args:
        tmp_path: Directory for the independent authoring document.
    """
    source = tmp_path / "scenario.toml"
    source.write_text(
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={data_id=1,position=[1,0,0],radius=1}\naction={complete_on_accept=true}\n"
        "mission_id=101\nauto_accept_next=102\n"
        "[[scenario.profiles.quest]]\n"
        "scene_class=11\nnpc={json_null=true}\nmission_id=102\n"
        "action={arrival_scene=12,entry_area={position=[2,0,0],radius=0.5}}\n"
    )
    missions = parse_missions(resolve_scenario(ConfigFiles.load([source]))["game_quest"])
    assert missions[102].arrival_scene == 12
    assert missions[102].arrival_contact.position == (2, 0, 0)
    assert missions[102].arrival_contact.radius == 0.5

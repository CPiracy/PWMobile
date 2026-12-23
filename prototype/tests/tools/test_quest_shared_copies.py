"""Check portable derivatives for shared trial admissions and safe output creation."""

import json

import pytest
import tomlkit
from test_prepare_quest_world import cli_args, run
from test_prepare_quest_world import copy_tables as copy_tables
from test_prepare_quest_world import world_inputs as world_inputs

from pwm.config.documents import ConfigFiles
from pwm.config.mission_rules import read_mission_rules
from pwm.config.scenario import resolve_scenario

DERIVED = "shared-copy-rules-1.toml"


def configure_shared_inputs(world_inputs, suffix):
    """Provide two rules in the rewritten source and one in an untouched source.

    Args:
        world_inputs: Existing authored map, mission, plan and review fixtures.
        suffix: Authored source format.

    Returns:
        Original shared rule file and unrelated file preserved by the output.
    """
    maps, missions, world, _ = world_inputs
    for table in (maps.parent.parent / "cdn").rglob("MisBase_JD.txt"):
        table.write_text(
            table.read_text()
            + "300\t3\t300\t-1\t0\t0\t-1\t1\t30\t-1\t-1\n"
            + "400\t4\t400\t-1\t0\t0\t-1\t1\t40\t-1\t-1\n"
        )
    rules = [
        {
            "mission_id": 100,
            "limit_id": 1,
            "logic_id": 10,
            "bonus_id": 100,
            "client_accept": {"logic_id": 10, "min_level": 5, "professions": [6, 14]},
            "action": {
                "copy_scene": {
                    "scene_class": 19,
                    "min_level": 8,
                    "professions": [6, 14],
                    "excluded_missions": [200],
                    "defeat_targets": [761],
                    "return_position": [0.25, 2.5, 0.25],
                    "time_limit_seconds": 60,
                },
            },
            "return_point": "delivery",
        },
        {"mission_id": 300, "limit_id": 3, "logic_id": 30, "action": {"complete_on_accept": True}},
    ]
    source = missions.parent / f"base-rules.{suffix}"
    if suffix == "json":
        source.write_text(json.dumps(rules))
    else:
        source.write_text(tomlkit.dumps({"rules": rules}))
    untouched = missions.parent / "other-rules.toml"
    untouched.write_text(
        tomlkit.dumps({"rules": [{"mission_id": 400, "limit_id": 4, "logic_id": 40, "action": {"speak": True}}]})
    )
    missions.write_text(
        missions.read_text().replace(
            'mission_rules = ["base-rules.toml"]', f'mission_rules = ["{source.name}", "{untouched.name}"]'
        )
    )
    world.write_text("shared_copies = [100]\n" + world.read_text())
    return source, untouched


@pytest.mark.parametrize("suffix", ["json", "toml"])
@pytest.mark.parametrize("explicit", [False, True])
def test_shared_copy_rewrites_only_its_source_document(world_inputs, tmp_path, suffix, explicit):
    """Retain the original rule order, source references and every other admission setting."""
    source, untouched = configure_shared_inputs(world_inputs, suffix)
    _, missions, world, review = world_inputs
    if not explicit:
        if suffix == "json":
            entries = json.loads(source.read_text())
            entries[0].pop("mission_id")
            entries[0]["action"]["copy_scene"]["victory_exit_seconds"] = None
            source.write_text(json.dumps(entries))
        else:
            document = tomlkit.parse(source.read_text())
            document["rules"][0].pop("mission_id")
            source.write_text(document.as_string())
    selector = (1, 100) if explicit else 1
    output = tmp_path / "generated"
    initial = read_mission_rules(source)
    originals = {path: path.read_bytes() for path in (source, untouched, missions, world, review / "rules.toml")}
    run(cli_args(world_inputs, output))
    arguments = resolve_scenario(ConfigFiles.load([output / "maps.toml", output / "lab-missions.toml"]))
    assert arguments["game_mission_rules"] == [output / DERIVED, untouched, review / "rules.toml"]
    rewritten = read_mission_rules(output / DERIVED)
    expected = initial[selector].model_copy(update={"shared_professions": True})
    assert rewritten == {selector: expected, (3, 300): initial[(3, 300)]}
    assert rewritten[selector].client_accept.allowed_professions == (6, 14)
    assert rewritten[selector].action.copy_scene.allowed_professions == (6, 14)
    assert originals == {path: path.read_bytes() for path in originals}


def test_shared_copies_support_distinct_base_documents(world_inputs, tmp_path):
    """Replace each selected source independently while preserving its declaration order."""
    source, other = configure_shared_inputs(world_inputs, "json")
    maps, missions, world, review = world_inputs
    extra = json.loads(source.read_text())[0]
    extra.update(mission_id=400, limit_id=4, logic_id=40, bonus_id=400)
    extra["client_accept"] = {"logic_id": 40, "min_level": 5, "profession": 0}
    copy = extra["action"]["copy_scene"]
    copy.pop("professions")
    copy["profession"] = 0
    other.write_text(tomlkit.dumps({"rules": [extra]}))
    world.write_text(world.read_text().replace("[100]", "[100, 400]"))
    declaration = f'mission_rules = ["{source.name}", "{other.name}"]'
    missions.write_text(missions.read_text().replace(declaration + "\n", ""))
    maps.write_text(maps.read_text().replace("[scenario.inputs]", "[scenario.inputs]\n" + declaration))
    output = tmp_path / "generated"
    run(cli_args(world_inputs, output))
    arguments = resolve_scenario(ConfigFiles.load([output / "maps.toml", output / "lab-missions.toml"]))
    assert arguments["game_mission_rules"] == [
        output / DERIVED,
        output / "shared-copy-rules-2.toml",
        review / "rules.toml",
    ]
    assert read_mission_rules(output / DERIVED)[(1, 100)].shared_professions
    derived = read_mission_rules(output / "shared-copy-rules-2.toml")[(4, 400)]
    assert derived.shared_professions
    assert derived.client_accept.allowed_professions == (0,)
    assert derived.action.copy_scene.allowed_professions == (0,)


@pytest.mark.parametrize(
    "problem", ["missing", "reviewed", "mismatched", "missing_invitation", "not_copy", "branch", "duplicate"]
)
def test_shared_copy_rejects_nonuniform_or_unselected_rules(world_inputs, tmp_path, problem):
    """Reject ambiguous common admission without creating any outputs."""
    source, _ = configure_shared_inputs(world_inputs, "json")
    _, _, world, _ = world_inputs
    rules = json.loads(source.read_text())
    rule = rules[0]
    if problem == "missing":
        world.write_text(world.read_text().replace("[100]", "[999]"))
    elif problem == "reviewed":
        world.write_text(world.read_text().replace("[100]", "[200]"))
    elif problem == "mismatched":
        rule["action"]["copy_scene"]["professions"] = [14]
    elif problem == "missing_invitation":
        rule.pop("client_accept")
    elif problem == "not_copy":
        rule["action"] = {"complete_on_accept": True}
    elif problem == "branch":
        rule["branch"] = {"column": "NextMisID0", "profession": 6}
    else:
        world.write_text(world.read_text().replace("[100]", "[100, 100]"))
    source.write_text(json.dumps(rules))
    output = tmp_path / "generated"
    with pytest.raises(SystemExit) as failure:
        run(cli_args(world_inputs, output))
    assert failure.value.code == 2
    assert not output.exists()


def test_shared_copy_will_not_replace_an_existing_derivative(world_inputs, tmp_path):
    """Keep the previous output intact even if its other launch documents are missing."""
    configure_shared_inputs(world_inputs, "json")
    output = tmp_path / "generated"
    output.mkdir()
    existing = output / DERIVED
    existing.write_text("previous authored output")
    with pytest.raises(SystemExit) as failure:
        run(cli_args(world_inputs, output))
    assert failure.value.code == 2
    assert list(output.iterdir()) == [existing]
    assert existing.read_text() == "previous authored output"


@pytest.mark.parametrize("already_exists", [False, True])
def test_shared_copy_removes_only_created_paths_on_failed_validation(
    world_inputs, tmp_path, monkeypatch, already_exists
):
    """Undo generated documents, including their derivative, after a late validation failure."""
    import prepare_quest_world

    configure_shared_inputs(world_inputs, "toml")
    ancestor = tmp_path / "fresh-parent"
    output = ancestor / "generated"
    if already_exists:
        output.mkdir(parents=True)
        (output / "untouched.txt").write_text("keep")
    resolve = prepare_quest_world.resolve_scenario

    def reject_generated(files):
        """Refuse the generated launch document after the existing resolver reads it."""
        arguments = resolve(files)
        if files.owners.get(("scenario", "inputs", "mission_rules")) == output / "lab-missions.toml":
            assert (output / DERIVED).exists()
            raise ValueError("late validation failure")
        return arguments

    monkeypatch.setattr(prepare_quest_world, "resolve_scenario", reject_generated)
    with pytest.raises(SystemExit) as failure:
        run(cli_args(world_inputs, output))
    assert failure.value.code == 2
    if already_exists:
        assert [path.name for path in output.iterdir()] == ["untouched.txt"]
        assert (output / "untouched.txt").read_text() == "keep"
    else:
        assert not ancestor.exists()

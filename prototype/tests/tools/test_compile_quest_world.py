"""Exercise iterative world publication using real review and profile writers."""

import json

import pytest
import tomlkit
from test_prepare_quest_world import copy_tables as copy_tables
from test_prepare_quest_world import world_inputs as world_inputs

from pwm.config.documents import ConfigFiles
from pwm.config.mission_rules import read_mission_rules
from pwm.config.scenario import resolve_scenario


@pytest.fixture
def inputs(world_inputs, tmp_path):
    """Provide one seed offer and three pending offers in a portable map fixture."""
    maps, missions, world, _ = world_inputs
    for table in (tmp_path / "cdn").rglob("MisBase_JD.txt"):
        with table.open("a") as stream:
            for index in (3, 4, 5):
                key = 100 * index
                stream.write(f"{key}\t{index}\t{key}\t-1\t0\t0\t-1\t1\t{10 * index}\t-1\t-1\n")
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps(
            {
                "admission": "unverified",
                "selected": 4,
                "missions": [
                    {"mission_id": key, "references": {"limit_id": key // 100, "logic_id": key // 10, "bonus_id": key}}
                    for key in (200, 300, 400, 500)
                ],
                "reference_summary": {"ambiguous_limit_ids": [], "reused_bonus_ids": []},
            }
        )
    )
    balance = tmp_path / "balance.toml"
    balance.write_text(
        '# Author comment survives every pass.\ngoals=[{kind="speak", pay="local", ids=[200,300,400,500]}]\n'
        "[payouts.local]\nexperience=2\nsilver=5\n[offers]\n200={}\n"
    )
    policy = tmp_path / "policy.toml"
    policy.write_text("independent=[]\n")
    extra = tmp_path / "extra.toml"
    extra.write_text("[scenario]\nguide_delivery_limits=[17]\n")
    return baseline, balance, policy, maps, missions, world, extra


def command(inputs, output):
    """Build the public CLI arguments for a new review directory.

    Args:
        inputs: Authored fixture's paths.
        output: New destination for compiled rules and launch documents.

    Returns:
        Ordered CLI options.
    """
    baseline, balance, policy, maps, missions, world, extra = inputs
    return [
        "--baseline",
        str(baseline),
        "--balance",
        str(balance),
        "--policy",
        str(policy),
        "--maps",
        str(maps),
        "--missions",
        str(missions),
        "--world",
        str(world),
        "--profile",
        str(extra),
        "--output-dir",
        str(output),
    ]


def assert_stage(document, profiles, extra):
    """Read the actual generated world and ensure each pass replaced the seed overlay."""
    assert profiles[2:] == [extra]
    arguments = resolve_scenario(ConfigFiles.load(profiles))
    paths = arguments["game_mission_rules"]
    assert len(paths) == 2
    assert paths[-1] == profiles[0].parent / "rules.toml"
    rules = read_mission_rules(paths)
    expected = {100, *map(int, document["offers"])}
    assert {rule.mission_id for rule in rules.values()} == expected
    assert [scene["class_id"] for scene in arguments["game_extra_scene"]] == [18, 19, 20]
    assert arguments["game_starter_rewards"][-1] == paths[-1].with_name("rewards.toml")


@pytest.mark.parametrize("iterations", [0, 2])
def test_compile_reaches_fixed_point_and_preserves_relative_paths(inputs, tmp_path, monkeypatch, iterations, capsys):
    """Rebuild the world after each productive pass and publish the final diagnostic."""
    import compile_quest_world as tool

    calls = []

    def next_batch(baseline, document, admissions, profiles):
        """Provide a route which becomes available only after the previous overlay is loaded."""
        assert_stage(document, profiles, inputs[-1])
        offered = set(map(int, document["offers"]))
        assert len(list(tmp_path.glob(".quest-world-*"))) == 1
        calls.append(offered)
        next_key = 300 if 300 not in offered else 400 if 400 not in offered else None
        added = [next_key] if next_key and len(calls) <= iterations else []
        offers = {**document["offers"], **{str(key): {"dialogue": True} for key in added}}
        pending = {
            key: {"reason": f"remaining-{len(calls)}"} for key in sorted({200, 300, 400, 500} - set(map(int, offers)))
        }
        result = {
            "previous": len(offered),
            "matched": len(added),
            "added": added,
            "remaining": len(pending),
            "reasons": {f"remaining-{len(calls)}": len(pending)},
            "pending": pending,
            "frontier": {"groups": {}, "unresolved": list(pending)},
            "dependencies": {"catalog": len(pending)},
            "admitted_routes": {key: {"source": "catalog"} for key in added},
        }
        return document | {"offers": offers}, result

    monkeypatch.setattr(tool, "assemble", next_batch)
    output = tmp_path / "published"
    originals = {path: path.read_bytes() for path in inputs}
    previous = tmp_path / "accepted.toml"
    previous.write_text("[offers]\n200={prerequisite_id=100}\n" + ("400={}\n" if iterations else ""))
    tool.main([*command(inputs, output), "--preserve-balance", str(previous)])
    assert len(calls) == iterations + 1
    assert calls == ([{200}, {200, 300}, {200, 300, 400}] if iterations else [{200}])
    batch = json.loads((output / "batch.json").read_text())
    expected_added = [300, 400] if iterations else []
    assert batch["previous"] == 1
    assert batch["passes"] == iterations + 1
    assert batch["additions_per_pass"] == [1] * iterations + [0]
    assert json.loads(capsys.readouterr().out) == {
        "previous": 1,
        "added": iterations,
        "passes": iterations + 1,
        "remaining": 3 - iterations,
    }
    assert batch["added"] == expected_added
    assert set(batch["admitted_routes"]) == set(map(str, expected_added))
    assert batch["remaining"] == 3 - iterations
    assert batch["reasons"] == {f"remaining-{iterations + 1}": 3 - iterations}
    assert set(batch["pending"]) == {str(key) for key in {300, 400, 500} - set(expected_added)}
    balance = tomlkit.parse((output / "balance.toml").read_text())
    assert "Author comment survives" in balance.as_string()
    assert_stage(balance.unwrap(), [output / "maps.toml", output / "lab-missions.toml", inputs[-1]], inputs[-1])
    assert originals == {path: path.read_bytes() for path in originals}
    assert not list(tmp_path.glob(".quest-world-*"))


def test_compile_never_replaces_existing_output(inputs, tmp_path, monkeypatch):
    """Refuse publication when a previous review directory already exists."""
    import compile_quest_world as tool

    output = tmp_path / "published"
    output.mkdir()
    original = output / "rules.toml"
    original.write_text("keep this output")
    with pytest.raises(SystemExit) as failure:
        tool.main(command(inputs, output))
    assert failure.value.code == 2
    assert list(output.iterdir()) == [original]
    assert original.read_text() == "keep this output"


@pytest.mark.parametrize("problem", ["late", "nonprogress"])
def test_compile_cleans_all_stages_on_failed_pass(inputs, tmp_path, monkeypatch, problem):
    """Leave no incomplete review or temporary stage after a failed iteration."""
    import compile_quest_world as tool

    output = tmp_path / "new-parent" / "published"
    count = 0

    def next_batch(baseline, document, admissions, profiles):
        """Fail on the second prepared world or falsely report repeated additions."""
        nonlocal count
        count += 1
        assert_stage(document, profiles, inputs[-1])
        if count == 2:
            raise ValueError("late assembler failure")
        offers = document["offers"] | {"300": {"dialogue": True}}
        result = {"added": [300], "admitted_routes": {300: {"source": "catalog"}}}
        return (document if problem == "nonprogress" else document | {"offers": offers}), result

    monkeypatch.setattr(tool, "assemble", next_batch)
    with pytest.raises(SystemExit) as failure:
        tool.main(command(inputs, output))
    assert failure.value.code == 2
    assert not output.parent.exists()
    assert not list(tmp_path.glob(".quest-world-*"))


def test_compile_does_not_stage_inside_mounted_inputs(inputs, tmp_path, monkeypatch):
    """Refuse an output under the mounted catalog before creating any temporary files."""
    import compile_quest_world as tool

    output = tmp_path / "cdn" / "new-parent" / "published"

    def unexpected_stage(*args):
        """Detect any attempt to write staging artifacts in the mounted tree."""
        pytest.fail("A stage was created inside the mounted input")

    monkeypatch.setattr(tool, "prepare_pass", unexpected_stage)
    with pytest.raises(SystemExit) as failure:
        tool.main(command(inputs, output))
    assert failure.value.code == 2
    assert not output.parent.exists()


def test_compile_rejects_lost_approved_offers_before_publication(inputs, tmp_path, monkeypatch, capsys):
    """Report lost routes even when a new route offsets the total count."""
    import compile_quest_world as tool

    def next_batch(baseline, document, admissions, profiles):
        """Simulate an earlier route that is no longer reachable after a map change."""
        assert_stage(document, profiles, inputs[-1])
        new = [] if "400" in document["offers"] else [400]
        return document | {"offers": document["offers"] | {"400": {}}}, {
            "added": new,
            "admitted_routes": {key: {} for key in new},
            "remaining": 2,
        }

    monkeypatch.setattr(tool, "assemble", next_batch)
    accepted = tmp_path / "approved.toml"
    accepted.write_text("[offers]\n200={}\n300={}\n")
    output = tmp_path / "new-parent" / "published"
    with pytest.raises(SystemExit) as failure:
        tool.main([*command(inputs, output), "--preserve-balance", str(accepted)])
    assert failure.value.code == 2
    assert "Missing previously approved offers: 300" in capsys.readouterr().err
    assert not output.parent.exists()
    assert accepted.read_text() == "[offers]\n200={}\n300={}\n"

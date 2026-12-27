"""Verify that the quest replay composes real CLI arguments and fails closed."""

import tomllib
from contextlib import contextmanager
from pathlib import Path

import pytest
import rebuild_quest_world as replay


def test_checked_in_recipe_reaches_connected_recovery_points_with_local_sources(tmp_path):
    """Check all bundled compiler and policy references in the published recipe.

    Args:
        tmp_path: Isolated destination for the replay plan.
    """
    data = tomllib.loads(replay.RECIPE.read_text(encoding="utf-8"))
    packs = data.get("combined_packs", {})
    steps = data["step"]
    commands = replay.plan_commands(steps, tmp_path, (), Path("input.apk"), Path("schema"), packs)
    assert sum(step.get("trade", False) for step in steps) == 1
    for cmd in commands:
        assert (replay.EXPERIMENTS / f"{cmd.tool}.py").is_file()
    required = {step["pack"] for step in steps if "pack" in step} - packs.keys()
    required.update(name for members in packs.values() for name in members)
    assert not [name for name in sorted(required) if not (replay.CONFIG / name).is_file()]
    assert commands[-1].world.name == "maps-v7-quests-2815-connected-safe.toml"
    assert commands[-1].combat.name == "lab-missions-v7-quests-2815.toml"


def one_step(name, **options):
    """Provide one recipe entry with the usual compiler arguments."""
    return dict(name=name, tool="attach_quest_trade" if options.get("trade") else "attach_test", **options)


def test_plan_threads_combat_and_applies_trade_once(tmp_path):
    """Pass the latest combat layer and switch to the trade command's flag once."""
    support = (tmp_path / "mask.toml", tmp_path / "vendor.toml")
    stages = [
        one_step("2530", bag=True),
        one_step("2759", combat=True, world_flag="--world-output"),
        one_step("2759-paperclip", trade=True, resources=False),
        one_step("2808", combat=True),
    ]
    planned = replay.plan_commands(stages, tmp_path, support, tmp_path / "global.apk", tmp_path / "schema.json")
    first, battle, trade, final = planned
    assert first.outputs == (
        tmp_path / "profiles/maps-v7-quests-2530.toml",
        tmp_path / "profiles/bag-v7-quests-2530.toml",
    )
    assert "--world-output" in battle.args
    assert trade.args[:8] == (
        "--profile",
        str(battle.outputs[0]),
        "--profile",
        str(battle.outputs[-1]),
        "--profile",
        str(support[0]),
        "--profile",
        str(support[1]),
    )
    assert "--apk" not in trade.args
    assert final.args[:4] == ("--config", str(trade.outputs[0]), "--config", str(battle.outputs[-1]))
    assert final.outputs[-1] == tmp_path / "profiles/lab-missions-v7-quests-2808.toml"


def test_repeated_trade_is_rejected(tmp_path):
    """Reject an invalid plan before it can modify the workspace."""
    stages = [one_step("one", trade=True), one_step("two", trade=True)]
    with pytest.raises(ValueError, match="Trade may be mounted only once"):
        replay.plan_commands(stages, tmp_path, (), Path("input.apk"), Path("schema"))


def test_failed_compiler_does_not_run_later_commands(tmp_path, monkeypatch):
    """Stop at a failed compiler and preserve existing input files."""
    source = tmp_path / "seed"
    source.write_bytes(b"input")
    build = tmp_path / "build"
    commands = replay.plan_commands([one_step("one"), one_step("two")], build, (), Path("input.apk"), Path("schema"))
    replay.prepare_output(build)
    observed = []

    def fail(stage, _logs):
        """Record the first attempted command, then reject it."""
        observed.append(stage.name)
        raise ValueError("failed command")

    monkeypatch.setattr(replay, "run_stage", fail)
    with pytest.raises(ValueError, match="failed command"):
        replay.execute(commands, build, [source])
    assert observed == ["one"]
    assert source.read_bytes() == b"input"


def test_destination_must_be_empty(tmp_path):
    """Leave a preexisting destination intact even when a replay is requested."""
    old = tmp_path / "existing.toml"
    old.write_bytes(b"prior profile")
    with pytest.raises(ValueError, match="empty output directory"):
        replay.prepare_output(tmp_path)
    assert old.read_bytes() == b"prior profile"


def test_mutated_seed_file_breaks_replay(tmp_path, monkeypatch):
    """Report a compiler that modified an externally supplied input."""
    source = tmp_path / "source.toml"
    source.write_text("value = 1", encoding="utf-8")
    build = tmp_path / "build"
    replay.prepare_output(build)
    commands = replay.plan_commands([one_step("one")], build, (), Path("input.apk"), Path("schema"))

    def mutate(_stage, _logs):
        """Simulate an accidental write to the original input."""
        source.write_text("value = 2", encoding="utf-8")

    monkeypatch.setattr(replay, "run_stage", mutate)
    with pytest.raises(ValueError, match="A source file changed"):
        replay.execute(commands, build, [source])


def test_relocation_changes_only_copied_paths(tmp_path):
    """Keep the original file and copy amended path prefixes into the workspace."""
    original = tmp_path / "source.toml"
    original.write_text('client = "C:/Asset Volume/cache/item.json"\ntext = "Other asset"\n', encoding="utf-8")
    build = tmp_path / "build"
    replay.prepare_output(build)
    replay.stage_seeds(
        [(original, Path("profiles/source.toml"))],
        build,
        [("C:/Asset Volume", "/opt/asset mirror")],
    )
    rewritten = (build / "profiles/source.toml").read_text(encoding="utf-8")
    assert "/opt/asset mirror/cache/item.json" in rewritten
    assert "Other asset" in rewritten
    assert "C:/Asset Volume" in original.read_text(encoding="utf-8")


def test_replay_shares_source_catalog_scope_between_steps(tmp_path, monkeypatch):
    """Keep the same read-only catalog scope around each compiler invocation."""
    active = []
    observed = []

    @contextmanager
    def scope():
        """Provide a single identifiable scope around the build."""
        active.append(object())
        yield

    def observe(command, _logs):
        """Record the cache scope visible to one stage."""
        assert active
        observed.append((command.name, active[-1]))

    build = tmp_path / "build"
    replay.prepare_output(build)
    commands = replay.plan_commands([one_step("one"), one_step("two")], build, (), Path("input.apk"), Path("schema"))
    monkeypatch.setattr(replay, "cache_catalog_reads", scope, raising=False)
    monkeypatch.setattr(replay, "run_stage", observe)
    replay.execute(commands, build, [])
    assert [name for name, _ in observed] == ["one", "two"]
    assert len(active) == 1
    assert observed[0][1] is observed[1][1]


@pytest.mark.parametrize("bag_link", ["seed-bag.toml", "missing-bag.toml"])
def test_route_compiler_can_keep_the_inherited_bag(tmp_path, monkeypatch, bag_link):
    """Allow omitted route bags only when the installed bag remains available."""
    replay.prepare_output(tmp_path)
    seed = tmp_path / "profiles/seed-bag.toml"
    seed.write_text("[items]\n", encoding="utf-8")
    tool = tmp_path / "attach_quest_route_cases.py"
    document = f"[scenario.profiles]\nbag = {bag_link!r}\n"
    tool.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "path = Path(sys.argv[sys.argv.index('--world-output') + 1])\n"
        f"path.write_text({document!r}, encoding='utf-8')\n",
        encoding="utf-8",
    )
    (command,) = replay.plan_commands(
        [
            dict(name="route", tool=tool.stem, resources=False, bag=True, world_flag="--world-output"),
        ],
        tmp_path,
        (),
        Path("unused.apk"),
        Path("unused.schema"),
    )
    monkeypatch.setattr(replay, "EXPERIMENTS", tmp_path)
    if bag_link == seed.name:
        replay.run_stage(command, tmp_path / "logs")
        assert command.world.is_file()
        assert not command.outputs[1].exists()
    else:
        with pytest.raises(ValueError, match="missing-bag"):
            replay.run_stage(command, tmp_path / "logs")


def test_ordered_copy_trials_keep_the_frost_combat(tmp_path):
    """Keep combat 2653 when the next route pack stages no enemies."""
    steps = tomllib.loads(replay.RECIPE.read_text(encoding="utf-8"))["step"]
    planned = replay.plan_commands(steps, tmp_path, (), Path("unused.apk"), Path("unused.schema"))
    after_ordered = next(command for command in planned if command.name == "2663")
    assert after_ordered.args[3].endswith("lab-missions-v7-quests-2653.toml")


def test_void_shore_reuses_the_final_combat_and_support_layers(tmp_path):
    """Plan the lower shore directly after 2815 without new combat or bag outputs."""
    steps = tomllib.loads(replay.RECIPE.read_text(encoding="utf-8"))["step"]
    support = tuple(tmp_path / filename for filename in ("mask.toml", "vendor.toml", "shops.toml", "stone.toml"))
    planned = replay.plan_commands(steps, tmp_path, support, Path("unused.apk"), Path("unused.schema"))
    index = next(i for i, stage in enumerate(planned) if stage.name == "2815")
    assert len(planned) > index + 1, "The recipe omitted the lower Void shore"
    previous, shore = planned[index : index + 2]
    assert shore.name == "2815-void-lower-shore"
    assert shore.tool == "attach_quest_field_maps"
    assert shore.combat == previous.combat
    assert shore.outputs == (tmp_path / "profiles/maps-v7-quests-2815-void-lower-shore.toml",)
    configs = tuple(
        value for layer in (previous.world, previous.combat, *support) for value in ("--config", str(layer))
    )
    assert shore.args == (
        *configs,
        "--pack",
        str(replay.CONFIG / "quest-void-lower-shore.toml"),
        "--output",
        str(shore.world),
    )


def test_chapter_links_require_both_resource_tables_and_the_current_world(tmp_path):
    """Reuse the shore and previous combat while resolving the current numeric limits.

    Args:
        tmp_path: Isolated destination for the replay plan.
    """
    steps = tomllib.loads(replay.RECIPE.read_text(encoding="utf-8"))["step"]
    planned = replay.plan_commands(steps, tmp_path, (), Path("local.apk"), Path("release.cs"))
    index = next(i for i, stage in enumerate(planned) if stage.name == "2815-void-lower-shore")
    shore, linked = planned[index : index + 2]
    assert linked.tool == "attach_quest_chapter_links"
    assert linked.combat == shore.combat
    assert linked.outputs == (tmp_path / "profiles/maps-v7-quests-2815-linked.toml",)
    assert linked.args == (
        "--config",
        str(shore.world),
        "--config",
        str(shore.combat),
        "--apk",
        "local.apk",
        "--schema",
        "release.cs",
        "--pack",
        str(replay.CONFIG / "quest-chapter-links.toml"),
        "--output",
        str(linked.world),
    )


def test_recovery_overlay_keeps_the_chapter_links_and_inherited_combat(tmp_path):
    """Pass the linked world and its support layers to the recovery compiler.

    Args:
        tmp_path: Stand-in directory for a new build.
    """
    steps = tomllib.loads(replay.RECIPE.read_text(encoding="utf-8"))["step"]
    support = (tmp_path / "mask.toml", tmp_path / "shop.toml")
    planned = replay.plan_commands(steps, tmp_path, support, Path("unused.apk"), Path("unused.cs"))
    linked, safe = planned[-2:]
    assert linked.name == "2815-linked"
    assert safe.tool == "attach_quest_recovery_points"
    assert safe.combat == linked.combat
    assert safe.outputs == (safe.world,)
    configs = tuple(value for layer in (linked.world, linked.combat, *support) for value in ("--config", str(layer)))
    assert safe.args == (
        *configs,
        "--pack",
        str(replay.CONFIG / "quest-recovery-points.toml"),
        "--output",
        str(safe.world),
    )

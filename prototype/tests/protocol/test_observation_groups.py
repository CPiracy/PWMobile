"""Separate normal game packets and synthetic fixtures even when they share an opcode."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from protocol import observe_global


@pytest.fixture
def run(tmp_path):
    """Build two sources of the same reply plus one skipped and one failed case.

    Args:
        tmp_path: Isolated directory for the numerical report.

    Returns:
        A local observation session with the five designated fixture methods.
    """
    sources = (
        "test_global_game::test_world",
        "test_authored_guild_alliance::test_authority_view_keeps_its_roster_when_alliance_is_enabled",
        "test_global_game::test_native_member_authority",
        "test_global_game::test_map_lab_loads_a_profile_and_transfers_the_owned_role",
        "test_global_game::test_map_lab_places_points_on_the_ready_scene_surface",
        "test_cuju_board::test_copy_and_cuju_results_are_ordered_with_a_concurrent_scene_transfer",
        "test_global_game::test_skipped",
        "test_global_game::test_bad_teardown",
    )
    items = []
    for index, case in enumerate(sources):
        module, name = case.split("::")
        items.append(SimpleNamespace(path=Path(module + ".py"), originalname=name, nodeid=f"{index}[private-value]"))
    options = {"--global-fields": True, "--global-audit": tmp_path / "audit.json"}
    config = SimpleNamespace(option=SimpleNamespace(), getoption=lambda key, default=None: options.get(key, default))
    observe_global.pytest_configure(config)
    for index, item in enumerate(items):
        config.global_passed.add(item.nodeid)
        config.global_counts[item.nodeid]["GC", 11279, "exact"] = index + 1
        config.global_fields[item.nodeid].add(("GC", 11279, (index + 1,)))
    config.global_failed = {case.nodeid for case in items[-2:]}
    return SimpleNamespace(items=items, config=config, options=options)


@pytest.mark.parametrize("split", [False, True])
def test_shared_replies_keep_their_own_counts_and_paths(run, split):
    """Keep only complete test cases and avoid persisting their parameter values.

    Args:
        run: Local observation session.
        split: Separate synthetic sources or keep the historical combined report.
    """
    run.options["--global-split-fixtures"] = split
    observe_global.pytest_collection_finish(run)
    observe_global.pytest_sessionfinish(run, 0)
    saved = run.options["--global-audit"].read_text(encoding="utf-8")
    assert "private-value" not in saved
    report = json.loads(saved)
    assert report["excluded"] == 2
    if split:
        assert set(report["fixtures"]) == {"guild", "controls"}
        samples = [(report, [1]), (report["fixtures"]["guild"], [2, 3]), (report["fixtures"]["controls"], [4, 5, 6])]
    else:
        assert "fixtures" not in report
        samples = [(report, [1, 2, 3, 4, 5, 6])]
    for sample, tags in samples:
        assert sample["passed"] == len(tags)
        assert sample["observations"] == {"GC:11279": {"exact": sum(tags)}}
        assert sample["field_paths"] == {"GC:11279": [[tag] for tag in tags]}


def test_missing_fixture_at_collection_is_an_error(run):
    """Block a split with an omitted or renamed lab test.

    Args:
        run: Local observation session.
    """
    run.options["--global-split-fixtures"] = True
    run.items.pop(2)
    with pytest.raises(pytest.UsageError, match="test_native_member_authority"):
        observe_global.pytest_collection_finish(run)

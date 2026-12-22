"""Check generated overlays with the independently authored synthetic world fixture."""

import json
import re
from functools import partial
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import pytest
import validate_authored_overlay as tool
from compile_authored_mission_rules import compile_plan, export_toml
from inspect_missing_missions import main as inspect_missing
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world


@pytest.fixture
def overlay_inputs(world, tmp_path, capsys):
    """Prepare disjoint base rules and rewards, and compile two explicit continuations.

    Args:
        world: Parsed synthetic two-city profile.
        tmp_path: Isolated directory for authored sources and the generated draft.
        capsys: Capture the reference report.

    Returns:
        Base profile paths, generated draft path and decoded compiled draft.
    """
    rewards = setup_guide_deliveries(world, tmp_path)
    for parent, mission, limit, logic, bonus in (
        (831, 7199, 940099, 950099, 960099),
        (7199, 7201, 940101, 950101, 960101),
        (854, 7202, 940102, 950102, 95),
        (7201, 7203, 940103, 950103, 960101),
    ):
        add_synthetic_continuation(tmp_path, parent, mission, limit, logic, 3, 2.5, bonus_id=bonus)
    (tmp_path / "base-rules.json").write_text(
        json.dumps(
            [
                {
                    "limit_id": 940099,
                    "logic_id": 950099,
                    "mission_id": 7199,
                    "bonus_id": 960099,
                    "action": {"complete_on_accept": True},
                }
            ]
        )
    )
    extra = tmp_path / "extra-rewards.json"
    extra.write_text(json.dumps({"960099": {"experience": 4, "silver": 6}}))
    existing = tmp_path / "existing.toml"
    existing.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["rewards.json","extra-rewards.json"]\nmission_rules=["base-rules.json"]\n'
    )
    maps = tmp_path / "maps.toml"
    maps.write_text("[scenario.profiles.scene]\nrequire_ground_contact=true\n")
    profiles = [tmp_path / "world.toml", maps, existing]
    arguments = [item for path in profiles for item in ("--profile", str(path))]
    inspect_missing([*arguments, "--references"])
    report = json.loads(capsys.readouterr().out)
    assert [row["mission_id"] for row in report["missions"]] == [7201, 7202, 7203]
    compiled = compile_plan(
        report,
        {
            "templates": {
                "new": {"rule": {"action": {"complete_on_accept": True}}, "reward": {"experience": 2, "silver": 3}},
                "existing": {
                    "rule": {"action": {"complete_on_accept": True}},
                    "reward": {"experience": 95, "silver": 11},
                },
            },
            "assignments": [
                {"template": "new", "mission_ids": [7201]},
                {"template": "existing", "mission_ids": [7202]},
            ],
        },
        existing_rewards=json.loads(rewards.read_text()) | json.loads(extra.read_text()),
    )
    assert compiled["fixed_rewards"] == {"960101": {"experience": 2, "silver": 3}}
    draft = tmp_path / "draft.json"
    draft.write_text(json.dumps(compiled))
    return profiles, draft, compiled


@pytest.mark.parametrize("input_format", ["draft", "review"])
def test_validate_overlay_preserves_inputs_and_reports_remaining_gaps(
    tmp_path, capsys, monkeypatch, overlay_inputs, input_format
):
    """Validate additions and their reused reward without opening storage or transport.

    Args:
        tmp_path: Disposable directory for the original profile and compiled draft.
        capsys: Capture the diagnostic CLI output.
        monkeypatch: Refuse any database connection or socket construction.
        overlay_inputs: Independent base profile and compiled draft.
        input_format: Compiled JSON or the compiler-generated TOML review directory.
    """
    profiles, draft, compiled = overlay_inputs
    if input_format == "review":
        review = tmp_path / "review"
        export_toml(review, compiled)
        selection = ["--review-dir", str(review)]
    else:
        selection = ["--compiled-draft", str(draft)]
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    with monkeypatch.context() as patch:
        patch.setattr("socket.socket", Mock(side_effect=AssertionError("transport opened")))
        patch.setattr("sqlite3.connect", Mock(side_effect=AssertionError("database opened")))
        patch.setattr("sqlite3.dbapi2.connect", Mock(side_effect=AssertionError("database opened")))
        patch.setattr(tool, "TemporaryDirectory", partial(TemporaryDirectory, dir=tmp_path))
        arguments = [item for path in profiles for item in ("--profile", str(path))]
        tool.main([*arguments, *selection])
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "draft_validated"
    assert result["validation_scope"] == "loader_and_static_acceptance"
    assert result["base_configured_missions"] == 6
    assert result["overlay_configured_missions"] == 8
    assert result["added_mission_ids"] == [7201, 7202]
    assert result["updated_existing_routes"] == []
    assert result["added_reward_definition_totals"] == {"experience": 97, "silver": 14, "skill_soul": 0, "items": []}
    assert any("7203" in gap for gap in result["remaining_acceptance_gaps"])
    assert "Missing SceneClass for mounted scene coverage" in result["remaining_acceptance_gaps"]
    assert "shop: missing catalogue" in result["remaining_acceptance_gaps"]
    assert result["remaining_acceptance_gap_count"] == len(result["remaining_acceptance_gaps"])
    after = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    assert after == before
    assert not list(tmp_path.glob("pwm-authored-overlay-*"))


def test_overlay_counts_shared_rewards_per_added_mission(overlay_inputs):
    """Sum each added mission's reward definition, including a reused bonus.

    Args:
        overlay_inputs: Independent base profile and compiled draft.
    """
    profiles, _, draft = overlay_inputs
    draft["rules"].append(draft["rules"][0] | {"mission_id": 7203, "limit_id": 940103, "logic_id": 950103})
    draft["assigned_mission_ids"].append(7203)
    draft["fixed_rewards"]["960101"].update(
        skill_soul=4, items=[{"item_id": 980102, "quantity": 2}, {"item_id": 980101, "quantity": 3}]
    )
    maps = profiles[1]
    maps.write_text(
        maps.read_text() + "\n[scenario.profiles.bag]\nslots=5\n"
        "items.980101={max_stack=10,bound=true}\nitems.980102={max_stack=10,bound=true}\n"
    )
    result = tool.validate_overlay(profiles, draft)
    assert result["added_mission_ids"] == [7201, 7202, 7203]
    assert result["added_reward_definition_totals"] == {
        "experience": 99,
        "silver": 17,
        "skill_soul": 8,
        "items": [{"item_id": 980101, "quantity": 6}, {"item_id": 980102, "quantity": 4}],
    }


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("stale", "Incompatible bonus reference for authored mission 7201"),
        ("overlap", "Already configured missions.*7199"),
        ("unrelated_reward", "Unrelated compiled fixed rewards.*999999"),
        ("identity_mismatch", "Compiled rule mission identities do not match"),
        ("missing_guard", "Missing bonus identity or fallback reward"),
        ("duplicate_assignment", "Expected distinct positive assigned mission IDs"),
        ("duplicate_reward", "Duplicate starter bonus IDs"),
        ("invalid_reward", "Invalid mission experience award"),
        ("invalid_action", "complete_on_accept"),
    ],
)
def test_overlay_rejects_invalid_drafts(overlay_inputs, case, error):
    """Reject stale, overlapping or structurally misleading drafts.

    Args:
        overlay_inputs: Independent base profile and compiled draft.
        case: Specific invalid overlay variant.
        error: Expected diagnostic.
    """
    profiles, _, draft = overlay_inputs
    if case == "stale":
        draft["rules"][0]["bonus_id"] = 960999
        draft["fixed_rewards"]["960999"] = draft["fixed_rewards"].pop("960101")
    elif case == "overlap":
        draft["rules"][0].update(mission_id=7199, limit_id=940099, logic_id=950099, bonus_id=960099)
        draft["assigned_mission_ids"][0] = 7199
        draft["fixed_rewards"].clear()
    elif case == "unrelated_reward":
        draft["fixed_rewards"]["999999"] = {"experience": 1, "silver": 0}
    elif case == "identity_mismatch":
        draft["assigned_mission_ids"][1] = 7203
    elif case == "missing_guard":
        del draft["rules"][0]["bonus_id"]
    elif case == "duplicate_assignment":
        draft["assigned_mission_ids"][1] = draft["assigned_mission_ids"][0]
    elif case == "duplicate_reward":
        draft["fixed_rewards"]["95"] = {"experience": 95, "silver": 11}
    elif case == "invalid_reward":
        draft["fixed_rewards"]["960101"]["experience"] = -1
    elif case == "invalid_action":
        draft["rules"][0]["action"]["complete_on_accept"] = False
    with pytest.raises(ValueError, match=error):
        tool.validate_overlay(profiles, draft)


@pytest.mark.parametrize(
    ("case", "error"),
    [
        ("stale", "Incompatible bonus reference for authored mission 7201"),
        ("duplicate_selector", "Expected distinct positive assigned mission IDs"),
        ("missing_selector", "Expected distinct positive assigned mission IDs"),
        ("unrelated_reward", "Unrelated compiled fixed rewards.*999999"),
        ("missing_reward", "Missing or invalid reward for mission 7201"),
        ("duplicate_base_reward", "Duplicate starter bonus IDs"),
        ("duplicate_reward_field", "rewards.toml"),
        ("invalid_native_value", "Invalid compiled draft value"),
    ],
)
def test_overlay_rejects_invalid_review_edits(tmp_path, capsys, overlay_inputs, case, error):
    """Validate the edited TOML documents instead of trusting the original compiler output.

    Args:
        tmp_path: Disposable directory for the original draft and edited review documents.
        capsys: Capture the CLI diagnostics.
        overlay_inputs: Independent base profile and compiled draft.
        case: Specific invalid manual edit.
        error: Expected diagnostic from the normal validation path.
    """
    profiles, _, draft = overlay_inputs
    review = tmp_path / "review"
    export_toml(review, draft)
    rules = review / "rules.toml"
    rewards = review / "rewards.toml"
    if case == "stale":
        rules.write_text(rules.read_text().replace("bonus_id = 960101", "bonus_id = 960999"))
        rewards.write_text(rewards.read_text().replace('"960101"', '"960999"'))
    elif case == "duplicate_selector":
        rules.write_text(rules.read_text().replace("mission_id = 7202", "mission_id = 7201"))
    elif case == "missing_selector":
        rules.write_text(rules.read_text().replace("mission_id = 7201\n", ""))
    elif case == "unrelated_reward":
        rewards.write_text(rewards.read_text() + '\n[rewards."999999"]\nexperience = 1\nsilver = 0\n')
    elif case == "missing_reward":
        rewards.write_text("[rewards]\n")
    elif case == "duplicate_base_reward":
        rewards.write_text(rewards.read_text() + '\n[rewards."95"]\nexperience = 95\nsilver = 11\n')
    elif case == "duplicate_reward_field":
        rewards.write_text(rewards.read_text().replace("experience = 2", "experience = 2\nexperience = 5"))
    elif case == "invalid_native_value":
        rewards.write_text(rewards.read_text().replace("experience = 2", "experience = 2026-01-01"))
    before = {path: path.read_bytes() for path in (rules, rewards)}
    arguments = [item for path in profiles for item in ("--profile", str(path))]
    with pytest.raises(SystemExit) as failure:
        tool.main([*arguments, "--review-dir", str(review)])
    assert failure.value.code == 2
    assert re.search(error, capsys.readouterr().err)
    assert {path: path.read_bytes() for path in (rules, rewards)} == before


@pytest.mark.parametrize("selection", [[], ["--compiled-draft", "draft.json", "--review-dir", "review"]])
def test_overlay_requires_exactly_one_draft_source(capsys, selection):
    """Reject absent or competing draft inputs before reading profile files.

    Args:
        capsys: Capture the CLI diagnostics.
        selection: No draft source or both incompatible options.
    """
    with pytest.raises(SystemExit) as failure:
        tool.main(["--profile", "unused.toml", *selection])
    assert failure.value.code == 2
    assert "--compiled-draft" in capsys.readouterr().err


@pytest.mark.parametrize("route", ["alternative", "automatic"])
def test_overlay_reports_an_existing_mission_route_expansion(world, tmp_path, route):
    """Report an explicitly authored relationship added to a previously configured route.

    Args:
        world: Parsed synthetic two-city profile.
        tmp_path: Isolated catalog and authoring documents.
        route: Newly available declared parent or automatic successor.
    """
    setup_guide_deliveries(world, tmp_path)
    add_synthetic_continuation(tmp_path, 831, 7199, 940099, 950099, 3, 2.5, bonus_id=960099)
    predecessor = 902 if route == "alternative" else 7199
    add_synthetic_continuation(tmp_path, predecessor, 7201, 940101, 950101, 3, 2.5, bonus_id=960101)
    base_rule = {
        "limit_id": 940099,
        "logic_id": 950099,
        "mission_id": 7199,
        "bonus_id": 960099,
        "action": {"complete_on_accept": True},
    }
    added_rule = {
        "limit_id": 940101,
        "logic_id": 950101,
        "mission_id": 7201,
        "bonus_id": 960101,
        "action": {"complete_on_accept": True},
    }
    if route == "alternative":
        base_rule["prerequisite_alternatives"] = [831, 7201]
        for path in tmp_path.rglob("MisBase_JD.txt"):
            header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
            next(row for row in rows if row[0] == "7201")[header.index("NextMisID0")] = "7199"
            path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        expected = {"prerequisites": [831, 7201], "auto_accept_next": None}
    else:
        added_rule["automatic_from"] = [{"mission_id": 7199, "column": "NextMisID0"}]
        for path in tmp_path.rglob("MisBase_JD.txt"):
            header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
            header.append("AutoAcceptTrigerType")
            for row in rows:
                row.append("1" if row[0] == "7201" else "0")
                if row[0] == "7201":
                    row[header.index("AutoAccept")] = "1"
            path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
            locations = path.with_name("MisDictionary_JD.txt")
            header, *rows = [line.split("\t") for line in locations.read_text().splitlines()]
            target = next(row for row in rows if row[0] == "7201")
            for name in ("AceptNpcSceneID", "AceptNpcDataID"):
                target[header.index(name)] = "-1"
            locations.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        expected = {"prerequisites": [831], "auto_accept_next": 7201}
    (tmp_path / "base-rules.json").write_text(json.dumps([base_rule]))
    (tmp_path / "base-rewards.json").write_text(json.dumps({"960099": {"experience": 4, "silver": 6}}))
    existing = tmp_path / "existing.toml"
    existing.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["rewards.json","base-rewards.json"]\nmission_rules=["base-rules.json"]\n'
    )
    draft = {
        "rules": [added_rule],
        "fixed_rewards": {"960101": {"experience": 2, "silver": 3}},
        "assigned_mission_ids": [7201],
    }
    result = tool.validate_overlay([tmp_path / "world.toml", existing], draft)
    assert result["added_mission_ids"] == [7201]
    assert result["updated_existing_routes"] == [
        {
            "mission_id": 7199,
            "before": {"prerequisites": [831], "auto_accept_next": None},
            "after": expected,
        }
    ]

"""Verify authored replacements of old dialogue gates by forked menus."""

import tomllib
from pathlib import Path

import pytest
import tomlkit
from attach_quest_choice_outcomes import author_choices, validate_selected_limits
from prepare_quest_level_nine import order_quests

from pwm.game.global_missions import parse_missions

CONTACT = {"data_id": 6387, "position": [108.4, 299.18, 43.19], "radius": 0.8}
START = {"data_id": 5657, "position": [120.64, 299.48, 72.14], "radius": 0.8}


@pytest.fixture
def calamity():
    """Load the authored choice package with its previous report routes.

    Returns:
        Earlier rows keyed by mission and a fresh choice package.
    """
    pack = Path(__file__).parents[2] / "config/acceptance/quest-calamity-choices.toml"
    rows = {}
    for key, parent in ((5650, None), (5633, None), (5652, 5633), (5653, 5652), (5656, 5653), (5658, 5656)):
        row = dict(mission_id=key, scene_class=11, npc=START, turn_in_npc=CONTACT, action={"speak": True}, silver=1)
        if parent:
            row["prerequisite_id"] = parent
        rows[key] = tomlkit.item(row)
    return rows, tomllib.loads(pack.read_text(encoding="utf-8"))


def test_selected_reports_replace_only_the_named_legacy_gates(calamity):
    """Require one chosen report, a single merge and a choice before the final report."""
    rows, pack = calamity
    menus, bridges, battles = author_choices(rows.values(), pack)
    assert not bridges and not battles
    assert set(menus) == {5651, 5654, 5655, 5657}
    assert menus[5654]["excluded_missions"] == [5655, 5653]
    assert all(menu["access"]["min_level"] == 79 for menu in menus.values())
    rules = [row.unwrap() for row in rows.values()]
    for rule in rules:
        if rule["npc"] == {"json_null": True}:
            rule["npc"] = None
    loaded = parse_missions(order_quests([*rules, *menus.values()]))
    for key, expected in ((5652, (5651,)), (5653, (5651,)), (5656, (5654, 5655)), (5658, (5657,))):
        report = loaded[key]
        assert report.npc is None and not report.choice_alternative
        assert report.prerequisites == expected and report.choice_parents == expected
        assert report.merge_choices == (key == 5656)
        assert rows[key]["silver"] == 1
        assert rows[key]["turn_in_npc"] == CONTACT


@pytest.mark.parametrize("problem", ("parent", "declaration", "contact", "cost", "duplicate", "unshared", "mutex"))
def test_replacement_refuses_incompatible_legacy_or_choice_routes(calamity, problem):
    """Do not silently remove another requirement or appropriate an unreviewed route."""
    rows, pack = calamity
    if problem == "parent":
        rows[5656]["prerequisite_id"] = 5633
    elif problem == "declaration":
        pack["selected_reports"][2]["menus"] = [5654]
    elif problem == "contact":
        rows[5652]["turn_in_npc"] = START
    elif problem == "cost":
        rows[5653]["action"] = {"pay_silver": 1}
    elif problem == "duplicate":
        pack["selected_reports"].append(pack["selected_reports"][0])
    elif problem == "unshared":
        pack["menus"][1]["right"] = 6000
    elif problem == "mutex":
        del pack["menus"][2]["exclude"]
    with pytest.raises(ValueError):
        author_choices(rows.values(), pack)


@pytest.mark.parametrize(
    "key, change",
    [
        (5651, {"m_LowLevel": 79}),
        (5652, {"m_PreMisIDNot": []}),
        (5656, {"m_PreMisIDOr": [5654]}),
        (5658, {"m_IsLoop": 1}),
    ],
)
def test_selected_source_limits_do_not_silently_change(calamity, key, change):
    """Keep local substitutions separate from mounted levels and admission conditions."""
    _, pack = calamity
    parents = {
        5651: [5650],
        5652: [5651],
        5653: [5651],
        5654: [5652],
        5655: [5653],
        5656: [5654, 5655],
        5657: [5656],
        5658: [5657],
    }
    siblings = {5652: [5653], 5653: [5652], 5654: [5655], 5655: [5654]}
    base = {n: {"LimitID": str(n + 10)} for n in parents}
    limits = {
        n + 10: {"m_LowLevel": 999, "m_PreMisIDOr": route, "m_PreMisIDNot": siblings.get(n, [])}
        for n, route in parents.items()
    }
    validate_selected_limits(pack, base, limits)
    limits[key + 10].update(change)
    with pytest.raises(ValueError, match=str(key)):
        validate_selected_limits(pack, base, limits)

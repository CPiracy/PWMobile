"""Resolve localized level thresholds before any mission is activated."""

import csv

import pytest
import tomlkit
from compile_quest_balance import Goal
from quest_level_goals import materialize_levels, resolve_levels


@pytest.mark.parametrize(
    "cn,en,expected",
    [
        ("升到1转59级 [ABC123]奖励7[-]", "Reach Ascended 1 Lv.59", (1, 59, "CN+EN", None)),
        ("角色等级达到80级", "Character Reaches Lv.80", (0, 80, "CN+EN", None)),
        ("升至61级", None, (0, 61, "CN", None)),
        (None, "Reach A4 Lv. 60 [ABC123]Bonus 7[-]", (4, 60, "EN", None)),
        ("升到1转59级", "Reach A2 Lv.59", (None, None, None, "locale_conflict")),
        ("升到1转59级", "Read a letter", (None, None, None, "unrecognized_EN")),
        (None, None, (0, 10, "authored", None)),
        ("Unknown", None, (None, None, None, "unrecognized_CN")),
        (
            "提升至20级 [ABC123]测试[-]",
            "Reach Lv.20 and Paint a Test Square",
            (0, 20, "CN+EN", None),
        ),
        ("升到20级", "Reach Lv.20 and Reach Lv.30", (None, None, None, "unrecognized_EN")),
    ],
)
def test_resolve_levels_prefers_agreeing_mounted_thresholds(tmp_path, cn, en, expected):
    """Use explicit mounted thresholds and keep a localized conflict isolated.

    Args:
        tmp_path: Isolated catalog directory.
        cn: Optional first objective.
        en: Optional translated objective.
        expected: Resolved threshold and source or conflict.
    """
    for locale, trace in (("CN", cn), ("EN", en)):
        directory = tmp_path / "UpdateResPackage" / "ResData" / locale / "Table"
        directory.mkdir(parents=True)
        with (directory / "MisDictionary_JD.txt").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(["Id", "TraceText0"])
            if trace is not None:
                writer.writerow([10, trace])
            writer.writerow([20, "升到50级" if locale == "CN" else "Reach Lv.50"])
    goals = {key: Goal(kind="reach_level", pay="brief", ids=[key], stage=0, level=10) for key in (10, 20)}
    result = resolve_levels(tmp_path, goals)
    assert tuple(result[10][field] for field in ("stage", "level", "source", "reason")) == expected
    assert result[10].get("additional_text", False) == (en == "Reach Lv.20 and Paint a Test Square")
    assert result[20] == {"stage": 0, "level": 50, "source": "CN+EN", "reason": None}


def test_materialize_levels_splits_priced_groups_and_keeps_author_choices(tmp_path):
    """Split only threshold rows in the exported plan and honor explicit gaps.

    Args:
        tmp_path: Isolated catalog directory.
    """
    directory = tmp_path / "UpdateResPackage" / "ResData" / "EN" / "Table"
    directory.mkdir(parents=True)
    source = directory / "MisDictionary_JD.txt"
    source.write_text("Id\tTraceText0\n10\tReach Lv.5\n20\tReach A1 Lv.2\n", encoding="utf-8")
    plan = tomlkit.parse(
        "# Profile\ngoals = [\n"
        '    {kind="reach_level", pay="local", ids=[10,20]},\n'
        '    {kind="speak", pay="brief", ids=[30]}, # Unrelated\n'
        '    {kind="reach_level", pay="local", ids=[40], level=4, stage=0},\n'
        "]\n[offers.30]\n"
    )
    materialize_levels(plan, tmp_path)
    written = plan.as_string()
    assert "# Profile" in written and "# Unrelated" in written
    goals = tomlkit.parse(written).unwrap()["goals"]
    assert [(g["ids"], g.get("level"), g.get("stage"), g["pay"]) for g in goals] == [
        ([10], 5, 0, "local"),
        ([20], 2, 1, "local"),
        ([30], None, None, "brief"),
        ([40], 4, 0, "local"),
    ]
    assert plan["offers"].unwrap() == {"30": {}}
    materialize_levels(plan, tmp_path)
    assert plan.as_string() == written


@pytest.mark.parametrize("trace", [None, "Broken goal", "Reach Lv.5 and Find a Test Cube"])
def test_materialize_levels_requires_evidence_and_never_activates_a_partial_objective(tmp_path, trace):
    """Refuse an absent, unrecognized or compound level instead of losing checks.

    Args:
        tmp_path: Isolated catalog directory.
        trace: Optional mounted text for the last mission.
    """
    directory = tmp_path / "UpdateResPackage" / "ResData" / "EN" / "Table"
    directory.mkdir(parents=True)
    data = "Id\tTraceText0\n10\tReach Lv.7\n"
    if trace is not None:
        data += f"20\t{trace}\n"
    (directory / "MisDictionary_JD.txt").write_text(data, encoding="utf-8")
    plan = tomlkit.parse('goals = [{kind="reach_level", pay="test", ids=[10,20]}]\n[offers.20]\n')
    previous = plan.as_string()
    with pytest.raises(ValueError, match="20"):
        materialize_levels(plan, tmp_path)
    assert plan.as_string() == previous

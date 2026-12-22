"""Exercise fixed starter reward selection from synthetic local tables."""

import json

import pytest


def reward_row(experience, silver=0):
    """Return a fixed decoded reward row for the existing converter."""
    return {
        "m_Exp": experience,
        "m_Money": silver,
        "m_GoldIssueRandomId": 0,
        "m_ChoosedID": 0,
        "m_ProItemID": [],
        "m_ProNum": [],
        "m_ItemID": [],
        "m_ItemNum": [],
        "m_ToolID": [],
        "m_ToolNum": [],
    }


@pytest.fixture
def local_tables(tmp_path):
    """Write two agreeing localized copies with an unrelated profession."""
    for language in ("EN", "ES"):
        table = tmp_path / "UpdateResPackage" / "ResData" / language / "Table"
        table.mkdir(parents=True)
        (table / "ProfessionConfig_Com_JD.txt").write_text(
            "Id\tXinShouMisId\n0\t101\n1\t101\n2\t102\n3\t103\n", encoding="utf-8"
        )
        (table / "MisBase_JD.txt").write_text("Id\tBonusID\n101\t201\n102\t202\n103\t203\n", encoding="utf-8")
    return tmp_path


def test_export_selects_only_referenced_fixed_bonus_rows(local_tables):
    """Deduplicate shared starter rewards and exclude unrequested rows."""
    from prepare_starter_rewards import starter_rewards

    rows = {
        "201": reward_row(10, 20) | {"m_SkillSoul": 2},
        "202": reward_row(30) | {"m_ToolID": [99], "m_ToolNum": [1]},
        "203": reward_row(50) | {"m_ChoosedID": 77},
    }
    assert starter_rewards(local_tables, [0, 1, 2], rows) == {
        "201": {"experience": 10, "silver": 20, "items": [], "skill_soul": 2},
        "202": {"experience": 30, "silver": 0, "items": [{"item_id": 99, "quantity": 1}]},
    }


@pytest.mark.parametrize("rows", [{}, {"201": reward_row(10) | {"m_ChoosedID": 77}}])
def test_export_rejects_missing_or_conditional_reward(local_tables, rows):
    """Reject referenced data that cannot be represented as fixed rewards."""
    from prepare_starter_rewards import starter_rewards

    with pytest.raises(ValueError, match=r"MisBonus\[201\]"):
        starter_rewards(local_tables, [0], rows)


def test_cli_writes_local_json_only_after_validation(local_tables, capsys):
    """Emit the selected reward mapping and leave the input unchanged."""
    from prepare_starter_rewards import main

    source = local_tables / "bonus.json"
    original = json.dumps({"201": reward_row(10, 20)})
    source.write_text(original, encoding="utf-8")
    output = local_tables / "starter-rewards.json"
    args = ["--cdn-root", str(local_tables), "--bonus-rows", str(source), "--profession", "0", "--output", str(output)]
    main(args)
    expected = {"201": {"experience": 10, "silver": 20, "items": []}}
    assert json.loads(output.read_text(encoding="utf-8")) == expected
    assert source.read_text(encoding="utf-8") == original
    with pytest.raises(SystemExit) as failure:
        main(args + ["--profession", "2"])
    assert failure.value.code == 2
    source.write_text(original.replace('"m_Exp": 10', '"m_Exp": 10, "m_Exp": 900'), encoding="utf-8-sig")
    with pytest.raises(SystemExit) as failure:
        main(args)
    assert failure.value.code == 2
    assert "Duplicate JSON field 'm_Exp'" in capsys.readouterr().err
    assert json.loads(output.read_text(encoding="utf-8")) == expected

"""Validate the opt-in permanent costume selection for a mixed table-backed bag."""

import pytest

from pwm.game.global_item_data import backpack_from_tables


@pytest.fixture
def wardrobe(tmp_path):
    """Provide one permanent cosmetic and one mount in the same catalogue."""
    (tmp_path / "CommonItem_JD.txt").write_text(
        "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
        "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tBindType\tIsCanBatchUse\n"
        "17\t1\t1\t1\t999\t-1\t0\t-1\t-1\t7\t1\t1\t0\n"
        "18\t1\t1\t1\t999\t-1\t0\t-1\t-1\t8\t1\t1\t0\n"
    )
    (tmp_path / "UsableItem_JD.txt").write_text(
        "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tUseParamC\tUseParamD\t"
        "UseParamE\tUseParamF\tCoolDownId\n"
        "17\t221\t-1\t1\t32\t0\t-1\t0\t0\t0\t-1\n"
        "18\t221\t0\t1\t56\t0\t-1\t1\t0\t0\t-1\n"
    )
    return {"slots": 40, "items": {"17": {"bound": True, "costume_visual": 75}, "18": {"bound": True}}}


def test_mixed_wardrobe(tmp_path, wardrobe):
    """Use the table's costume ID and preserve mount metadata."""
    skins = {
        "56": {"colors": [22, 7, 1, -1, -1], "mount_id": 14, "charm_value": 10, "color_charm_values": [4, 8, 4, 0, 0]}
    }
    bag = backpack_from_tables(tmp_path, wardrobe, mount_skins=skins)
    assert bag.items[17].costume == 32
    assert bag.items[17].costume_visual == 75
    assert bag.items[18].mount_skin.fashion_id == 56
    del wardrobe["items"]["17"]["costume_visual"]
    assert backpack_from_tables(tmp_path, wardrobe).items[17].costume is None


@pytest.mark.parametrize("column,value", [("ScriptId", "2"), ("UseParamC", "60"), ("ConsumeFlag", "0")])
def test_invalid_costume_source(tmp_path, wardrobe, column, value):
    """Do not treat temporary vouchers or unrelated scripts as permanent outfits."""
    path = tmp_path / "UsableItem_JD.txt"
    header, row, mount = path.read_text().splitlines()
    fields = row.split("\t")
    fields[header.split("\t").index(column)] = value
    path.write_text("\n".join([header, "\t".join(fields), mount]))
    with pytest.raises(ValueError, match="costume"):
        backpack_from_tables(tmp_path, wardrobe)

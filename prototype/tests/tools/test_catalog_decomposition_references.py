"""Check typed XinFa insight dismantling references against a small catalog."""

import pytest
from catalog_decomposition_references import xinfa_resolve_references


@pytest.mark.parametrize(
    ("item_ids", "counts", "expected"),
    [
        ([9523, -1, -1], [1, 0, -1], True),
        ([9523, -1, -1], [0, 0, -1], False),
        ([9523, 9524, -1], [1, 1, -1], False),
        ([9523, -1], [1], False),
        ([-1, -1], [0, -1], False),
    ],
)
def test_xinfa_resolve_validates_reward_pairs(item_ids, counts, expected):
    """Retain a complete typed reward and reject incomplete or unknown pairs."""
    catalog = {9552: {}, 9523: {}, 9550: {}}
    bases = {
        1: {
            "m_ItemId": 9550,
            "m_ResolveGroupId": 1,
            "m_HuLunXinDeItemId": 9552,
            "m_XiaoChengXinDeItemId": 9553,
            "m_DaChengXinDeItemId": 9554,
            "m_WanMeiXinDeItemId": 9555,
        }
    }
    recipe = {"m_GroupId": 1, "m_Level": 2, "m_HuLunItemId": item_ids, "m_HuLunItemCount": counts}
    recipes = {2: recipe, 6: {**recipe, "m_GroupId": 2, "m_Level": 1}}
    references = xinfa_resolve_references(catalog, bases, recipes)
    assert references == (
        {
            9523: [
                {
                    "kind": "xinfa_resolve",
                    "input_item_id": 9552,
                    "xinfa_id": 1,
                    "resolve_group_id": 1,
                    "resolve_row_id": 2,
                    "level": 2,
                    "quality": "HuLun",
                    "quantity": 1,
                }
            ],
        }
        if expected
        else {}
    )


def test_xinfa_resolve_rejects_ambiguous_group_and_level():
    """Report ambiguous keys instead of assigning either row's output."""
    row = {"m_GroupId": 1, "m_Level": 3}
    with pytest.raises(ValueError, match="group 1, level 3"):
        xinfa_resolve_references({}, {}, {3: row, 13: row})

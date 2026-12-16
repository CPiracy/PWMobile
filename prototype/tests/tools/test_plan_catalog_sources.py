"""Check source planning without granting items from hints."""

import pytest
from plan_catalog_sources import plan


@pytest.mark.parametrize(
    ("logic", "limited", "status", "expected"),
    [
        ([3, 6], [], "hint_only", "no_primary_rule"),
        ([3, 19, 20], [], "hint_only", "daily"),
        ([19, 20], [{"logic_id": 19}], "hint_only", "group"),
        ([19], [{"logic_id": 19}], "hint_only", "no_primary_rule"),
        ([19], [], "referenced", "verify_reference"),
        ([], [], "unresolved", "no_primary_rule"),
    ],
)
def test_selects_first_primary_route_only(logic, limited, status, expected):
    policy = {"daily": [19], "group": [20]}
    row = {
        "item_id": 11,
        "class_id": 1,
        "subclass_id": 4,
        "min_level": 13,
        "status": status,
        "source_group": {"logic_ids": logic, "limited": limited},
    }
    result = plan([row], policy)
    assert result["groups"] == [{"route": expected, "class_id": 1, "subclass_id": 4, "min_level": 13, "item_ids": [11]}]
    assert "availability" not in row


@pytest.mark.parametrize("bad", [{"daily": [3]}, {"daily": [6]}, {"daily": [19], "group": [19]}, {"daily": [True]}])
def test_rejects_resale_or_ambiguous_routes(bad):
    with pytest.raises(ValueError):
        plan([], bad)


def test_audited_items_are_kept_separate():
    rows = [
        {
            "item_id": n,
            "class_id": 1,
            "subclass_id": 0,
            "min_level": 1,
            "status": "referenced",
            "availability": {"status": state},
        }
        for n, state in enumerate(["missing", "reachable", "excluded", "unreviewed"])
    ]
    result = plan(rows, {})
    assert result["counts"] == {"missing": 1, "reachable": 1, "excluded": 1, "verify_reference": 1}
    assert sorted(i for group in result["groups"] for i in group["item_ids"]) == list(range(4))

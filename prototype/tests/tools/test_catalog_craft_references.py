"""Check static crafting references without drawing reachability conclusions."""

from copy import deepcopy

import pytest
from catalog_craft_references import craft_references


@pytest.fixture
def craft_tables():
    """Model the fields decoded from the Global JD bundle."""
    return {
        "CraftsmanForgeFormula": {
            90: {
                "m_ShowItemId": 10,
                "m_ProductIDForCheckNotice": 10,
                "m_StuffId": [4, 5, -1, -1],
                "m_StuffCount": [2, 1, -1, -1],
                "m_EnhanceStuffId": 6,
                "m_EnhanceStuffCount": 3,
                "m_MoneyType": 0,
                "m_MoneyCount": 10000,
                "m_PlayerLevel": 29,
                "m_ProfessionLimit": -1,
                "m_RateOfSuccess": 0,
            },
        },
        "LifeSkillMaking": {
            11: {
                "m_MaterialID": 4,
                "m_MaterialNum": 5,
                "m_BelongTypeID": 11,
                "m_SubTypeID": 2,
                "m_NeedSkillLevel": 1,
                "m_CostActiveValue": 5,
                "m_ConconmitantID": 12,
            },
        },
    }


def test_catalog_keeps_forge_preview_and_life_skill_results_distinct(craft_tables):
    """Retain explicit ingredients and gates without assuming output rates."""
    items = dict.fromkeys((4, 5, 6, 10, 11, 12))
    refs, summary = craft_references(items, craft_tables)
    assert refs == {
        10: [
            {
                "kind": "forge_preview",
                "formula_id": 90,
                "notice_item_id": 10,
                "materials": [{"item_id": 4, "quantity": 2}, {"item_id": 5, "quantity": 1}],
                "enhancement_material": {"item_id": 6, "quantity": 3},
                "conditions": {
                    "m_MoneyType": 0,
                    "m_MoneyCount": 10000,
                    "m_PlayerLevel": 29,
                    "m_ProfessionLimit": -1,
                    "m_RateOfSuccess": 0,
                },
            }
        ],
        11: [
            {
                "kind": "life_skill_craft",
                "recipe_id": 11,
                "materials": [{"item_id": 4, "quantity": 5}],
                "conditions": {"m_BelongTypeID": 11, "m_SubTypeID": 2, "m_NeedSkillLevel": 1, "m_CostActiveValue": 5},
            }
        ],
        12: [
            {
                "kind": "life_skill_byproduct",
                "recipe_id": 11,
                "product_item_id": 11,
                "materials": [{"item_id": 4, "quantity": 5}],
                "conditions": {"m_BelongTypeID": 11, "m_SubTypeID": 2, "m_NeedSkillLevel": 1, "m_CostActiveValue": 5},
            }
        ],
    }
    assert summary["rows"] == {"CraftsmanForgeFormula": 1, "LifeSkillMaking": 1}
    assert summary["links"] == {"forge_preview": 1, "life_skill_byproduct": 1, "life_skill_craft": 1}
    assert summary["issues"] == {}


@pytest.mark.parametrize(
    ("field", "value", "issue"),
    [
        ("m_StuffCount", [2, 1], "misaligned_materials"),
        ("m_StuffCount", [2, -1, -1, -1], "invalid_material"),
        ("m_StuffId", [70, 5, -1, -1], "unknown_material"),
        ("m_ShowItemId", 80, "unknown_result"),
    ],
)
def test_bad_forge_rows_stay_out_of_catalog_references(craft_tables, field, value, issue):
    """Report malformed or missing IDs under the source table and row ID."""
    tables = deepcopy(craft_tables)
    tables["CraftsmanForgeFormula"][90][field] = value
    refs, summary = craft_references(dict.fromkeys((4, 5, 6, 10, 11, 12)), tables)
    assert set(refs) == {11, 12}
    assert summary["issues"] == {"CraftsmanForgeFormula": {issue: [90]}}


def test_forge_preview_may_be_its_own_input_and_notice_does_not_create_an_output(craft_tables):
    """Keep transformations keyed by preview while separating the notice role."""
    row = craft_tables["CraftsmanForgeFormula"][90]
    row.update(m_StuffId=[10, 5, -1, -1], m_ProductIDForCheckNotice=12, m_EnhanceStuffId=-1, m_EnhanceStuffCount=-1)
    refs, _ = craft_references(dict.fromkeys((5, 10, 12)), {"CraftsmanForgeFormula": {90: row}})
    assert set(refs) == {10}
    assert refs[10][0]["materials"][0] == {"item_id": 10, "quantity": 2}
    assert refs[10][0]["notice_item_id"] == 12
    assert "enhancement_material" not in refs[10][0]


def test_unknown_byproduct_does_not_hide_primary_product(craft_tables):
    """Count a missing byproduct ID without suppressing a valid primary entry."""
    refs, summary = craft_references({4: "", 11: ""}, {"LifeSkillMaking": craft_tables["LifeSkillMaking"]})
    assert set(refs) == {11}
    assert summary["issues"] == {"LifeSkillMaking": {"unknown_byproduct": [11]}}


def test_enhancement_with_unknown_material_preserves_ordinary_preview(craft_tables):
    """Report the unsupported enhancement while retaining regular ingredients."""
    craft_tables["CraftsmanForgeFormula"][90]["m_EnhanceStuffId"] = 70
    links, summary = craft_references(dict.fromkeys((4, 5, 6, 10, 11, 12)), craft_tables)
    assert links[10][0]["materials"] == [{"item_id": 4, "quantity": 2}, {"item_id": 5, "quantity": 1}]
    assert "enhancement_material" not in links[10][0]
    assert summary["issues"] == {"CraftsmanForgeFormula": {"enhancement_unknown_material": [90]}}

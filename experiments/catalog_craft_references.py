"""Extract static crafting cross-references for a Global item catalog."""

from collections import Counter, defaultdict

from pwm.game.global_inventory import positive_item_integer

_FORGE = "CraftsmanForgeFormula"
_LIFE_SKILL = "LifeSkillMaking"
_FORGE_CONDITIONS = (
    "m_FormulaType", "m_ItemClass", "m_FormulaLevel", "m_PlayerLevel", "m_ServerLevel", "m_ProfessionLimit",
    "m_NeedSeason", "m_MoneyType", "m_MoneyCount", "m_RateOfSuccess",
)
_LIFE_SKILL_CONDITIONS = ("m_BelongTypeID", "m_SubTypeID", "m_NeedSkillLevel", "m_CostActiveValue")


def _material_links(pairs, items):
    """Validate item and quantity pairs against the catalog.

    Args:
        pairs: Explicit material IDs and their quantities.
        items: Catalog keyed by item ID.

    Returns:
        Material references and an issue name when any pair cannot be linked.
    """
    materials = []
    for item, amount in pairs:
        if not (positive_item_integer(item) and positive_item_integer(amount)):
            return [], "invalid_material"
        if item not in items:
            return [], "unknown_material"
        materials.append({"item_id": item, "quantity": amount})
    return materials, None


def _forge_references(rows, items, links):
    """Index forge previews with explicit ingredients and optional enhancement costs.

    Args:
        rows: Decoded CraftsmanForgeFormula rows keyed by formula ID.
        items: Catalog keyed by item ID.
        links: Mutable lists of candidate sources keyed by catalog item ID.

    Returns:
        Rejected recipe or enhancement fields grouped by issue.
    """
    issues = defaultdict(list)
    for recipe, row in sorted(rows.items()):
        preview = row["m_ShowItemId"]
        if not positive_item_integer(preview) or preview not in items:
            issues["unknown_result"].append(recipe)
            continue
        if len(row["m_StuffId"]) != len(row["m_StuffCount"]):
            issues["misaligned_materials"].append(recipe)
            continue
        pairs = (pair for pair in zip(row["m_StuffId"], row["m_StuffCount"], strict=True) if pair != (-1, -1))
        materials, issue = _material_links(pairs, items)
        if issue:
            issues[issue].append(recipe)
            continue
        reference = {
            "kind": "forge_preview", "formula_id": recipe, "materials": materials,
            "conditions": {field: row[field] for field in _FORGE_CONDITIONS if field in row},
        }
        notice = row.get("m_ProductIDForCheckNotice", -1)
        if positive_item_integer(notice):
            reference["notice_item_id"] = notice
        enhance = row.get("m_EnhanceStuffId", -1), row.get("m_EnhanceStuffCount", -1)
        if enhance != (-1, -1):
            materials, issue = _material_links([enhance], items)
            if issue:
                issues[f"enhancement_{issue}"].append(recipe)
            else:
                reference["enhancement_material"] = materials[0]
        links[preview].append(reference)
    return dict(sorted(issues.items()))


def _life_skill_references(rows, items, links):
    """Index primary products and explicit byproduct IDs from recipe rows.

    Args:
        rows: Decoded LifeSkillMaking rows keyed by their primary product ID.
        items: Catalog keyed by item ID.
        links: Mutable lists of candidate sources keyed by catalog item ID.

    Returns:
        Missing outputs and rejected ingredients grouped by issue.
    """
    issues = defaultdict(list)
    for recipe, row in sorted(rows.items()):
        if not positive_item_integer(recipe) or recipe not in items:
            issues["unknown_result"].append(recipe)
            continue
        materials, issue = _material_links([(row["m_MaterialID"], row["m_MaterialNum"])], items)
        if issue:
            issues[issue].append(recipe)
            continue
        reference = {
            "kind": "life_skill_craft", "recipe_id": recipe, "materials": materials,
            "conditions": {field: row[field] for field in _LIFE_SKILL_CONDITIONS if field in row},
        }
        links[recipe].append(reference)
        byproduct = row.get("m_ConconmitantID", -1)
        if positive_item_integer(byproduct):
            if byproduct in items:
                links[byproduct].append(reference | {"kind": "life_skill_byproduct", "product_item_id": recipe})
            else:
                issues["unknown_byproduct"].append(recipe)
    return dict(sorted(issues.items()))


def craft_references(items, tables):
    """Return possible craft sources from decoded Global JD recipe tables.

    Keep forge previews and the notice field in their respective roles. The
    LifeSkillMaking bundle carries ingredient amounts and names but no output
    quantities or byproduct chances.

    Args:
        items: Catalog indexed by integer item ID.
        tables: Optional CraftsmanForgeFormula and LifeSkillMaking tables,
            each indexed by its numeric row ID.

    Returns:
        References keyed by catalog item ID and a summary with table row
        counts, counts by link kind, and affected row IDs by table and issue.
    """
    links = defaultdict(list)
    summary = {"rows": {}, "links": {}, "issues": {}}
    for table, index in ((_FORGE, _forge_references), (_LIFE_SKILL, _life_skill_references)):
        rows = tables.get(table, {})
        summary["rows"][table] = len(rows)
        if issues := index(rows, items, links):
            summary["issues"][table] = issues
    summary["links"] = dict(sorted(Counter(link["kind"] for refs in links.values() for link in refs).items()))
    return dict(sorted(links.items())), summary

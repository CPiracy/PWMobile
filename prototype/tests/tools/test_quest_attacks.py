"""Validate local basic attacks derived from mounted profession and skill tables."""

import pytest


@pytest.fixture
def attack_catalog(tmp_path):
    """Create two professions with a real chain shape and an unrelated subskill.

    Args:
        tmp_path: Isolated catalog directory.

    Returns:
        The catalog root, the initial attack and local parameters.
    """
    from quest_attacks import AttackPlan

    tables = tmp_path / "UpdateResPackage/ResData/test/Table"
    tables.mkdir(parents=True)
    (tables / "ProfessionConfig_Com_JD.txt").write_text("Id\tAttackType\n0\t1\n5\t0\n")
    (tables / "SkillClass_JD.txt").write_text(
        "Id\tProfession\tSkillBarIndex\tTransSkillBaseId0\n11\t5\t0\t51\n12\t5\t0\t63\n13\t5\t1\t66\n"
    )
    (tables / "SkillXmlBase_JD.txt").write_text(
        "Id\tSkillClassId\tSkillXmlID\tSkillSubClass\tTargetType\tIsSubSkill\tRadius\tAutoNextSkillID\n"
        "51\t11\t51\t1025\t4\t0\t10000020\t52\n"
        "52\t-1\t52\t1025\t4\t0\t10000020\t-1\n"
        "63\t12\t-1\t2048\t0\t1\t99\t-1\n"
    )
    base = [{"profession": 0, "skill_id": 101, "min_level": 1, "radius": 4, "damage": 17, "cooldown_ms": 650}]
    settings = AttackPlan(damage=20, cooldown_ms=1000, radius_by_reference={"10000020": 8})
    return tmp_path, base, settings


@pytest.mark.parametrize("literal", [False, True])
def test_missing_attack_uses_first_slot_and_checked_followups(attack_catalog, literal):
    """Derive only absent professions, preferring real distances to local references.

    Args:
        attack_catalog: Synthetic profession and skill records.
        literal: Replace a distance reference with a numeric radius.
    """
    from quest_attacks import complete_attacks

    root, base, plan = attack_catalog
    if literal:
        table = next(root.rglob("SkillXmlBase_JD.txt"))
        table.write_text(table.read_text().replace("10000020", "2.5"))
    result = complete_attacks(root, base, plan)
    assert len(base) == 1 and result[0] == base[0]
    assert result[1:] == [
        dict(
            profession=5,
            skill_id=5101,
            min_level=1,
            radius=2.5 if literal else 8,
            damage=20,
            cooldown_ms=1000,
            followup_skill_ids=[5201],
        )
    ]
    assert complete_attacks(root, result, plan) == result


@pytest.mark.parametrize(
    "problem", ["ambiguous", "missing", "unknown_reference", "cycle", "cross_class", "locale", "different_radius"]
)
def test_attack_conflict_keeps_operator_rules(attack_catalog, problem):
    """Reject ambiguous skills, changed mechanics and unresolvable distances.

    Args:
        attack_catalog: Two professions with one existing attack.
        problem: Mounted condition that makes an inferred basic attack unsafe.
    """
    from quest_attacks import complete_attacks

    root, base, plan = attack_catalog
    table = next(root.rglob("SkillXmlBase_JD.txt"))
    text = table.read_text()
    if problem == "ambiguous":
        text = text.replace("63\t12\t-1\t2048\t0\t1\t99", "63\t12\t63\t1025\t4\t0\t5")
    elif problem == "missing":
        text = text.replace("51\t11", "50\t11")
    elif problem == "unknown_reference":
        text = text.replace("10000020", "10000021")
    elif problem == "cycle":
        text = text.replace("10000020\t-1", "10000020\t51")
    elif problem == "cross_class":
        text = text.replace("52\t-1\t52", "52\t12\t52")
    elif problem == "locale":
        other = table.parents[2] / "other/Table" / table.name
        other.parent.mkdir(parents=True)
        other.write_text(text.replace("10000020", "12"))
    else:
        text = text.replace("10000020\t-1", "1\t-1")
    table.write_text(text)
    with pytest.raises(ValueError):
        complete_attacks(root, base, plan)
    assert len(base) == 1 and base[0]["damage"] == 17

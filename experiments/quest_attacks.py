"""Complete a playtest combat profile with level-one basic attacks."""

from typing import Annotated

from pydantic import Field

from pwm.config.base import Model
from pwm.config.combat import Attack
from pwm.config.mission_catalog import localized_rows
from pwm.config.profile_fields import Id, IdKey

MAX_ATTACK_RADIUS = 1e7


class AttackPlan(Model):
    """Local values for damage, timing and distances absent from the mounted skill tables."""

    damage: Id
    cooldown_ms: Id
    radius_by_reference: dict[IdKey, Annotated[float, Field(gt=0, le=MAX_ATTACK_RADIUS)]] = Field(default_factory=dict)


def attack_chain(rows, first, skill_class):
    """Read a finite chain of single-target basic attacks.

    A follow-up may omit its class. Only an explicit link from the previous
    hit permits that omission. The server applies one range to the entire chain.

    Args:
        rows: Mounted numeric skill records.
        first: Primary attack assigned to the first slot.
        skill_class: Class of the first attack.

    Returns:
        Ordered skill IDs using the local rank-one convention.

    Raises:
        ValueError: A link is missing, recursive or inconsistent with the attack.
    """
    current = first
    visited = set()
    result = []
    while True:
        row = rows.get(current)
        if (
            current in visited
            or not row
            or row["SkillSubClass"] != "1025"
            or row["TargetType"] != "4"
            or row["IsSubSkill"] not in ("-1", "0")
            or int(row["SkillXmlID"]) != current
            or (int(row["SkillClassId"]) != skill_class and not (result and row["SkillClassId"] == "-1"))
            or row["Radius"] != rows[first]["Radius"]
        ):
            raise ValueError(f"Inconsistent basic attack {first} at skill {current}")
        visited.add(current)
        result.append(current * 100 + 1)
        current = int(row["AutoNextSkillID"])
        if current == -1:
            return result


def complete_attacks(root, base, plan):
    """Add one mounted basic attack for each profession missing from the profile.

    Args:
        root: Mounted numeric catalog directory.
        base: Existing author-defined attacks, which take precedence.
        plan: Local combat tuning for otherwise unsupported professions.

    Returns:
        A new list with the existing attacks followed by the derived ones.

    Raises:
        ValueError: A slot, attack chain or referenced radius cannot be resolved.
    """
    professions = localized_rows(root, "ProfessionConfig_Com", None, ("AttackType",))
    missing = professions.keys() - {row["profession"] for row in base}
    if not missing:
        return list(base)
    classes = localized_rows(root, "SkillClass", None, ("Profession", "SkillBarIndex", "TransSkillBaseId0"))
    columns = ("SkillClassId", "SkillXmlID", "SkillSubClass", "TargetType", "IsSubSkill", "Radius", "AutoNextSkillID")
    skills = localized_rows(root, "SkillXmlBase", None, columns)
    candidates = {profession: [] for profession in missing}
    for key, row in classes.items():
        profession = int(row["Profession"])
        if profession not in missing or row["SkillBarIndex"] != "0":
            continue
        first = int(row["TransSkillBaseId0"])
        if first not in skills:
            raise ValueError(f"Unknown first-slot skill {first} for profession {profession}")
        if skills[first]["SkillSubClass"] == "1025":
            candidates[profession].append((first, key))
    attacks = list(base)
    for profession in sorted(missing):
        if len(candidates[profession]) != 1:
            raise ValueError(f"Expected one basic attack for profession {profession}")
        first, key = candidates[profession][0]
        skill, *followups = attack_chain(skills, first, key)
        radius = skills[first]["Radius"]
        distance = float(radius)
        if distance > MAX_ATTACK_RADIUS:
            if radius not in plan.radius_by_reference:
                raise ValueError(f"Unresolved attack radius {radius} for profession {profession}")
            distance = plan.radius_by_reference[radius]
        attack = Attack(
            profession=profession,
            skill_id=skill,
            followup_skill_ids=followups or None,
            radius=distance,
            min_level=1,
            damage=plan.damage,
            cooldown_ms=plan.cooldown_ms,
        )
        attacks.append(attack.model_dump(exclude_none=True))
    return attacks

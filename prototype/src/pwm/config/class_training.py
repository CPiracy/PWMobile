"""Validate the mounted class skill ladders and their reviewed prices."""

from typing import Annotated

from pydantic import Field, model_validator

from pwm.config.base import Model
from pwm.config.profile_fields import Balance, Count, Id
from pwm.config.quests import MissionId


class ClassSkillRank(Model):
    """Price and prerequisites of one native rank."""

    silver: Balance
    spirit: Balance
    minimum_level: Count = 0
    known_count: Count = 0
    known_rank: Count = 0

    @model_validator(mode="after")
    def check_known_skills(self):
        """Require both parts of the optional cross-skill prerequisite."""
        if bool(self.known_count) != bool(self.known_rank):
            raise ValueError("A prerequisite skill count requires a rank threshold")
        return self


class ClassSkill(Model):
    """One trainable skill class with its native transformation aliases."""

    class_id: Id
    profession: Count
    variants: Annotated[list[Id], Field(min_length=1, max_length=2)]
    prerequisite: MissionId | None = None
    ranks: Annotated[list[ClassSkillRank], Field(min_length=1, max_length=99)]

    @model_validator(mode="after")
    def check_reachable_ranks(self):
        """A next rank cannot require the same or a future rank elsewhere."""
        if any(price.known_rank >= rank for rank, price in enumerate(self.ranks, start=1)):
            raise ValueError("An adjacent skill prerequisite must be an earlier rank")
        if len(set(self.variants)) != len(self.variants):
            raise ValueError("List distinct native skill IDs only")
        return self


class ClassTraining(Model):
    """Set each installed profession's training catalogue."""

    skills: Annotated[list[ClassSkill], Field(min_length=1)]

    @model_validator(mode="after")
    def check_skill_identities(self):
        """Reject two classes or skill variants that would receive the same request."""
        classes = set()
        aliases = set()
        for skill in self.skills:
            current = {(skill.profession, variant) for variant in skill.variants}
            if skill.class_id in classes or current & aliases:
                raise ValueError("Class skill IDs and transformation aliases must be distinct")
            classes.add(skill.class_id)
            aliases.update(current)
        return self

"""Validate authored admission conditions against current character facts."""

from dataclasses import dataclass

from pwm.db.missions import TURNED_IN


@dataclass(frozen=True)
class MissionAccess:
    """Additional mandatory conditions for an otherwise ordinary mission offer."""

    min_level: int = 1
    professions: tuple[int, ...] = ()
    any_of: tuple[int, ...] = ()
    all_of: tuple[int, ...] = ()
    excluded: tuple[int, ...] = ()

    @classmethod
    def parse(cls, value, mission_id):
        """Validate a profile object with explicit integer values and distinct groups.

        Args:
            value: Author-declared access dictionary.
            mission_id: Mission owning these requirements.

        Returns:
            Parsed conditions or None for an empty dictionary.

        Raises:
            ValueError: A group or value is invalid, contradictory or self-referential.
        """
        if not isinstance(value, dict) or value.keys() - {
            "min_level",
            "professions",
            "any_of",
            "all_of",
            "excluded",
        }:
            raise ValueError("Invalid mission access fields")
        if not value:
            return None
        level = value.get("min_level", 1)
        if type(level) is not int or level < 1:
            raise ValueError("Mission access min_level must be a positive integer")
        groups = {}
        for name in ("professions", "any_of", "all_of", "excluded"):
            values = value.get(name, [])
            minimum = int(name != "professions")
            if (
                not isinstance(values, list)
                or (name == "professions" and name in value and not values)
                or any(type(key) is not int or key < minimum for key in values)
                or len(values) != len(set(values))
            ):
                raise ValueError(f"Invalid mission access {name}")
            groups[name] = tuple(values)
        positive = groups["any_of"] + groups["all_of"]
        references = positive + groups["excluded"]
        if mission_id in references or len(set(references)) != len(references):
            raise ValueError("Mission access groups overlap or refer to their own mission")
        return cls(min_level=level, **groups)

    @property
    def mission_ids(self):
        """Return the referenced mission IDs required for checking a role's history."""
        return self.any_of + self.all_of + self.excluded

    def reasons(self, role, stages):
        """Return unmet conditions in deterministic order using only supplied facts.

        Args:
            role: Stored character facts including level and profession, or None.
            stages: Mapping of started mission IDs to their current stages.

        Returns:
            Names of failed conditions, or an empty tuple if all hold.
        """
        if role is None:
            return ("role",)
        failed = []
        if role["level"] < self.min_level:
            failed.append("min_level")
        if self.professions and role["profession"] not in self.professions:
            failed.append("professions")
        if self.any_of and not any(stages.get(key) == TURNED_IN for key in self.any_of):
            failed.append("any_of")
        if not all(stages.get(key) == TURNED_IN for key in self.all_of):
            failed.append("all_of")
        if any(stages.get(key) is not None for key in self.excluded):
            failed.append("excluded")
        return tuple(failed)

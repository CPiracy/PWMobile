"""Construct one compatible quest-funded prefix for an existing admission route."""

from bisect import bisect_right
from collections import deque

from pwm.db.missions import TURNED_IN


def funded_history(
    missions, gates, steps, support, profession, thresholds, *,
    initial_stages=None, starting_level=1, starting_experience=0,
    alternatives=None, variants=None, level_ceiling=None, support_limit=128,
):
    """Try compatible fixed rewards before each admission on the proposed route.

    A failed attempt leaves the shortage unexplained. Other quests, activities,
    choices, and outside receipts can still fund the target.
    """
    alternatives, variants = alternatives or {}, variants or {}
    stages = dict(initial_stages or {})
    steps = tuple(steps)
    additions = set(support) & gates.keys() - set(steps)
    additions.difference_update(key for key, stage in stages.items() if stage == TURNED_IN)
    ordered_levels = sorted(thresholds.items())
    levels, costs = tuple(zip(*ordered_levels, strict=True))
    earned = thresholds.get(starting_level, 0) + starting_experience
    largest_gate = max((
        min(gate.min_level for gate in variants.get(key, (gates[key],)))
        for key in steps
    ), default=starting_level)
    if largest_gate > starting_level and (
        largest_gate not in thresholds
        or level_ceiling is not None and largest_gate > level_ceiling
        or earned + sum(missions[key].experience for key in additions.union(steps)) < thresholds[largest_gate]
    ):
        return None
    pending = deque(key for key in dict.fromkeys(support) if key in additions)
    played = []

    def eligible(key, level):
        """Check all independent prerequisites under the same settled history."""
        boundary = missions[key].ready_for_ascension
        if boundary is not None and (level != boundary or boundary + 1 not in thresholds or earned < thresholds[boundary + 1]):
            return False
        role = {"profession": profession, "level": level}
        return (
            any(not gate.reasons(role, stages) for gate in variants.get(key, (gates[key],)))
            and all(any(stages.get(parent) == TURNED_IN for parent in choices) for choices in alternatives.get(key, ()))
        )

    def settle(key):
        """Apply one new fixed reward to the proposed path."""
        nonlocal earned
        stages[key] = TURNED_IN
        played.append(key)
        earned += missions[key].experience

    for index, key in enumerate(steps):
        future_excluded = set().union(*(gates[other].excluded for other in steps[index:]))
        while True:
            level = max(starting_level, levels[max(0, bisect_right(costs, earned) - 1)])
            if level_ceiling is not None:
                level = min(level, max(starting_level, level_ceiling))
            if eligible(key, level):
                settle(key)
                break
            if len(played) - index >= support_limit:
                return None
            while pending:
                candidate = pending.popleft()
                if candidate not in future_excluded and eligible(candidate, level):
                    settle(candidate)
                    break
            else:
                return None
    return tuple(played)

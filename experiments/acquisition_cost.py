"""Compare repeatable single-output acquisition routes for one character."""

import argparse
import json
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from typing import Annotated

from pydantic import Field

from pwm.config.base import Model, Name
from pwm.config.profile_fields import Amount, Distance, Id, IdKey


class Source(Model):
    """One action consuming all listed inputs and yielding one unit on success."""

    item: Id
    success: Annotated[float, Field(gt=0, le=1)] = 1.0
    materials: dict[IdKey, Amount] = Field(default_factory=dict)
    cost: dict[Name, Amount] = Field(default_factory=dict)


class Comparison(Model):
    """Eligible sources, per-action earning rates and limits for one target."""

    target: Id
    quantity: Amount
    rates: dict[Name, Distance]
    budget: Distance
    max_ratio: Annotated[float, Field(ge=1)]
    sources: dict[Name, Source]


def compare(settings):
    """Estimate the cheapest repeatable plan under each final source.

    Each attempt consumes one action and all inputs. Independent retries
    have the same success probability. With unit outputs and no shared
    quotas, the least expensive component routes can be chosen separately.

    Args:
        settings: Operator-selected sources and thresholds for a single profile.

    Returns:
        Mean actions per route, cost breakdowns and diagnostics. Missing
        prices or components leave an unproven budget overrun undecided.

    Raises:
        ValueError: The input is invalid or a dependency is too deep.
    """
    policy = Comparison.model_validate(settings)
    by_item = defaultdict(list)
    for name, source in policy.sources.items():
        by_item[source.item].append(name)
    rates = {currency: Fraction(str(value)) for currency, value in policy.rates.items()}
    missing_rates, missing_items, cycles = set(), set(), set()

    def routes(item, path):
        """Generate the cheapest valid plan for each final source of one unit."""
        if item in path:
            cycles.add(path[path.index(item) :] + (item,))
            return
        if not by_item[item]:
            missing_items.add(item)
            return
        for name in sorted(by_item[item]):
            source = policy.sources[name]
            attempts = Counter({name: Fraction(1)})
            expenses = Counter(source.cost)
            unknown = source.cost.keys() - rates.keys()
            missing_rates.update(unknown)
            complete = not unknown
            for key, quantity in source.materials.items():
                plan = min(routes(int(key), path + (item,)), default=None)
                if plan is None:
                    complete = False
                    continue
                for counts, inputs in ((attempts, plan[2]), (expenses, plan[3])):
                    for unit, amount in inputs.items():
                        counts[unit] += quantity * amount
            if complete:
                probability = Fraction(str(source.success))
                for counts in (attempts, expenses):
                    for key in counts:
                        counts[key] /= probability
                effort = attempts.total() + sum(amount / rates[key] for key, amount in expenses.items())
                yield effort, name, attempts, expenses

    try:
        plans = sorted(routes(policy.target, ()))
    except RecursionError as error:
        raise ValueError("Acquisition path exceeds the dependency depth limit") from error

    def scaled(counts):
        """Scale one-unit expectations to the requested order size."""
        return {key: float(value * policy.quantity) for key, value in sorted(counts.items())}

    over = spread = None
    if plans:
        complete = not missing_items and not missing_rates
        if plans[0][0] * policy.quantity <= Fraction(str(policy.budget)):
            over = False
        elif complete:
            over = True
        if complete and len(plans) > 1:
            spread = plans[-1][0] > plans[0][0] * Fraction(str(policy.max_ratio))
    return {
        "target": policy.target,
        "quantity": policy.quantity,
        "rates": policy.rates,
        "budget": policy.budget,
        "max_ratio": policy.max_ratio,
        "routes": [
            {
                "source": name,
                "effort": float(cost * policy.quantity),
                "attempts": scaled(attempts),
                "expenses": scaled(expenses),
            }
            for cost, name, attempts, expenses in plans
        ],
        "imbalanced": spread,
        "over_budget": over,
        "missing_rates": sorted(missing_rates),
        "missing_items": sorted(missing_items),
        "cycles": [list(path) for path in sorted(cycles)],
    }


def main():
    """Read an operator-defined comparison and emit an auditable JSON report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path, help="Local JSON sources, target and cost policy")
    args = parser.parse_args()
    try:
        report = compare(json.loads(args.profile.read_text(encoding="utf-8")))
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, OverflowError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

"""Compare repeatable single-output acquisition routes for one character."""

import argparse
import json
from collections import Counter, defaultdict
from fractions import Fraction
from heapq import heappop, heappush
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


def dependencies(target, ingredients):
    """Find reachable items and report back edges without enumerating every route.

    Args:
        target: Final product requested by the operator.
        ingredients: All possible inputs for each product.

    Returns:
        Reachable items and example cycles in dependency order.
    """
    seen = {target}
    cycles = set()
    active = {target: 0}
    stack = [iter(sorted(ingredients[target]))]
    while stack:
        item = next(stack[-1], None)
        if item is None:
            stack.pop()
            active.popitem()
        elif item in active:
            cycles.add(tuple(active)[active[item] :] + (item,))
        elif item not in seen:
            seen.add(item)
            active[item] = len(active)
            stack.append(iter(sorted(ingredients[item])))
    return seen, cycles


def acquisition_plans(policy):
    """Finalize each intermediate once, in order of increasing expected effort.

    Every successful output costs more than each of its individual inputs.
    The first ready recipe taken for a material is therefore optimal.
    Keep the final product out of the ingredient pool so buying it cannot
    subsidize a recipe that consumes it.

    Args:
        policy: Validated single-output recipes and per-action currency rates.

    Returns:
        Final source costs, cheapest input sources in settlement order,
        and diagnostics for the reachable portion of the catalogue.
    """
    ingredients = defaultdict(set)
    for source in policy.sources.values():
        ingredients[source.item].update(map(int, source.materials))
    reachable, cycles = dependencies(policy.target, ingredients)
    missing_items = reachable - {source.item for source in policy.sources.values()}
    rates = {currency: Fraction(str(value)) for currency, value in policy.rates.items()}
    missing_rates = set()
    users = defaultdict(list)
    pending = {}
    costs = {}
    ready = []
    for name, source in policy.sources.items():
        if source.item not in reachable:
            continue
        if unknown := source.cost.keys() - rates.keys():
            missing_rates.update(unknown)
            continue
        costs[name] = 1 + sum(amount / rates[key] for key, amount in source.cost.items())
        pending[name] = len(source.materials)
        for key, quantity in source.materials.items():
            users[int(key)].append((name, quantity))
        if not pending[name]:
            heappush(ready, (costs[name] / Fraction(str(source.success)), name))

    chosen, plans = {}, []
    while ready:
        effort, name = heappop(ready)
        item = policy.sources[name].item
        if item == policy.target:
            plans.append((effort, name))
        elif item not in chosen:
            chosen[item] = name
            for recipe, quantity in users[item]:
                costs[recipe] += quantity * effort
                pending[recipe] -= 1
                if not pending[recipe]:
                    probability = Fraction(str(policy.sources[recipe].success))
                    heappush(ready, (costs[recipe] / probability, recipe))
    return plans, chosen, missing_rates, missing_items, cycles


def route_details(policy, chosen, cost, name):
    """Expand one final recipe after demand from all downstream uses is known.

    Args:
        policy: Validated comparison settings.
        chosen: Cheapest intermediate sources in increasing cost order.
        cost: Expected actions per unit of finished product.
        name: Final source for this alternative.

    Returns:
        Effort and input totals for the full requested quantity.
    """

    def number(value):
        """Keep whole quantities exact and display fractional expectations as decimals."""
        return value.numerator if value.denominator == 1 else float(value)

    demand = Counter({policy.target: policy.quantity})
    attempts, expenses = {}, Counter()
    for recipe in (name, *reversed(chosen.values())):
        source = policy.sources[recipe]
        if quantity := demand[source.item]:
            count = quantity / Fraction(str(source.success))
            attempts[recipe] = number(count)
            for currency, fee in source.cost.items():
                expenses[currency] += count * fee
            for material, amount in source.materials.items():
                demand[int(material)] += count * amount
    return {
        "source": name,
        "effort": number(cost * policy.quantity),
        "attempts": dict(sorted(attempts.items())),
        "expenses": {key: number(value) for key, value in sorted(expenses.items())},
    }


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
        ValueError: The input is invalid.
    """
    policy = Comparison.model_validate(settings)
    plans, chosen, missing_rates, missing_items, cycles = acquisition_plans(policy)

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
        "routes": [route_details(policy, chosen, cost, name) for cost, name in plans],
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

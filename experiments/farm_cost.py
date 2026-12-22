"""Compute solo farming costs from authored loot profiles without sampling."""

import argparse
from collections import defaultdict
import csv
from functools import lru_cache
from pathlib import Path
import sys

from pwm.config.base import read_json_profile
from pwm.game.global_combat import VictoryDropPool
from prepare_loot import shared_pools


def batch_cost(materials, yield_per_action, gather_cost, make_cost, batches=1):
    """Return whole gathering actions and vigor for the requested crafts."""
    if min(materials, yield_per_action, batches) <= 0 or min(gather_cost, make_cost) < 0:
        raise ValueError("Invalid production quantities or costs")
    actions = (materials * batches + yield_per_action - 1) // yield_per_action
    return actions, actions * gather_cost + batches * make_cost


def _combine(left, right):
    result = defaultdict(float)
    for a, first in left.items():
        for b, second in right.items():
            result[a + b] += first * second
    return result


def distribution(pool, item_id):
    """Compute probabilities for the total quantity of one item per victory."""
    total = sum(weight for weight, _ in pool.entries) + pool.no_drop_weight
    counts = pool.count_weights or (0, 1)
    result = {0: 1}
    for index in range(pool.rolls):
        draw = defaultdict(float)
        draw[0] = pool.no_drop_weight / total
        for weight, drop in pool.entries:
            eligible = drop.item_id == item_id and (not index or not drop.first_roll_only)
            draw[drop.quantity if eligible else 0] += weight / total
        outcomes = defaultdict(float)
        current = {0: 1}
        for count, weight in enumerate(counts):
            if count:
                current = _combine(current, draw)
            if weight:
                for quantity, chance in current.items():
                    outcomes[quantity] += chance * weight / sum(counts)
        result = _combine(result, outcomes)
    return {quantity: chance for quantity, chance in result.items() if chance}


def effort(outcomes, required, limit=10000):
    """Estimate mean, median and 90th percentile victories from an empty bag.

    Args:
        outcomes: Quantity probabilities from one victory.
        required: Positive target quantity.
        limit: Maximum number of victories to consider for quantiles.

    Returns:
        None for an impossible drop. Quantiles above the search limit are None.
    """
    if required <= 0:
        raise ValueError("Expected a positive target quantity")
    positive = {n: p for n, p in outcomes.items() if n and p}
    if not positive:
        return None
    means = [0]
    for remaining in range(1, required + 1):
        future = sum(p * means[max(0, remaining - n)] for n, p in positive.items())
        means.append((1 + future) / sum(positive.values()))
    pending = {0: 1}
    median = None
    for kills in range(1, limit + 1):
        pending = {n: p for n, p in _combine(pending, outcomes).items() if n < required}
        tail = sum(pending.values())
        if median is None and tail <= .5 + 1e-12:
            median = kills
        if tail <= .1 + 1e-12:
            return means[-1], median, kills
    return means[-1], median, None


def main():
    """Write one CSV row per pool and matching item, without choosing a map."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, default=Path(__file__).resolve().parents[1] / "config/loot/estimated.json")
    parser.add_argument("--item", type=int)
    parser.add_argument("--quantity", type=int, default=1)
    args = parser.parse_args()
    if args.quantity < 1:
        parser.error("--quantity must be positive")
    try:
        pools = shared_pools(read_json_profile(args.rules))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("pool", "item", "quantity", "chance_per_kill", "mean_kills", "p50", "p90"))

    @lru_cache(maxsize=None)
    def costs(pool, item):
        outcomes = distribution(pool, item)
        return sum(p for n, p in outcomes.items() if n), effort(outcomes, args.quantity)

    for key in sorted(pools, key=int):
        pool = VictoryDropPool.parse(pools[key])
        for item in sorted({drop.item_id for _, drop in pool.entries}):
            if args.item is None or item == args.item:
                chance, estimate = costs(pool, item)
                if estimate:
                    mean, median, high = estimate
                    writer.writerow((key, item, args.quantity, round(chance, 8), round(mean, 3), median, high))


if __name__ == "__main__":
    main()

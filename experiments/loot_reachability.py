"""Audit acquisition paths for a local server item catalog."""

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from itertools import product


def recipe_routes(recipes, drops):
    """Return minimum base quantities and ordered recipe IDs by product and source item."""
    costs = {item: {item: (1, ())} for item in drops}
    changed = True
    while changed:
        changed = False
        for key, (material, quantity, product) in recipes.items():
            for base, (cost, path) in costs.get(material, {}).items():
                output = costs.setdefault(product, {})
                if base not in output or output[base][0] > quantity * cost:
                    output[base] = (quantity * cost, (*path, key))
                    changed = True
    return costs


def audit(catalog, sources, excluded):
    """Report one acquisition result per catalog item.

    Sources with positive weight and no prerequisites are available from the
    start. An item becomes reachable once all prerequisites of any available
    source are reachable. Prerequisites model item availability, independently
    of counts or how long it takes to acquire an item.

    Args:
        catalog: Item IDs mapped to display names.
        sources: Source dictionaries with name and item_id, optionally
            requires (item IDs), available (defaults to True), and weight
            (defaults to 1).
        excluded: Item IDs mapped to the justification for omitting an
            acquisition path. Exclusions do not provide prerequisites.

    Returns:
        Dictionaries ordered by item ID with item_id, name, status (reachable,
        excluded, or missing), and reason. A proven path takes priority over an
        exclusion. A blank justification leaves an unreachable item missing.
    """
    eligible = []
    blockers = defaultdict(list)
    for source in sources:
        name, item_id = source["name"], source["item_id"]
        if not source.get("available", True):
            blockers[item_id].append(f"{name}: source unavailable")
        elif source.get("weight", 1) <= 0:
            blockers[item_id].append(f"{name}: non-positive weight")
        else:
            eligible.append(source)

    paths = _find_paths(eligible)
    for source in eligible:
        if source["item_id"] not in paths:
            unmet = [str(item) for item in source.get("requires", ()) if item not in paths]
            cause = f"unreachable prerequisites {', '.join(unmet)}" if unmet else "incompatible mission paths"
            blockers[source["item_id"]].append(f"{source['name']}: {cause}")

    report = []
    for item_id, name in sorted(catalog.items()):
        justification = excluded.get(item_id, "").strip()
        if item_id in paths:
            status, reason = "reachable", " -> ".join(paths[item_id])
        elif justification:
            status, reason = "excluded", justification
        else:
            status = "missing"
            reason = "; ".join(blockers[item_id]) or "No acquisition source configured"
            if item_id in excluded:
                reason = f"Exclusion requires a justification. {reason}"
        report.append({"item_id": item_id, "name": name, "status": status, "reason": reason})
    return report


def _find_paths(sources):
    """Resolve acquisition paths from the initial state.

    Keep alternative mission choices until no compatible combination can be
    added. An unrestricted path covers all branches for that material.

    Args:
        sources: Available sources with positive weight.

    Returns:
        Reachable item IDs mapped to source names in prerequisite order.
    """
    routes = defaultdict(dict)
    unrestricted = (frozenset(), frozenset())
    changed = True
    while changed:
        changed = False
        for source in sources:
            options = routes[source["item_id"]]
            if unrestricted in options:
                continue
            inputs = [routes[key].items() for key in source.get("requires", ())]
            choices = sorted(source.get("mission_routes", (unrestricted,)), key=lambda pair: (sorted(pair[0]), sorted(pair[1])))
            for dependencies in product(*inputs):
                if unrestricted in options:
                    break
                for taken, order in choices:
                    for (prior, constraints), _ in dependencies:
                        taken = taken | prior
                        order = order | constraints
                    if any(old <= taken and edges <= order for old, edges in options):
                        continue
                    if order:
                        graph = TopologicalSorter()
                        for earlier, later in order:
                            if earlier in taken and later in taken:
                                graph.add(later, earlier)
                        try:
                            graph.prepare()
                        except CycleError:
                            continue
                    steps = [name for _, path in dependencies for name in path]
                    options[taken, order] = tuple(dict.fromkeys([*steps, source["name"]]))
                    changed = True
    return {key: next(iter(paths.values())) for key, paths in routes.items() if paths}

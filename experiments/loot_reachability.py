"""Audit acquisition paths for a local server item catalog."""

from collections import defaultdict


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
            blockers[source["item_id"]].append(
                f"{source['name']}: unreachable prerequisites {', '.join(unmet)}"
            )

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

    Revisit pending sources when a new item becomes reachable so a path can
    cross exchanges in any input order. Cycles without an entry remain pending.

    Args:
        sources: Available sources with positive weight.

    Returns:
        Reachable item IDs mapped to source names in prerequisite order.
    """
    paths = {}
    pending = sources
    while pending:
        previous_count = len(paths)
        still_pending = []
        for source in pending:
            item_id = source["item_id"]
            if item_id in paths:
                continue
            requires = source.get("requires", ())
            if all(item in paths for item in requires):
                prerequisite_sources = [name for item in requires for name in paths[item]]
                paths[item_id] = tuple(dict.fromkeys([*prerequisite_sources, source["name"]]))
            else:
                still_pending.append(source)
        if len(paths) == previous_count:
            break
        pending = still_pending
    return paths

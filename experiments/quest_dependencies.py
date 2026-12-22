"""Evaluate mission prerequisites at a role checkpoint, independent of rewards."""

from collections import defaultdict, deque
from graphlib import CycleError, TopologicalSorter
from itertools import product


def _merge(quest, dependencies, exclusions, tracked):
    """Combine prerequisite histories when their admission order is consistent.

    Args:
        quest: Mission admitted after all dependencies.
        dependencies: Compatible choices to test, one per prerequisite.
        exclusions: Missions that must not have started before admission.
        tracked: IDs participating in any exclusion.

    Returns:
        A projected history or None if no legal ordering exists.
    """
    taken = frozenset().union(*(nodes for nodes, _ in dependencies))
    order = frozenset().union(*(edges for _, edges in dependencies))
    if quest in tracked:
        if quest in taken or taken.intersection(exclusions):
            return None
        order = order.union(((node, quest) for node in taken), ((quest, node) for node in exclusions if node != quest))
        taken = taken.union([quest])
    if len(dependencies) > 1 and order:
        graph = TopologicalSorter()
        for before, after in order:
            if after in taken:
                graph.add(after, before)
        try:
            graph.prepare()
        except CycleError:
            return None
    return taken, order


def _closure(rules, completed, started, unavailable, optimistic):
    """Derive compatible routes from known completions and available roots.

    Args:
        rules: Validated mission conditions, including missing targets.
        completed: Finished mission IDs.
        started: All missions already entered at the checkpoint.
        unavailable: IDs with unsatisfied external gates.
        optimistic: Allow unknown requirements to act as open roots.

    Returns:
        IDs for which at least one route was found.
    """
    following = defaultdict(set)
    tracked = set()
    routes = defaultdict(set)
    queue = deque()
    for quest, rule in rules.items():
        if quest in completed:
            routes[quest].add((frozenset(), frozenset()))
        elif quest not in unavailable and (rule is not None or optimistic):
            queue.append(quest)
            if rule:
                for prior in rule["all_of"] | rule["any_of"]:
                    following[prior].add(quest)
                if rule["excluded_missions"]:
                    tracked.update({quest, *rule["excluded_missions"]})

    pending = set(queue)
    while queue:
        quest = queue.popleft()
        pending.remove(quest)
        rule = rules[quest] or {}
        exclusions = rule.get("excluded_missions", set())
        if started.intersection(exclusions):
            continue
        groups = [routes[key] for key in rule.get("all_of", ())]
        if alternatives := rule.get("any_of"):
            groups.append(set().union(*(routes[key] for key in alternatives)))
        if not all(groups):
            continue
        options = routes[quest]
        for dependencies in product(*groups):
            route = _merge(quest, dependencies, exclusions, tracked)
            if route is None:
                continue
            taken, order = route
            if any(nodes <= taken and edges <= order for nodes, edges in options):
                continue
            options.add(route)
            for child in following[quest] - pending:
                pending.add(child)
                queue.append(child)
    return {quest for quest, options in routes.items() if options}


def _obstacle(target, rules, missing, started, blocked, uncertain, known, possible):
    """Trace one unmet dependency to its cause without expanding the whole graph.

    A blocked route must fail even under optimistic assumptions. Selecting a
    known failure before an uncertain alternative avoids blaming missing data
    for an independent contradiction.

    Args:
        target: Requested mission ID.
        rules: Normalized dependency groups.
        missing: Referenced IDs without catalog rows.
        started: IDs already entered at the checkpoint.
        blocked: Unsatisfied external requirements.
        uncertain: External requirements without evidence.
        known: Reachable IDs under confirmed conditions.
        possible: Reachable IDs if all unknown conditions are satisfied.

    Returns:
        One deterministic blocker kind and a path from the target.
    """
    pending = deque([target])
    parent = {target: None}
    first = {}
    available = known if target in possible else possible
    while pending:
        key = pending.popleft()
        if key in blocked:
            kind = "gate"
            break
        if key in missing:
            kind = "missing"
            break
        rule = rules[key]
        if rule is None or (key in possible and key in uncertain):
            kind = "unknown"
            break
        if rule["excluded_missions"] & started:
            kind = "excluded"
            break
        unresolved = rule["all_of"] - available
        if not rule["any_of"].intersection(available):
            unresolved.update(rule["any_of"])
        if key in possible:
            unresolved.intersection_update(possible)
        if not unresolved and key not in possible:
            kind = "incompatible"
            break
        if unresolved:
            first[key] = min(unresolved)
        for prior in sorted(unresolved):
            if prior not in parent:
                parent[prior] = key
                pending.append(prior)
    else:
        if target in possible:
            return {"kind": "unknown", "path": [target]}
        path, seen = [], set()
        key = target
        while key not in seen:
            path.append(key)
            seen.add(key)
            key = first[key]
        return {"kind": "cycle", "path": [*path, key]}

    path = []
    while key is not None:
        path.append(key)
        key = parent[key]
    path.reverse()
    if kind == "excluded":
        path.append(min(rules[path[-1]]["excluded_missions"] & started))
    return {"kind": kind, "path": path}


def analyze(requirements, completed=(), started=(), *, blocked=(), uncertain=(), explain=None):
    """Classify structural mission access while retaining mutually exclusive choices.

    Args:
        requirements: Positive IDs mapped to all_of, any_of and excluded_missions
            groups. An empty mapping denotes a root and None an unknown rule.
        completed: Already finished mission IDs.
        started: Additional IDs that count toward exclusion checks.
        blocked: IDs with definite external blockers.
        uncertain: IDs with conditions requiring verification.
        explain: Optional mission ID to trace to a blocking or uncertain condition.

    Returns:
        A status and reverse prerequisite links per requested mission. Unknown
        means a route exists only if missing rules allow it. Results do not
        assert that a mission can be finished in the client.

    Raises:
        ValueError: A group name or mission ID is invalid.
    """
    if explain is not None and (type(explain) is not int or explain not in requirements):
        raise ValueError("Invalid mission ID for dependency trace")
    fields = ("all_of", "any_of", "excluded_missions")
    rules = {}
    following = defaultdict(set)
    completed, started = tuple(completed), tuple(started)
    blocked, uncertain = set(blocked), set(uncertain)
    identifiers = [*completed, *started, *requirements, *blocked, *uncertain]
    for quest, rule in requirements.items():
        if rule is None:
            rules[quest] = None
            continue
        if not isinstance(rule, dict) or rule.keys() - set(fields):
            raise ValueError("Invalid mission prerequisite groups")
        groups = {}
        for field in fields:
            values = rule.get(field, ())
            identifiers.extend(values)
            groups[field] = set(values)
        rules[quest] = groups
        for prior in groups["all_of"] | groups["any_of"]:
            following[prior].add(quest)
    if any(type(key) is not int or key < 1 for key in identifiers):
        raise ValueError("Invalid mission ID")
    for prior in following:
        rules.setdefault(prior, None)
    completed = set(completed)
    started = completed.union(started)
    known = _closure(rules, completed, started, blocked | uncertain, False)
    possible = _closure(rules, completed, started, blocked, True) if uncertain or None in rules.values() else known
    report = {}
    for quest in requirements:
        status = "blocked"
        if quest in completed:
            status = "completed"
        elif quest in known:
            status = "reachable"
        elif quest in possible:
            status = "unknown"
        report[quest] = {"status": status, "dependents": sorted(following[quest])}
    if explain is not None and explain not in known:
        report[explain]["obstacle"] = _obstacle(
            explain, rules, following.keys() - requirements.keys(), started, blocked, uncertain, known, possible
        )
    return report

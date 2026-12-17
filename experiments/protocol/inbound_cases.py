"""Exercise the remaining dispatch routes and review noncanonical synthetic requests."""

from collections import Counter

from protocol.examples import example_body

from pwm.protocol.catalog import command_type
from pwm.protocol.integrity import field_occurrences

INBOUND_CASES = {
    "test_mount_spirit::test_bash_requires_earned_mount_spirit_and_spends_one_book_across_restart": {
        10053: "mount_spirit_bash",
    },
    "test_mount_spirit::test_replace_magic_burst_with_support": {10589: "support"},
    "test_cuju_admission::test_native_signup_admits_only_the_accepted_round_and_keeps_its_initial_ball": {
        10120: "sign_up",
    },
    "test_global_game::test_recipe_byproduct_rolls_back_both_grants_when_the_bag_has_one_free_slot": {
        12172: {"f1": 23},
    },
    "test_global_game::test_market_withdrawal_returns_the_listed_stack_only_once": {11689: "withdraw_first_lot"},
    "test_global_game::test_bank_clerk_moves_a_whole_stack_and_restores_the_depot_after_restart": {
        10404: "manual_deposit",
        12535: "manual_withdrawal",
    },
    "test_global_pneuma::test_firephoenix_uses_ordinary_shards_through_six_stars": {
        12445: {"f1": 3, "f2": 4, "f3": 0, "f4": -1, "f5": 0},
    },
}


def expected_requests(case):
    """Build the complete input models for one extra scenario.

    Args:
        case: Local module and test name without parameter values.

    Returns:
        Expected models by command number, including explicitly present zeroes.
    """
    expected = {}
    for number, spec in INBOUND_CASES.get(case, {}).items():
        cls = command_type(number)
        expected[number] = cls.FromString(example_body(number, spec)) if isinstance(spec, str) else cls(**spec)
    return expected


def variation(number, body, result):
    """Separate successful re-encodings from probes of the server rejection policy.

    Parsing alone can hide a duplicate singular tag or turn a nonzero varint into
    true. Compare original occurrences before comparing model values.

    Args:
        number: Local command number.
        body: Synthetic request before framing.
        result: Structural classification from the layout observer.

    Returns:
        A reason label without retaining the request or any field values.
    """
    if result not in {"field_order", "normalised"}:
        return result
    cls = command_type(number)
    message = cls.FromString(body)
    canonical = message.SerializeToString()
    if cls.FromString(canonical) != message:
        return "unstable"
    if result == "field_order":
        if number == 10051 and message.f1 in (0, 11) and message == cls(f1=message.f1, f2=0):
            return "field_order"
        if number == 12453 and message == cls(f1=1, f2=True):
            return "field_order"
        if number == 12933 and message == cls(f1=1, f2=[0]):
            return "field_order"
        return "unexpected_order"
    if number == 12933 and body == example_body(number, "second_door_packed"):
        return "packed" if message == cls(f1=1, f2=[1]) else "unstable"
    try:
        original = list(field_occurrences(body))
    except ValueError:
        return "invalid_width"
    if number in (10361, 11600) and original == [(1, 0, 0)] * 2 and message == cls(f1=0):
        return "last_selector"
    if number == 12802:
        for first, last in ((16, 120), (120, 16)):
            selectors = [(1, 0, first), (2, 0, 1), (1, 0, last), (2, 0, 0)]
            if original == selectors and message == cls(f1=last, f2=0):
                return "last_selector"
    fields = cls.DESCRIPTOR.fields_by_number
    counts = Counter(tag for tag, _, _ in original)
    if any(count > 1 and not fields[tag].is_repeated for tag, count in counts.items()):
        return "duplicate"
    if any(fields[tag].type == fields[tag].TYPE_BOOL and value not in (0, 1) for tag, _, value in original):
        return "invalid_bool"
    return "other_normalisation"


def validate_requests(rows, report, reviewed):
    """Match complete CG coverage and reviewed exceptions to the same observation run.

    A test can pass while deliberately sending malformed requests. Keep each
    such case scoped to its source, command, reason and occurrence count.

    Args:
        rows: Static per-command inventory from the route audit.
        report: Combined local observation including the request review.
        reviewed: Accepted variation counts keyed by scenario and reason.

    Returns:
        Request coverage and variation counts, excluding transport keepalives.

    Raises:
        ValueError: A route, reviewed variation or expected observation is missing
            or an unreviewed outcome was observed.
    """
    if report["exit_status"] or report["excluded"] or not report["passed"]:
        raise ValueError("Incomplete observation run")
    actual = report["request_variations"]
    if actual != reviewed:
        changed = sorted(name for name in actual.keys() | reviewed.keys() if actual.get(name) != reviewed.get(name))
        raise ValueError(f"Review changed request cases: {changed}")
    expected = Counter()
    reasons = Counter()
    for cases in reviewed.values():
        for key, count in cases.items():
            number, reason = key.split(":")
            result = "normalised" if reason in {"duplicate", "invalid_bool", "last_selector", "packed"} else reason
            expected[int(number), result] += count
            reasons[reason] += count
    observed = {}
    exceptions = Counter()
    for key, counts in report["observations"].items():
        direction, number = key.split(":")
        if direction != "CG" or number in {"1", "2"}:
            continue
        if not counts.get("exact") or min(counts.values()) <= 0:
            raise ValueError(f"No exact input for {key}")
        observed[int(number)] = counts
        for result, count in counts.items():
            if result != "exact":
                exceptions[int(number), result] += count
    routes = {number for number, row in rows.items() if row["route"] and row["direction"] == "CG"}
    if observed.keys() - routes != {10922} or routes - observed.keys():
        raise ValueError(
            f"Missing requests {sorted(routes - observed.keys())}, extra {sorted(observed.keys() - routes)}"
        )
    if expected != exceptions:
        raise ValueError("Request variations do not match per-command totals")
    return {
        "routes": len(routes),
        "unrouted": [10922],
        "exact": sum(c["exact"] for c in observed.values()),
        "variations": dict(reasons),
    }

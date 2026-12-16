"""Allocate authored combat experience from damage and current party membership."""

MIN_SPLIT_LEVEL = 20


def _round_half_up(numerator, denominator):
    """Round a nonnegative rational value to the nearest integer, ties upward."""
    return (2 * numerator + denominator) // (2 * denominator)


def shares(pool, max_hp, contributions, members):
    """Allocate an experience pool using effective damage and eligible members.

    Damage records retain the party ID held when each hit occurred. Missing
    damage contributors remain in the denominator but cannot transfer their
    share to a later party. Solo records remain personal. Group shares are
    split among current members of that same party, weighted by level with a
    minimum split level of 20. Both allocation stages use independent
    half-up rounding, so the returned shares need not sum to the full pool.

    Args:
        pool: Nonnegative experience amount for a defeated target.
        max_hp: Positive maximum health of the target.
        contributions: Iterable of role ID, hit-time party ID, and positive
            effective damage tuples.
        members: Mapping of eligible role IDs to current party ID and level.

    Returns:
        Experience amounts keyed by eligible role ID. Roles with no award are
        omitted.

    Raises:
        ValueError: An amount, identifier, party ID, or level is invalid.
    """
    if type(pool) is not int or pool < 0:
        raise ValueError("Experience pool must be a nonnegative integer")
    if type(max_hp) is not int or max_hp <= 0:
        raise ValueError("Target maximum health must be a positive integer")

    eligible = {}
    for role_id, membership in members.items():
        if type(role_id) is not int or role_id <= 0:
            raise ValueError("Member role IDs must be positive integers")
        try:
            party_id, level = membership
        except (TypeError, ValueError) as error:
            raise ValueError("Each member requires a party ID and level") from error
        if party_id is not None and (type(party_id) is not int or party_id <= 0):
            raise ValueError("Member party IDs must be positive integers or None")
        if type(level) is not int or level <= 0:
            raise ValueError("Member levels must be positive integers")
        eligible[role_id] = party_id, level

    total_damage = 0
    solo_damage = {}
    party_damage = {}
    for record in contributions:
        try:
            role_id, party_id, damage = record
        except (TypeError, ValueError) as error:
            raise ValueError("Each contribution requires role, party, and damage") from error
        if type(role_id) is not int or role_id <= 0:
            raise ValueError("Contribution role IDs must be positive integers")
        if party_id is not None and (type(party_id) is not int or party_id <= 0):
            raise ValueError("Contribution party IDs must be positive integers or None")
        if type(damage) is not int or damage <= 0:
            raise ValueError("Contribution damage must be a positive integer")
        total_damage += damage
        if party_id is None:
            solo_damage[role_id] = solo_damage.get(role_id, 0) + damage
        else:
            contributors = party_damage.setdefault(party_id, {})
            contributors[role_id] = contributors.get(role_id, 0) + damage

    if not total_damage or not pool:
        return {}

    denominator = max(total_damage, max_hp)
    result = {}
    for role_id, damage in solo_damage.items():
        if role_id in eligible:
            amount = _round_half_up(pool * damage, denominator)
            if amount:
                result[role_id] = result.get(role_id, 0) + amount

    for party_id, contributors in party_damage.items():
        active_damage = sum(
            damage
            for role_id, damage in contributors.items()
            if (member := eligible.get(role_id)) is not None and member[0] == party_id
        )
        recipients = [
            (role_id, level) for role_id, (current_party, level) in eligible.items() if current_party == party_id
        ]
        if not active_damage or not recipients:
            continue
        party_amount = _round_half_up(pool * active_damage, denominator)
        total_level = sum(max(level, MIN_SPLIT_LEVEL) for _, level in recipients)
        for role_id, level in recipients:
            member_amount = _round_half_up(party_amount * max(level, MIN_SPLIT_LEVEL), total_level)
            if member_amount:
                result[role_id] = result.get(role_id, 0) + member_amount
    return result

"""Price fixed quest turn-in histories without simulating new player decisions."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from compile_quest_balance import compile_balance
from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.quests import ItemOperationTarget
from quest_access_replay import REFINEMENT_EVENT, REFINEMENT_FIELDS, observations
from quest_batch_report import read_package


def file_id(path):
    """Return a content identifier without including the operator's directory names."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def receipt_profile_ids(directory):
    """Identify the authored inputs that determine the cost of a receipt.

    Args:
        directory: Saved quest package.

    Returns:
        File digests keyed by the names of the supplied inputs.
    """
    return {
        name: file_id(directory / name)
        for name in ("balance.toml", "rules.toml", "rewards.toml", "training-bag.toml")
        if (directory / name).exists()
    }


def observed_paths(logs, rules, held):
    """Separate ordered deliveries by acceptance database and character.

    Reconnection preserves the history. Missions outside the authored selection
    never earn an inferred amount. A selected branch excludes its sibling.

    Args:
        logs: One ordered event log per independent acceptance scenario.
        rules: Loaded rules by mission ID.
        held: Quarantined missions from the same package.

    Returns:
        Ordered observed receipts with the profession at delivery.

    Raises:
        ValueError: A receipt conflicts with identity, coverage or a previous choice.
    """
    if len({file_id(path) for path in logs}) != len(logs):
        raise ValueError("Duplicate acceptance log")
    paths = []
    for scenario, path in enumerate(logs, 1):
        roles, history, delivered = {}, {}, set()
        pending, refinements = {}, {}
        reused = set()
        for role, event, row in observations(path, refinements=True):
            if event in ("game_role_created", "game_role_selected") and "profession" in row:
                if role in roles and (event == "game_role_created" or roles[role] != row["profession"]):
                    reused.add(role)
                roles[role] = row["profession"]
            if event == REFINEMENT_EVENT:
                key = row["mission_id"]
                if (
                    role not in roles
                    or key in held
                    or "refine_gear" not in rules.get(key, {}).get("action", {})
                    or (role, key) in pending
                    or (role, key) in delivered
                ):
                    raise ValueError(f"Unknown, duplicate or late refinement operation {scenario}/{role}/{key}")
                pending[role, key] = {field: row[field] for field in REFINEMENT_FIELDS}
                continue
            if event != "game_mission_turned_in":
                continue
            key = row["mission_id"]
            if key in held:
                raise ValueError(f"Held mission {key} was delivered")
            if key not in rules:
                continue
            rule = rules[key]
            if (
                role not in roles
                or (role, key) in delivered
                or rule.get("branch", {}).get("profession", roles[role]) != roles[role]
            ):
                raise ValueError(f"Unknown, incompatible or duplicate receipt {scenario}/{role}/{key}")
            parent = rule.get("choice_prerequisite")
            if rule.get("merge_choices"):
                parents = [key_id for key_id in rule["prerequisite_any_of"] if (role, key_id) in delivered]
                if len(parents) != 1:
                    raise ValueError(f"Expected one choice before {key}")
                parent = parents[0]
            if parent is not None:
                choice = rules.get(parent, {}).get("action", {}).get("choose_branch", {})
                successors = choice.get("left_mission_id"), choice.get("right_mission_id")
                if (
                    key not in successors
                    or (role, parent) not in delivered
                    or any((role, k) in delivered for k in successors)
                    or rule.get("merge_choices")
                    and successors != (key, key)
                ):
                    raise ValueError(f"Conflicting choice for {key}")
            delivered.add((role, key))
            history.setdefault(role, []).append(key)
            if proof := pending.pop((role, key), None):
                refinements.setdefault(role, {})[key] = proof
        if pending:
            raise ValueError(f"Unmatched refinement operation evidence in scenario {scenario}: {sorted(pending)}")
        if reused.intersection(history):
            raise ValueError(f"Unstable character identity in scenario {scenario}")
        paths.extend(
            {"scenario": scenario, "role": role, "profession": roles[role], "steps": steps}
            | ({"refinement_evidence": refinements[role]} if role in refinements else {})
            for role, steps in sorted(history.items())
        )
    return paths


def _verified_refinement(path, key, upgrade, refinement, proof, inventory, ranked):
    """Verify one observed increment against already issued equipment and material.

    Args:
        path: The independently observed role history.
        key: Refine mission whose one-time reward was observed.
        upgrade: Authored equipment item group and target rank.
        refinement: Loaded refinement material and rank ladder.
        proof: Numeric operation observed before this role's mission turn-in.
        inventory: Nominal item balances before this reward and material debit.
        ranked: Observed ranks indexed by actual equipment GUID, updated only on success.
    Returns:
        The verified weapon ID and the exact material quantity.
    Raises:
        ValueError: The operation, equipment identity, material or rank disagrees with earned history.
    """
    if (
        not isinstance(proof, dict)
        or proof.keys() != REFINEMENT_FIELDS.keys()
        or any(type(proof[field]) is not int or proof[field] < minimum for field, minimum in REFINEMENT_FIELDS.items())
        or proof["role_id"] != path["role"]
        or proof["mission_id"] != key
    ):
        raise ValueError(f"Invalid refinement operation evidence for {key}")
    weapon, guid, level = proof["item_id"], proof["item_guid"], proof["level"]
    ladder = refinement.get("ladder", ())
    if not isinstance(ladder, (list, tuple)) or level != upgrade["level"] or level > 1 + len(ladder):
        raise ValueError(f"Refinement operation rank differs from the configured objective {key}")
    step = refinement if level == 1 else ladder[level - 2]
    if not isinstance(step, dict) or type(step.get("min_level", 1)) is not int:
        raise ValueError(f"Invalid configured refinement step for {key}")
    material, amount = proof["material_id"], proof["material_quantity"]
    previous_item, previous_rank = ranked.get(guid, (weapon, 0))
    if (
        weapon not in upgrade["item_ids"]
        or weapon not in refinement["item_ids"]
        or inventory[weapon] <= 0
        or (guid not in ranked and sum(item == weapon for item, _ in ranked.values()) >= inventory[weapon])
        or previous_item != weapon
        or previous_rank != proof["previous_rank"]
        or level != previous_rank + 1
        or material != refinement["material_id"]
        or amount != 1
        or amount != step.get("material_quantity")
        or inventory[material] < amount
        or proof["role_level"] < step.get("min_level", 1)
    ):
        raise ValueError(f"Refinement operation does not match earned equipment, rank or material for {key}")
    ranked[guid] = (weapon, level)
    return weapon, amount


def apply_item_flow(inventory, required, costs, grants):
    """Debit supplies before adding the output of one transaction."""
    for item, amount in costs.items():
        inventory[item] -= amount
        required[item] = max(required[item], -inventory[item])
    inventory.update(grants)


def apply_pickup_flows(inventory, required, entry, action, field):
    """Apply each configured client operation once in its recorded order."""
    flows = action.get(field, ())
    if flows:
        entry[field] = flows
        for flow in flows:
            apply_item_flow(inventory, required, flow["costs"], flow["grants"])


def price_history(path, rules, prices, refinement):
    """Replay nominal deltas in delivery order with costs before rewards.

    Missing initial supplies are recorded separately. A refined item remains
    owned. Client steps identify the linked operation without a second payout.

    Args:
        path: Observed receipt sequence for one profession and role.
        rules: Loaded mission rules.
        prices: Authored rewards by ID.
        refinement: Equipment and material policy from the training inventory.

    Returns:
        Per-step movements of items, experience, silver and required initial funds.

    Raises:
        ValueError: A receipt has no price or cannot resolve a required item.
    """
    inventory, required = Counter(), Counter()
    experience = silver = fees = required_silver = 0
    steps = []
    refined, ranked = False, {}
    evidence = path.get("refinement_evidence", {})
    if (
        not isinstance(evidence, dict)
        or evidence.keys() - set(path["steps"])
        or any("refine_gear" not in rules.get(key, {}).get("action", {}) for key in evidence)
    ):
        raise ValueError("Unmatched refinement operation evidence in reward history")
    saved_accepts = set(path.get("saved_accepts", ()))
    for key in path["steps"]:
        if key not in prices:
            raise ValueError(f"No authored price for {key}")
        price = prices[key]
        rule = rules[key]
        action = rule["action"]
        operation = ItemOperationTarget.model_validate(action["item_operation"]) if "item_operation" in action else None
        entry_fee = (operation.entry_fee_silver or 0) if operation is not None and key not in saved_accepts else 0
        silver_debits = {
            phase: amount
            for phase, amount in (
                ("acceptance", entry_fee),
                ("activity", action.get("event_fee_silver", 0)),
                ("turn_in", action.get("pay_silver", 0)),
            )
            if amount
        }
        fee = sum(silver_debits.values())
        silver -= fee
        fees += fee
        required_silver = max(required_silver, -silver)
        cost, grant = Counter(), Counter()
        entry = {
            "mission_id": key,
            "client_steps": rule.get("client_steps", []),
            "fee": fee,
            "experience": price["experience"],
            "silver": price["silver"],
        }
        if silver_debits:
            entry["silver_debits"] = silver_debits
        apply_pickup_flows(inventory, required, entry, action, "pickup_before_acceptance")
        if key not in saved_accepts:
            entry_costs = Counter(action.get("entry_costs", {}))
            if entry_costs:
                entry["entry_costs"] = dict(entry_costs)
            entry_grants = Counter(action.get("entry_grants", {}))
            if not entry_grants and operation is not None:
                if operation.issue_at_accept and operation.item_id is not None:
                    entry_grants[operation.item_id] += operation.count
                elif operation.entry_fee_silver is not None:
                    entry_grants[operation.payment.item_id] += operation.payment.quantity
            if entry_grants:
                entry["entry_grants"] = dict(entry_grants)
            apply_item_flow(inventory, required, entry_costs, entry_grants)
        apply_pickup_flows(inventory, required, entry, action, "pickup_at_objective")
        event_costs, event_grants = action.get("event_costs", {}), action.get("event_grants", {})
        if event_costs or event_grants:
            entry["event_costs"], entry["event_grants"] = event_costs, event_grants
            apply_item_flow(inventory, required, event_costs, event_grants)
        if operation is not None:
            if operation.kind == "deliver":
                cost[operation.item_id] += operation.count
            elif operation.payment is not None:
                cost[operation.payment.item_id] += operation.payment.quantity
                grant[operation.item_id] += operation.count
            elif operation.forge_recipe is None:
                entry["unpriced_item_operation"] = operation.kind
        if upgrade := action.get("refine_gear"):
            if not refinement or not set(upgrade["item_ids"]) <= set(refinement["item_ids"]):
                raise ValueError(f"Missing refinement evidence for {key}")
            if key in evidence:
                proof = evidence[key]
                weapon, amount = _verified_refinement(path, key, upgrade, refinement, proof, inventory, ranked)
                entry["refined_guid"] = proof["item_guid"]
                entry["previous_rank"] = proof["previous_rank"]
            else:
                if refined or upgrade["level"] != 1 or refinement.get("ladder") or evidence:
                    raise ValueError(f"Separate refinement operation evidence required for {key}")
                refined = True
                candidates = [item for item in upgrade["item_ids"] if inventory[item] > 0]
                if not candidates and len(upgrade["item_ids"]) == 1:
                    candidates = upgrade["item_ids"]
                if len(candidates) != 1:
                    raise ValueError(f"Ambiguous refinement equipment for {key}")
                weapon = candidates[0]
                amount = refinement["material_quantity"]
                required[weapon] = max(required[weapon], 1 - inventory[weapon])
            entry["refined_item"] = weapon
            entry["target_rank"] = upgrade["level"]
            cost[refinement["material_id"]] += amount
        for item in price.get("items", ()):
            grant[item["item_id"]] += item["quantity"]
        if jobs := price.get("profession_items"):
            if str(path["profession"]) not in jobs:
                raise ValueError(f"Unknown profession award for {key}")
            grant[jobs[str(path["profession"])]] += 1
        apply_item_flow(inventory, required, cost, grant)
        experience += entry["experience"]
        silver += entry["silver"]
        steps.append(entry | {"grants": dict(grant), "costs": dict(cost)})
    return path | {
        "steps": steps,
        "experience": experience,
        "silver": silver,
        "fees": fees,
        "required_silver": required_silver,
        "items": {k: v for k, v in inventory.items() if v},
        "required_items": dict(+required),
    }


def price_changes(paths, rules, old, current, refinement):
    """Reprice affected histories and compare them with independent full evaluation.

    Args:
        paths: Fixed independent histories, excluding unobserved hypothetical branches.
        rules: Loaded mission definitions.
        old: Original nominal reward values by mission.
        current: Proposed values for exactly the same objectives.
        refinement: Shared material consumption settings.

    Returns:
        Original receipt windows, affected IDs, changed net amounts and replay counts.

    Raises:
        ValueError: A price is absent or the partial result differs from the full result.
    """
    if old.keys() != current.keys():
        raise ValueError("Changed price scope")
    changed = {k for k, v in current.items() if v != old[k]}
    before = [price_history(path, rules, old, refinement) for path in paths]
    affected = [i for i, path in enumerate(paths) if not changed.isdisjoint(path["steps"])]
    after = before.copy()
    for i in affected:
        after[i] = price_history(paths[i], rules, current, refinement)
    if after != [price_history(path, rules, current, refinement) for path in paths]:
        raise ValueError("Selective update disagrees with full replay")
    histories = [
        original
        | {
            "delta": {
                k: new[k] - original[k]
                for k in ("experience", "silver", "required_silver")
                if k != "required_silver" or new[k] != original[k]
            }
        }
        for original, new in zip(before, after, strict=True)
    ]
    return {
        "mode": "fixed_receipts",
        "changed_ids": sorted(changed),
        "recalculated": len(affected),
        "verified_full": True,
        "histories": histories,
    }


def evaluate(directory, baseline, logs, changes):
    """Validate all author prices and reprice receipts from the loaded subset.

    Args:
        directory: Post-load package and training inventory.
        baseline: Original pre-activation numeric reference report.
        logs: One independent TCP trace per acceptance database.
        changes: TOML tier names and proposed currency or experience amounts.

    Returns:
        Reproducible price sensitivity and separate counts for unreleased objectives.

    Raises:
        ValueError: An override, source snapshot or observed role is inconsistent.
    """
    package = read_package(directory)
    source = read_profile_document(directory / "balance.toml")
    compiled = compile_balance(baseline, source)
    rules = {r["mission_id"]: r for r in compiled["rules"]}
    actual = read_profile_document(directory / "rules.toml")["rules"]
    rewards = read_profile_document(directory / "rewards.toml")["rewards"]
    if (
        len(actual) != len(rules)
        or rules.keys() != package.active
        or {r["mission_id"]: r for r in actual} != rules
        or rewards != compiled["fixed_rewards"]
    ):
        raise ValueError("Recompiled receipt rules or rewards do not match the saved profile")
    previous = {k: source["payouts"][g.pay] for k, g in package.goals.items()}
    for tier, values in changes.items():
        if (
            tier not in source["payouts"]
            or not isinstance(values, dict)
            or not values
            or values.keys() - {"experience", "silver"}
        ):
            raise ValueError(f"Unknown or unsupported price revision: {tier}")
        source["payouts"][tier] = source["payouts"][tier] | values
    compile_balance(baseline, source)
    prices = {k: source["payouts"][g.pay] for k, g in package.goals.items()}
    log_ids = [file_id(path) for path in logs]
    paths = observed_paths(logs, rules, package.remaining)
    if [file_id(path) for path in logs] != log_ids:
        raise ValueError("An acceptance log changed during replay")
    covered = {k for path in paths for k in path["steps"]}
    if covered != package.active:
        raise ValueError(f"Missing deliveries: {sorted(package.active - covered)}")
    refinement = None
    if any("refine_gear" in rule["action"] for rule in rules.values()):
        refinement = read_profile_document(directory / "training-bag.toml")["refinement"]
    result = price_changes(paths, rules, previous, prices, refinement)
    return result | {
        "log_sha256": log_ids,
        "profile_sha256": receipt_profile_ids(directory),
        "prices": changes,
        "loaded": len(covered),
        "receipts": sum(len(h["steps"]) for h in paths),
        "changed_loaded": sorted(covered.intersection(result["changed_ids"])),
    }


def main():
    """Compare original and proposed tier values on independent acceptance histories."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Directory containing the audited post-load batch")
    parser.add_argument("--baseline", type=Path, required=True, help="Original pre-load numeric reference inventory")
    parser.add_argument("--log", type=Path, action="append", required=True, help="Separate TCP log for one database")
    parser.add_argument("--rates", type=Path, help="Optional TOML tiers with experience or silver overrides")
    args = parser.parse_args()
    try:
        rates = read_profile_document(args.rates) if args.rates else {}
        data = evaluate(args.package, read_json_profile(args.baseline), args.log, rates)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(data, sort_keys=True))


if __name__ == "__main__":
    main()

"""Apply a delivery policy inside the same transaction as the source action."""

from pwm.db import inventory
from pwm.game.global_inventory import add_items, spend_material
from pwm.game.global_mail import Mail, allocate_mail_guid, deliver


def exchange_festival_item(database, role_id, bag, now, run_id, item_id, *, runs, delivery):
    """Charge the festival materials and deliver one item. The caller rolls back refusals.

    Args:
        database: Current write transaction.
        role_id: Character receiving the reward.
        bag: Backpack catalog with the item's binding rule.
        now: Current time in the world.
        run_id: Festival occurrence requested by the player.
        item_id: Reward to redeem.
        runs: Validated festival runs.
        delivery: Requested bag, mailbox or overflow policy.

    Returns:
        Changed slots and an optional letter, or two None values on refusal.
    """
    run = runs.get(run_id)
    if not run or not run.starts_at <= now < run.ends_at or item_id not in run.offers:
        return None, None
    limit, materials = run.offers[item_id]
    if not inventory.redeem(database, role_id, run_id, item_id, limit):
        return None, None
    changes = {}
    for material, count in materials.items():
        spent = spend_material(database, role_id, material, count)
        if spent is None:
            return None, None
        changes.update(spent)
    if delivery != "mail":
        grant = add_items(database, role_id, bag, item_id, 1)
        if grant is not None:
            return changes | grant, None
        if delivery != "bag_or_mail":
            return None, None
    letter = Mail(
        allocate_mail_guid(database),
        role_id,
        "Festival",
        "Exchange reward",
        now,
        item_id=item_id,
        quantity=1,
        bound=bag.items[item_id].bound,
    )
    deliver(database, letter)
    return changes, letter

"""Apply a delivery policy inside the same transaction as the source action."""

from dataclasses import dataclass, field

from pwm.db import inventory
from pwm.game.global_inventory import add_items, positive_item_integer, spend_material
from pwm.game.global_mail import Mail, allocate_mail_guid, deliver


@dataclass
class ItemDelivery:
    """Collect notifications for new items delivered inside one transaction."""

    policy: str
    source: str
    now: int
    content: str = "Item delivery"
    letters: list[Mail] = field(default_factory=list, init=False)

    @classmethod
    def for_world(cls, world, action, source, *, now=None):
        """Use the configured delivery channel and retain the original inventory default.

        Args:
            world: World whose clock timestamps outgoing letters.
            action: Delivery key in the economy settings.
            source: Sender name for this operation.
            now: Optional timestamp already sampled inside the source transaction.

        Returns:
            A collector for one transaction.
        """
        policy = world.settings.economy.delivery.get(action, "bag")
        if policy == "bag":
            return cls(policy, source, 0)
        return cls(policy, source, int(world.clock() if now is None else now))

    def __call__(self, database, role_id, bag, item_id, quantity, *, bound=None):
        """Grant all units and return changed slots, or None if the caller must roll back.

        Args:
            database: Current write transaction.
            role_id: Receiving character.
            bag: Backpack catalog and capacity.
            item_id: Configured product.
            quantity: Total units to deliver in this grant.
            bound: Binding inherited from the materials, or None for the catalog default.

        Returns:
            Slot changes, an empty mapping for a mailed grant, or None on refusal.
        """
        if self.policy != "mail":
            slots = add_items(database, role_id, bag, item_id, quantity, bound=bound)
            if slots is not None or self.policy != "bag_or_mail":
                return slots
        item = bag.items[item_id]
        if quantity > item.max_stack * bag.slots or not positive_item_integer(quantity):
            return None
        letter = Mail(
            allocate_mail_guid(database),
            role_id,
            self.source,
            self.content,
            self.now,
            item_id=item_id,
            quantity=quantity,
            bound=item.bound if bound is None else bound,
        )
        deliver(database, letter)
        self.letters.append(letter)
        return {}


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
    grant = ItemDelivery(delivery, "Festival", now, "Exchange reward")
    slots = grant(database, role_id, bag, item_id, 1)
    if slots is None:
        return None, None
    return changes | slots, grant.letters[0] if grant.letters else None

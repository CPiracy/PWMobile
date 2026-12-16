"""Food for one owned pet in the authored Global profile."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import consume_item_stack, load_bag, positive_item_integer
from pwm.protocol.global_wire import scalar_fields

FEED_REQUEST = 12911
HUNGER_UPDATE = 12494
FEED_RESULT = 11065


@dataclass(frozen=True)
class PracticePetFood:
    """Describe one authored food item and its effect on satiety."""

    group_id: int
    item_id: int
    increase: int
    max_hunger: int

    def __post_init__(self):
        """Validate the group, item, and satiety bounds.

        Raises:
            ValueError: A field is invalid or the increase exceeds the maximum.
        """
        if (
            not all(
                positive_item_integer(value) for value in (self.group_id, self.item_id, self.increase, self.max_hunger)
            )
            or self.increase > self.max_hunger
        ):
            raise ValueError("Invalid authored pet food profile")


def matches_meal(payload, guid, food):
    """Check that the request identifies the configured pet and food.

    Args:
        payload: Protobuf body of the feeding request.
        guid: Saved pet GUID used in the roster.
        food: Configured food group and item.

    Returns:
        Whether the body has the expected three scalar values.
    """
    try:
        fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}))
    except (IndexError, ValueError):
        return False
    return len(fields) == 3 and dict(fields) == {1: guid, 2: food.group_id, 3: food.item_id}


def feed_owned_pet(database, role_id, hunger, food, *, pet_guid):
    """Spend one ordinary backpack item and save satiety in the caller's transaction.

    Args:
        database: Connection in the write transaction that validated the owned pet.
        role_id: Current role owning the pet and the food.
        hunger: Saved satiety of this pet.
        food: Configured food and its satiety change.
        pet_guid: Stable GUID of the owned pet being fed.

    Returns:
        Updated backpack slots and satiety, or None if the meal is refused.

    Raises:
        IntegrityError: A validated write did not affect the required row.
    """
    if hunger >= food.max_hunger:
        return None
    for slot, stack in load_bag(database, role_id).items():
        if stack.item_id == food.item_id:
            break
    else:
        return None
    slots = consume_item_stack(database, role_id, slot, stack, 1)
    hunger = min(hunger + food.increase, food.max_hunger)
    written = database.execute(
        """
        UPDATE global_practice_tames SET hunger = ? WHERE character_id = ? AND pet_guid = ?
    """,
        (hunger, role_id, pet_guid),
    )
    if written.rowcount != 1:
        raise IntegrityError("Could not save pet satiety")
    return slots, hunger

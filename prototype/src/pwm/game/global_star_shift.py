"""Proposal and persistence for one authored Constellation Star Shift."""

from dataclasses import astuple, dataclass
from sqlite3 import IntegrityError

from pwm.game.global_inventory import positive_item_integer, spend_material
from pwm.protocol.global_wire import integer, scalar_fields

REQUEST_STAR_SHIFT = 12493
CONFIRM_STAR_SHIFT = 12905
STAR_SHIFT_PREVIEW = 10621
STAR_SHIFT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_constellation_shifts (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        planet_id INTEGER NOT NULL,
        slot_id INTEGER NOT NULL,
        element_id INTEGER NOT NULL,
        element_value INTEGER NOT NULL,
        base_id INTEGER NOT NULL,
        base_value INTEGER NOT NULL,
        PRIMARY KEY (character_id, planet_id, slot_id)
    )
"""


@dataclass(frozen=True)
class ShiftProperties:
    """Contain one element property and one base property for a slot."""

    element_id: int
    element_value: int
    base_id: int
    base_value: int

    def slot_fields(self):
        """Encode current element and base property identifiers and values.

        Returns:
            The protobuf fields appended to a current slot snapshot.
        """
        return b"".join(integer(field, value) for field, value in enumerate(astuple(self), 4))


@dataclass(frozen=True)
class ShiftMaterial:
    """Define an optional material cost for confirming one shift."""

    item_id: int
    quantity: int


@dataclass(frozen=True)
class StarShift:
    """Define one slot with its starting properties and deterministic proposal."""

    slot_id: int
    initial: ShiftProperties
    replacement: ShiftProperties
    material: ShiftMaterial | None = None

    @classmethod
    def parse(cls, config, slots, bag):
        """Parse the optional authored Star Shift profile.

        Args:
            config: Target slot, properties and optional confirmation material, or None.
            slots: Configured Constellation slots by ID.
            bag: Backpack profile containing the optional confirmation material.
        Returns:
            One configured replacement or None when disabled.
        Raises:
            ValueError: A slot or its properties are invalid.
        """
        if config is None:
            return None
        if (
            not isinstance(config, dict)
            or config.keys() - {"material"} != {"slot_id", "initial", "replacement"}
            or not positive_item_integer(config["slot_id"])
            or config["slot_id"] not in slots
        ):
            raise ValueError("Star Shift requires a configured slot and its initial and replacement properties")
        for properties in (config["initial"], config["replacement"]):
            if (
                not isinstance(properties, dict)
                or properties.keys() != {"element_id", "element_value", "base_id", "base_value"}
                or not all(map(positive_item_integer, properties.values()))
            ):
                raise ValueError("Star Shift requires positive element and base identifiers and values")
        initial = ShiftProperties(**config["initial"])
        replacement = ShiftProperties(**config["replacement"])
        if (initial.element_id, initial.base_id) == (replacement.element_id, replacement.base_id):
            raise ValueError("Star Shift replacement must change a previewed property identifier")
        material = config.get("material")
        if material is not None:
            if (
                not isinstance(material, dict)
                or material.keys() != {"item_id", "quantity"}
                or not all(map(positive_item_integer, material.values()))
                or bag is None
                or material["item_id"] not in bag.items
            ):
                raise ValueError("Star Shift material must be a positive configured backpack item and quantity")
            material = ShiftMaterial(**material)
        return cls(config["slot_id"], initial, replacement, material)

    def current(self, database, role_id, planet_id):
        """Read the slot's confirmed properties or its authored initial state.

        Args:
            database: Connection to the character database.
            role_id: Current role whose account ownership has been checked.
            planet_id: Configured planet containing the slot.
        Returns:
            The slot's current properties.
        """
        row = database.execute(
            """
            SELECT element_id, element_value, base_id, base_value
            FROM global_constellation_shifts WHERE character_id = ? AND planet_id = ? AND slot_id = ?
        """,
            (role_id, planet_id, self.slot_id),
        ).fetchone()
        return ShiftProperties(*row) if row is not None else self.initial

    def preview(self):
        """Encode the proposed identifiers without current values or rank.

        Returns:
            The scoped preview payload for this profile's replacement.
        """
        return integer(1, self.slot_id) + integer(2, self.replacement.element_id) + integer(3, self.replacement.base_id)

    def save(self, database, role_id, planet_id, properties):
        """Save the role's confirmed draft in the caller's write transaction.

        Args:
            database: Connection in the caller's write transaction.
            role_id: Current role whose account ownership has been checked.
            planet_id: Configured planet containing the slot.
            properties: Properties of the checked session draft.
        Returns:
            Changed Bag slots, or None when the configured material is unavailable.
        Raises:
            IntegrityError: The material or replacement could not be saved.
        """
        changes = {}
        if self.material is not None:
            changes = spend_material(database, role_id, self.material.item_id, self.material.quantity)
            if changes is None:
                return None
        saved = database.execute(
            """
            INSERT INTO global_constellation_shifts VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (character_id, planet_id, slot_id) DO UPDATE SET
                element_id = excluded.element_id, element_value = excluded.element_value,
                base_id = excluded.base_id, base_value = excluded.base_value
        """,
            (role_id, planet_id, self.slot_id, *astuple(properties)),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the checked Star Shift replacement")
        return changes


def shift_request(payload):
    """Decode a single positive slot ID used by both Star Shift requests.

    Args:
        payload: Protobuf bytes without framing or transport encoding.
    Returns:
        The requested slot ID, or None for a malformed payload.
    """
    try:
        ((_, slot_id),) = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return slot_id if positive_item_integer(slot_id) else None

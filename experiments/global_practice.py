"""Wire and persistence rules for an authored Global Practice node."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import positive_item_integer
from global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from global_wire import integer, scalar_fields


UPGRADE_REQUEST = 11710
UPGRADE_RESPONSE = 10377
SYNC_PRACTICE = 11515
PRACTICE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_ranks (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        node_id INTEGER NOT NULL CHECK (node_id BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, node_id)
    )
"""


@dataclass(frozen=True)
class Practice:
    """An authored node with one rank available to eligible characters."""

    node_id: int
    min_level: int
    silver_cost: int
    luck_bonus: int

    @classmethod
    def parse(cls, config):
        """Parse one configured Practice node.

        Args:
            config: Mapping with the node ID, minimum role level, silver cost,
                and luck bonus, or None to disable Practice.

        Returns:
            The configured node, or None when disabled.

        Raises:
            ValueError: The profile fields or their values are invalid.
        """
        if config is None:
            return None
        fields = {"node_id", "min_level", "silver_cost", "luck_bonus"}
        if (not isinstance(config, dict) or config.keys() != fields
                or not all(positive_item_integer(config[field]) for field in fields - {"silver_cost"})
                or type(config["silver_cost"]) is not int or not 0 < config["silver_cost"] <= MAX_BALANCE):
            raise ValueError("Invalid Practice node, level, silver cost or luck bonus")
        return cls(**config)

    def learned(self, database, role_id):
        """Check whether the character has purchased this node's rank.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.

        Returns:
            Whether the rank is saved.
        """
        return database.execute("""
            SELECT 1 FROM global_practice_ranks WHERE character_id = ? AND node_id = ?
        """, (role_id, self.node_id)).fetchone() is not None

    def rank_payload(self):
        """Encode the node ID and completed rank.

        Returns:
            The protobuf body shared by the purchase response and entry snapshot.
        """
        return integer(1, self.node_id) + integer(2, 1)

    def purchase(self, database, role, starting_silver):
        """Buy the rank within the caller's immediate transaction.

        Args:
            database: Connection holding the game database write transaction.
            role: Authenticated character read in the current transaction.
            starting_silver: Balance to use before a wallet row has been saved.

        Returns:
            The new silver balance, or None if the purchase is ineligible.

        Raises:
            IntegrityError: A wallet or rank write was rejected.
        """
        if not role["hp"] or role["level"] < self.min_level or self.learned(database, role["id"]):
            return None
        remaining = wallet_balance(database, role["id"], SILVER_COIN, starting_silver) - self.silver_cost
        if remaining < 0:
            return None
        save_wallet_balance(database, role["id"], SILVER_COIN, remaining)
        saved = database.execute("""
            INSERT INTO global_practice_ranks (character_id, node_id) VALUES (?, ?)
        """, (role["id"], self.node_id))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Practice rank")
        return remaining


def upgrade_node(payload):
    """Decode a single positive Practice node ID.

    Args:
        payload: Protobuf body of the upgrade request.

    Returns:
        The requested node ID, or None if the body is malformed.
    """
    try:
        ((_, node_id),) = scalar_fields(payload, wire_types={1: 0})
    except (IndexError, ValueError):
        return None
    return node_id if positive_item_integer(node_id) else None

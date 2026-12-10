"""Wire and persistence rules for an authored Global Practice node."""

from dataclasses import dataclass
from sqlite3 import IntegrityError

from global_inventory import positive_item_integer
from global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from global_wire import blob, integer, scalar_fields


UPGRADE_REQUEST = 11710
UPGRADE_RESPONSE = 10377
SYNC_PRACTICE = 11515
BREAKTHROUGH_REQUEST = 10393
BREAKTHROUGH_UPDATE = 10481
BREAKTHROUGH_SYNC = 10698
BREAKTHROUGH_RESULT = 12955
PRACTICE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_ranks (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        node_id INTEGER NOT NULL CHECK (node_id BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, node_id)
    )
"""
BREAKTHROUGH_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_breakthroughs (
        character_id INTEGER NOT NULL,
        node_id INTEGER NOT NULL,
        stage INTEGER NOT NULL CHECK (stage BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, node_id, stage),
        FOREIGN KEY (character_id, node_id) REFERENCES global_practice_ranks (character_id, node_id)
            ON DELETE CASCADE
    )
"""


@dataclass(frozen=True)
class Breakthrough:
    """Define one authored breakthrough and its optional luck bonus."""

    stage: int
    silver_cost: int
    luck_bonus: int = 0

    @classmethod
    def parse(cls, config):
        """Validate the stage, separate price, and optional luck bonus.

        Args:
            config: Stage, silver cost and optional luck bonus, or None.
        Returns:
            The configured breakthrough, or None if disabled.
        Raises:
            ValueError: The stage or price is invalid.
        """
        if config is None:
            return None
        if (not isinstance(config, dict) or config.keys() - {"luck_bonus"} != {"stage", "silver_cost"}
                or not positive_item_integer(config["stage"])
                or type(config["silver_cost"]) is not int or not 0 < config["silver_cost"] <= MAX_BALANCE
                or ("luck_bonus" in config and not positive_item_integer(config["luck_bonus"]))):
            raise ValueError("Invalid Practice breakthrough stage, silver cost or luck bonus")
        return cls(config["stage"], config["silver_cost"], config.get("luck_bonus", 0))

    def completed(self, database, role_id, node_id):
        """Check the selected character's saved breakthrough.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.
            node_id: Authored Practice node.
        Returns:
            Whether the breakthrough for this stage and node is saved.
        """
        return database.execute("""
            SELECT 1 FROM global_practice_breakthroughs WHERE character_id = ? AND node_id = ? AND stage = ?
        """, (role_id, node_id, self.stage)).fetchone() is not None

    def state_payload(self, *, learned, completed):
        """Encode one breakthrough row for the full snapshot or update.

        Args:
            learned: Whether the character has the ordinary Practice rank.
            completed: Whether the character has completed this breakthrough.
        Returns:
            The protobuf list containing the stage's breakthrough state.
        """
        success_rate = 100 if learned and not completed else 0
        return blob(1, integer(1, self.stage) + integer(2, learned) + integer(3, completed) + integer(4, success_rate))

    def result_payload(self, node_id):
        """Encode a successful ordinary breakthrough result.

        Args:
            node_id: Practice node associated with the successful stage.
        Returns:
            The protobuf result for the ordinary breakthrough operation.
        """
        return integer(1, self.stage) + integer(2, 2) + integer(3, 0) + integer(4, node_id)


@dataclass(frozen=True)
class Practice:
    """An authored node with one rank available to eligible characters."""

    node_id: int
    min_level: int
    silver_cost: int
    luck_bonus: int
    breakthrough: Breakthrough | None = None

    @classmethod
    def parse(cls, config):
        """Parse one configured Practice node.

        Args:
            config: Mapping with the node ID, minimum role level, silver cost,
                luck bonus and optional breakthrough, or None to disable Practice.

        Returns:
            The configured node, or None when disabled.

        Raises:
            ValueError: The profile fields or their values are invalid.
        """
        if config is None:
            return None
        fields = {"node_id", "min_level", "silver_cost", "luck_bonus"}
        if (not isinstance(config, dict) or config.keys() - {"breakthrough"} != fields
                or not all(positive_item_integer(config[field]) for field in fields - {"silver_cost"})
                or type(config["silver_cost"]) is not int or not 0 < config["silver_cost"] <= MAX_BALANCE):
            raise ValueError("Invalid Practice node, level, silver cost or luck bonus")
        return cls(**{field: config[field] for field in fields},
                   breakthrough=Breakthrough.parse(config.get("breakthrough")))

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

    def purchase_breakthrough(self, database, role, starting_silver):
        """Complete the authored breakthrough within the caller's write transaction.

        Args:
            database: Connection holding the game database write transaction.
            role: Authenticated character read in the current transaction.
            starting_silver: Balance to use before a wallet row has been saved.
        Returns:
            The new silver balance, or None when the request is ineligible.
        Raises:
            IntegrityError: A wallet or breakthrough write was rejected.
        """
        breakthrough = self.breakthrough
        role_id = role["id"]
        if (breakthrough is None or not role["hp"] or role["level"] < self.min_level
                or not self.learned(database, role_id) or breakthrough.completed(database, role_id, self.node_id)):
            return None
        remaining = wallet_balance(database, role_id, SILVER_COIN, starting_silver) - breakthrough.silver_cost
        if remaining < 0:
            return None
        save_wallet_balance(database, role_id, SILVER_COIN, remaining)
        saved = database.execute("""
            INSERT INTO global_practice_breakthroughs (character_id, node_id, stage) VALUES (?, ?, ?)
        """, (role_id, self.node_id, breakthrough.stage))
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Practice breakthrough")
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

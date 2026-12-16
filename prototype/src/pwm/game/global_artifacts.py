"""Owned artifact packs and equipment selection for an authored Global profile."""

from dataclasses import dataclass, field
from sqlite3 import IntegrityError

from pwm.game.global_inventory import (
    MAX_ITEM_INTEGER,
    consume_item_stack,
    load_bag,
    positive_item_integer,
    spend_material,
)
from pwm.game.global_shop import SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type, single_values

EQUIP_ARTIFACT = 12688
UPGRADE_ARTIFACT = 12503
UPGRADE_ARTIFACT_SYNC = 11520
ARTIFACT_SYNC_DATA = 12789
ARTIFACT_EQUIPPED = 12673
ARTIFACT_PACK = 11127
NO_ARTIFACT = -1
SYNC_ALL = 0
UPDATE_ONE = 1
ARTIFACT_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS global_artifact_shards (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        data_id INTEGER NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, data_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS global_artifact_pack (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        pack_pos INTEGER NOT NULL CHECK (pack_pos >= 0),
        data_id INTEGER NOT NULL CHECK (data_id > 0),
        PRIMARY KEY (character_id, pack_pos)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS global_active_artifact (
        character_id INTEGER PRIMARY KEY,
        applied_max_hp INTEGER NOT NULL DEFAULT 0,
        pack_pos INTEGER NOT NULL,
        FOREIGN KEY (character_id, pack_pos)
            REFERENCES global_artifact_pack (character_id, pack_pos) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS global_artifact_levels (
        character_id INTEGER NOT NULL,
        pack_pos INTEGER NOT NULL,
        base_level INTEGER NOT NULL CHECK (base_level BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, pack_pos),
        FOREIGN KEY (character_id, pack_pos)
            REFERENCES global_artifact_pack (character_id, pack_pos) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS global_artifact_sync_levels (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        data_id INTEGER NOT NULL CHECK (data_id > 0),
        sync_level INTEGER NOT NULL CHECK (sync_level BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, data_id)
    )
    """,
)


@dataclass(frozen=True)
class UpgradeMaterial:
    """Define the Bag material price of one authored base-level upgrade."""

    item_id: int
    quantity: int
    silver_cost: int = 0
    max_hp_bonus: int | None = None
    equipped_rating: int | None = None


@dataclass(frozen=True)
class SyncCost:
    """Define the item, silver, and Cultivation requirement of an authored Sync step."""

    item_id: int
    quantity: int
    silver_cost: int
    minimum_xiu_zhen: int


@dataclass(frozen=True)
class Artifact:
    """Define the equip threshold and visible metadata for one authored artifact."""

    minimum_level: int
    quality: int
    color: int
    base_level: int
    upgrade_material: UpgradeMaterial | None
    initial_sync_level: int | None
    sync_cost: SyncCost | None
    sync_physical_attack: tuple[int, int] | None = None
    max_hp_bonus: int = 0
    equipped_rating: int = 0
    sync_rating: tuple[int, int] | None = None

    def pack_entry(self, data_id, position, base_level):
        """Encode one position and its visible artifact properties.

        Args:
            data_id: Authored artifact identifier.
            position: Zero-based position in the role's artifact pack.
            base_level: Persisted level, or None to use the authored initial value.
        Returns:
            The fields of a nested artifact pack entry.
        """
        level = self.base_level if base_level is None else base_level
        return {"f1": data_id, "f2": self.quality, "f3": self.color, "f6": position, "f7": level, "f8": NO_ARTIFACT}


@dataclass(frozen=True)
class ArtifactPack:
    """Define the dedicated pack capacity and the configured artifact catalog."""

    capacity: int
    artifacts: dict[int, Artifact]
    acquisitions: dict[int, tuple[int, int]]
    temper: dict[int, tuple[int, int, int]]
    salvages: dict[int, tuple[int, int, int]] = field(default_factory=dict)

    @classmethod
    def parse(cls, config, bag):
        """Parse the optional authored artifact profile.

        Args:
            config: Pack capacity and artifact definitions keyed by decimal ID.
            bag: Optional backpack profile supplying upgrade and acquisition materials.
        Returns:
            A configured artifact pack or None when disabled.
        Raises:
            ValueError: The capacity, catalog IDs or artifact definitions are invalid.
        """
        if config is None:
            return None
        if (
            not isinstance(config, dict)
            or config.keys() != {"capacity", "artifacts"}
            or not positive_item_integer(config["capacity"])
            or not isinstance(config["artifacts"], dict)
            or not config["artifacts"]
        ):
            raise ValueError("Artifact profile requires a positive capacity and a catalog")
        artifacts = {}
        acquisitions = {}
        temper = {}
        salvages = {}
        for key, row in config["artifacts"].items():
            if (
                not isinstance(key, str)
                or not 1 <= len(key) <= 10
                or not key.isascii()
                or not key.isdecimal()
                or key.startswith("0")
                or not positive_item_integer(int(key))
            ):
                raise ValueError("Invalid artifact data ID")
            if (
                not isinstance(row, dict)
                or row.keys()
                - {
                    "max_hp_bonus",
                    "upgrade_material",
                    "initial_sync_level",
                    "acquisition_material",
                    "sync_cost",
                    "sync_physical_attack",
                    "sync_rating",
                    "equipped_rating",
                    "temper",
                }
                != {"minimum_level", "quality", "color", "base_level"}
                or not positive_item_integer(row["minimum_level"])
                or type(row.get("equipped_rating", 0)) is not int
                or not 0 <= row.get("equipped_rating", 0) <= MAX_ITEM_INTEGER
                or type(row.get("max_hp_bonus", 0)) is not int
                or not 0 <= row.get("max_hp_bonus", 0) <= MAX_ITEM_INTEGER
                or any(
                    type(row[field]) is not int or not 0 <= row[field] <= MAX_ITEM_INTEGER
                    for field in ("quality", "color", "base_level")
                )
            ):
                raise ValueError("Artifact requires a minimum level, quality, color and base level")
            if (material := row.get("upgrade_material")) is not None:
                if (
                    bag is None
                    or not isinstance(material, dict)
                    or material.keys() - {"silver_cost", "max_hp_bonus", "equipped_rating"} != {"item_id", "quantity"}
                    or not positive_item_integer(material["item_id"])
                    or not positive_item_integer(material["quantity"])
                    or type(material.get("equipped_rating", 0)) is not int
                    or not 0 <= material.get("equipped_rating", 0) <= MAX_ITEM_INTEGER
                    or type(material.get("max_hp_bonus", 0)) is not int
                    or not 0 <= material.get("max_hp_bonus", 0) <= MAX_ITEM_INTEGER
                    or type(material.get("silver_cost", 0)) is not int
                    or not 0 <= material.get("silver_cost", 0) <= MAX_ITEM_INTEGER
                    or material["item_id"] not in bag.items
                    or row["base_level"] == MAX_ITEM_INTEGER
                ):
                    raise ValueError(
                        "Artifact upgrade requires a configured Bag item, quantity and an upgradeable level"
                    )
                material = UpgradeMaterial(**material)
            sync_level = row.get("initial_sync_level")
            if sync_level is not None and (type(sync_level) is not int or not 0 <= sync_level < MAX_ITEM_INTEGER):
                raise ValueError("Artifact Sync requires an initial level with room for one increase")
            bonuses = {}
            for name in ("sync_physical_attack", "sync_rating"):
                pair = row.get(name)
                if pair is None:
                    continue
                if (
                    sync_level is None
                    or not isinstance(pair, (list, tuple))
                    or len(pair) != 2
                    or any(type(n) is not int or not 0 <= n <= MAX_ITEM_INTEGER for n in pair)
                ):
                    raise ValueError(f"{name} requires two Sync bonuses")
                if name == "sync_physical_attack" and (bag is None or bag.physical_attack_base is None):
                    raise ValueError("Artifact attack requires a base range")
                bonuses[name] = tuple(pair)
            sync_cost = row.get("sync_cost")
            if sync_cost is not None:
                if (
                    sync_level is None
                    or bag is None
                    or not isinstance(sync_cost, dict)
                    or sync_cost.keys() != {"item_id", "quantity", "silver_cost", "minimum_xiu_zhen"}
                    or not all(map(positive_item_integer, sync_cost.values()))
                    or sync_cost["item_id"] not in bag.items
                ):
                    raise ValueError("Artifact Sync cost requires a Sync level, Bag item, price and Cultivation level")
                sync_cost = SyncCost(**sync_cost)
            properties = dict(row)
            if "temper" in properties:
                rule = properties.pop("temper")
                if isinstance(rule, dict):
                    rule = dict(rule)
                    salvage = rule.pop("salvage", None)
                else:
                    salvage = None
                if (
                    bag is None
                    or sync_level is None
                    or not isinstance(rule, dict)
                    or rule.keys() - {"minimum_server_level"} != {"item_id", "capacity"}
                    or not all(map(positive_item_integer, rule.values()))
                    or rule["item_id"] not in bag.items
                    or rule["item_id"] in temper
                ):
                    raise ValueError("Temper storage needs a unique bag item, capacity and active Sync record")
                temper[rule["item_id"]] = (int(key), rule["capacity"], rule.get("minimum_server_level", 0))
                if salvage is not None:
                    if (
                        not isinstance(salvage, dict)
                        or salvage.keys() != {"max_sync_level", "reward_id", "quantity"}
                        or not all(map(positive_item_integer, salvage.values()))
                        or salvage["max_sync_level"] < sync_level
                        or salvage["reward_id"] not in bag.items
                    ):
                        raise ValueError("Artifact salvage requires a Sync limit and configured reward")
                    salvages[rule["item_id"]] = (salvage["max_sync_level"], salvage["reward_id"], salvage["quantity"])
            acquisition = properties.pop("acquisition_material", None)
            if acquisition is not None:
                if (
                    bag is None
                    or not isinstance(acquisition, dict)
                    or acquisition.keys() != {"item_id", "position"}
                    or not positive_item_integer(acquisition["item_id"])
                    or acquisition["item_id"] not in bag.items
                    or type(acquisition["position"]) is not int
                    or not 0 <= acquisition["position"] < config["capacity"]
                ):
                    raise ValueError("Artifact acquisition requires a configured backpack item and pack position")
                if acquisition["item_id"] in acquisitions:
                    raise ValueError("Artifact acquisition items must be unique")
                acquisitions[acquisition["item_id"]] = (int(key), acquisition["position"])
            artifacts[int(key)] = Artifact(
                **(
                    properties
                    | {
                        "upgrade_material": material,
                        "initial_sync_level": sync_level,
                        "sync_cost": sync_cost,
                        "equipped_rating": row.get("equipped_rating", 0),
                        **bonuses,
                    }
                )
            )
        if temper.keys() & acquisitions.keys():
            raise ValueError("An activation item cannot also be a temper shard")
        if any(reward in temper or reward in acquisitions for _, reward, _ in salvages.values()):
            raise ValueError("Artifact salvage rewards cannot be activation items or temper shards")
        return cls(config["capacity"], artifacts, acquisitions, temper, salvages)

    def store_shards(self, database, role, stack, server_level):
        """Credit shards of an unlocked artifact within the caller's bag transaction."""
        data_id, limit, minimum = self.temper[stack.item_id]
        if server_level < minimum or role["level"] < self.artifacts[data_id].minimum_level:
            return 0
        row = database.execute(
            """
            SELECT COALESCE(s.quantity, 0) FROM global_artifact_pack p
            LEFT JOIN global_artifact_shards s USING (character_id, data_id)
            WHERE p.character_id=? AND p.data_id=? AND p.pack_pos < ?
        """,
            (role["id"], data_id, self.capacity),
        ).fetchone()
        if row is None or row[0] >= limit:
            return 0
        count = min(limit - row[0], stack.quantity)
        saved = database.execute(
            """
            INSERT INTO global_artifact_shards (character_id, data_id, quantity) VALUES (?, ?, ?)
            ON CONFLICT (character_id, data_id) DO UPDATE SET quantity=quantity+excluded.quantity
        """,
            (role["id"], data_id, count),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Artifact shard storage was skipped")
        return count

    def salvage_shards(self, database, role, stack, server_level):
        """Return the configured reward per shard when the owned artifact has reached its Sync limit."""
        rule = self.salvages.get(stack.item_id)
        if rule is None:
            return None
        maximum, reward, quantity = rule
        data_id, _, minimum = self.temper[stack.item_id]
        artifact = self.artifacts[data_id]
        if server_level < minimum or role["level"] < artifact.minimum_level:
            return None
        row = database.execute(
            """
            SELECT s.sync_level FROM global_artifact_pack p
            LEFT JOIN global_artifact_sync_levels s USING (character_id, data_id)
            WHERE p.character_id=? AND p.data_id=? AND p.pack_pos < ?
        """,
            (role["id"], data_id, self.capacity),
        ).fetchone()
        if row is None:
            return None
        level = artifact.initial_sync_level if row[0] is None else row[0]
        return (reward, quantity) if level >= maximum else None

    def acquire(self, database, role_id, data_id, position):
        """Save one artifact in its configured pack position if the position is empty.

        The caller owns the transaction so the deposit and material use commit together.

        Args:
            database: Connection in the caller's write transaction.
            role_id: Current role whose account ownership has been checked.
            data_id: Configured artifact ID to add.
            position: Zero-based position from the acquisition rule.
        Returns:
            Whether the artifact was inserted into its reserved position.
        """
        saved = database.execute(
            """
            INSERT INTO global_artifact_pack (character_id, pack_pos, data_id)
            VALUES (?, ?, ?)
            ON CONFLICT (character_id, pack_pos) DO NOTHING
        """,
            (role_id, position, data_id),
        )
        return saved.rowcount == 1

    def snapshot(self, database, role_id):
        """Encode the current artifact pack and active position for scene entry.

        Args:
            database: Connection containing the saved artifact pack and selection.
            role_id: Current role whose account ownership has been checked.
        Returns:
            A full artifact pack payload.
        """
        snapshot = command_type(ARTIFACT_PACK)(f2=SYNC_ALL, f4=self.capacity)
        active = NO_ARTIFACT
        rows = database.execute(
            """
            SELECT p.pack_pos, p.data_id, s.pack_pos IS NOT NULL, l.base_level
            FROM global_artifact_pack p LEFT JOIN global_active_artifact s
              ON p.character_id = s.character_id AND p.pack_pos = s.pack_pos
            LEFT JOIN global_artifact_levels l ON p.character_id = l.character_id AND p.pack_pos = l.pack_pos
            WHERE p.character_id = ? AND p.pack_pos < ? ORDER BY p.pack_pos
        """,
            (role_id, self.capacity),
        )
        for position, data_id, selected, level in rows:
            if (artifact := self.artifacts.get(data_id)) is None:
                continue
            snapshot.f1.add(**artifact.pack_entry(data_id, position, level))
            if selected:
                active = position
        snapshot.f3 = active
        return snapshot.SerializeToString()

    def equip(self, database, role, position):
        """Select an eligible artifact from the current role's dedicated pack.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            position: Validated position in the configured pack.
        Returns:
            True when the active position changed.
        """
        row = database.execute(
            """
            SELECT data_id FROM global_artifact_pack WHERE character_id = ? AND pack_pos = ?
        """,
            (role["id"], position),
        ).fetchone()
        artifact = self.artifacts.get(row[0]) if row is not None else None
        if artifact is None or role["level"] < artifact.minimum_level:
            return False
        return (
            database.execute(
                """
            INSERT INTO global_active_artifact (character_id, pack_pos) VALUES (?, ?)
            ON CONFLICT (character_id) DO UPDATE SET pack_pos = excluded.pack_pos
            WHERE global_active_artifact.pack_pos <> excluded.pack_pos
        """,
                (role["id"], position),
            ).rowcount
            == 1
        )

    def upgrade(self, database, role, position, *, default_silver):
        """Spend the authored material and persist one base-level increase.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            position: Validated position in the configured pack.
            default_silver: Balance before the first wallet write.
        Returns:
            Changed Bag slots, optional silver balance and pack update, or None on refusal.
        Raises:
            IntegrityError: A Bag or base-level write failed and needs rollback.
        """
        role_id = role["id"]
        row = database.execute(
            """
            SELECT p.data_id, l.base_level FROM global_artifact_pack p LEFT JOIN global_artifact_levels l
              ON p.character_id = l.character_id AND p.pack_pos = l.pack_pos
            WHERE p.character_id = ? AND p.pack_pos = ?
        """,
            (role_id, position),
        ).fetchone()
        if row is None or row["base_level"] is not None:
            return None
        data_id = row["data_id"]
        artifact = self.artifacts.get(data_id)
        if artifact is None or artifact.upgrade_material is None or role["level"] < artifact.minimum_level:
            return None
        material = artifact.upgrade_material
        stacks = [
            (slot, stack) for slot, stack in load_bag(database, role_id).items() if stack.item_id == material.item_id
        ]
        if sum(stack.quantity for _, stack in stacks) < material.quantity:
            return None
        changes = {}
        balance = None
        if material.silver_cost:
            current = wallet_balance(database, role_id, SILVER_COIN, default_silver)
            if current < material.silver_cost:
                return None
            balance = current - material.silver_cost
            save_wallet_balance(database, role_id, SILVER_COIN, balance)
        remaining = material.quantity
        for slot, stack in stacks:
            amount = min(remaining, stack.quantity)
            changes.update(consume_item_stack(database, role_id, slot, stack, amount))
            remaining -= amount
            if not remaining:
                break

        level = artifact.base_level + 1
        saved = database.execute(
            """
            INSERT INTO global_artifact_levels (character_id, pack_pos, base_level) VALUES (?, ?, ?)
        """,
            (role_id, position, level),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the checked artifact base-level increase")
        active = database.execute(
            """
            SELECT p.pack_pos, p.data_id FROM global_active_artifact s JOIN global_artifact_pack p
              ON s.character_id = p.character_id AND s.pack_pos = p.pack_pos
            WHERE s.character_id = ? AND p.pack_pos < ?
        """,
            (role_id, self.capacity),
        ).fetchone()
        equipped = active[0] if active is not None and active[1] in self.artifacts else NO_ARTIFACT
        update = command_type(ARTIFACT_PACK)(
            f1=[artifact.pack_entry(data_id, position, level)], f2=UPDATE_ONE, f3=equipped
        ).SerializeToString()
        return changes, balance, update

    def sync_snapshot(self, database, role_id):
        """Encode a full snapshot of the owned artifact Sync records.

        Args:
            database: Connection containing the saved artifact pack and Sync levels.
            role_id: Current role whose account ownership has been checked.
        Returns:
            A full Sync payload or None when the role has no configured Sync records.
        """
        entries = [sync_entry(data_id, level, shards) for data_id, level, shards in self.archive(database, role_id)]
        return command_type(ARTIFACT_SYNC_DATA)(f1=entries, f2=SYNC_ALL).SerializeToString() if entries else None

    def archive(self, database, role_id):
        """Yield one configured archive entry per owned type regardless of equipment."""
        rows = database.execute(
            """
            SELECT DISTINCT p.data_id, s.sync_level, t.quantity FROM global_artifact_pack p
            LEFT JOIN global_artifact_shards t USING (character_id, data_id)
            LEFT JOIN global_artifact_sync_levels s USING (character_id, data_id)
            WHERE p.character_id = ? AND p.pack_pos < ? ORDER BY p.data_id
        """,
            (role_id, self.capacity),
        )
        for data_id, saved_level, shards in rows:
            artifact = self.artifacts.get(data_id)
            if artifact is not None and artifact.initial_sync_level is not None:
                yield data_id, artifact.initial_sync_level if saved_level is None else saved_level, shards

    def archive_bonus(self, database, role_id, field):
        """Sum a configured Sync bonus once per owned type."""
        total = 0
        for data_id, level, _ in self.archive(database, role_id):
            artifact = self.artifacts[data_id]
            index = level - artifact.initial_sync_level
            pair = getattr(artifact, field)
            if pair and index in (0, 1):
                total += pair[index]
        return total

    @property
    def has_rating(self):
        """Report whether this profile supplies any artifact rating."""
        return self.has_equipped_rating or any(a.sync_rating for a in self.artifacts.values())

    @property
    def has_equipped_rating(self):
        """Report whether equipping or carving can change the rating."""
        return any(
            a.equipped_rating or (a.upgrade_material and a.upgrade_material.equipped_rating)
            for a in self.artifacts.values()
        )

    def rating(self, database, role_id):
        """Combine the archive with skill and carving points of the active item."""
        total = self.archive_bonus(database, role_id, "sync_rating")
        row = database.execute(
            """
            SELECT p.data_id, l.base_level FROM global_active_artifact s
            JOIN global_artifact_pack p USING (character_id, pack_pos)
            LEFT JOIN global_artifact_levels l USING (character_id, pack_pos)
            WHERE s.character_id = ?
        """,
            (role_id,),
        ).fetchone()
        if row and (artifact := self.artifacts.get(row[0])):
            upgrade = artifact.upgrade_material
            if row[1] is not None and upgrade and upgrade.equipped_rating is not None:
                return total + upgrade.equipped_rating
            total += artifact.equipped_rating
        return total

    def upgrade_sync(self, database, role, data_id, target_level, *, xiu_zhen=0, default_silver=0):
        """Persist the configured artifact's one authored Sync step.

        Args:
            database: Connection in the caller's write transaction.
            role: Authenticated character read in the current transaction.
            data_id: Requested artifact base ID.
            target_level: Explicit target Sync level.
            xiu_zhen: Current Cultivation level advertised to this role.
            default_silver: Balance before the first wallet write.
        Returns:
            Changed Bag slots, any new silver balance and the Sync payload, or None on refusal.
        Raises:
            IntegrityError: A checked write failed and needs rollback.
        """
        artifact = self.artifacts.get(data_id)
        if (
            artifact is None
            or artifact.initial_sync_level is None
            or role["level"] < artifact.minimum_level
            or target_level != artifact.initial_sync_level + 1
        ):
            return None
        role_id = role["id"]
        if not database.execute(
            """
            SELECT 1 FROM global_artifact_pack WHERE character_id = ? AND data_id = ? AND pack_pos < ?
        """,
            (role_id, data_id, self.capacity),
        ).fetchone():
            return None
        if database.execute(
            """
            SELECT 1 FROM global_artifact_sync_levels WHERE character_id = ? AND data_id = ?
        """,
            (role_id, data_id),
        ).fetchone():
            return None
        changes, balance = {}, None
        if (cost := artifact.sync_cost) is not None:
            current_silver = wallet_balance(database, role_id, SILVER_COIN, default_silver)
            if xiu_zhen < cost.minimum_xiu_zhen or current_silver < cost.silver_cost:
                return None
            if (changes := spend_material(database, role_id, cost.item_id, cost.quantity)) is None:
                return None
            balance = current_silver - cost.silver_cost
            save_wallet_balance(database, role_id, SILVER_COIN, balance)
        saved = database.execute(
            """
            INSERT INTO global_artifact_sync_levels (character_id, data_id, sync_level) VALUES (?, ?, ?)
        """,
            (role_id, data_id, target_level),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save the checked artifact Sync level")
        stored = database.execute(
            """
            SELECT quantity FROM global_artifact_shards WHERE character_id=? AND data_id=?
        """,
            (role_id, data_id),
        ).fetchone()
        return (
            changes,
            balance,
            command_type(ARTIFACT_SYNC_DATA)(
                f1=[sync_entry(data_id, target_level, stored[0] if stored else None)], f2=UPDATE_ONE
            ).SerializeToString(),
        )


def initialize_artifacts(database, pack):
    """Restore active bonuses on startup, including profile changes and legacy databases."""
    if pack is not None:
        for schema in ARTIFACT_SCHEMA:
            database.execute(schema)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_active_artifact)")}
    if "applied_max_hp" not in columns:
        if pack is None:
            return
        database.execute("ALTER TABLE global_active_artifact ADD COLUMN applied_max_hp INTEGER NOT NULL DEFAULT 0")
    catalog = pack.artifacts if pack else {}
    for (role_id,) in database.execute("SELECT character_id FROM global_active_artifact").fetchall():
        reconcile_artifact_health(database, role_id, catalog)


def reconcile_artifact_health(database, role_id, catalog):
    """Apply the difference from the last committed active bonus in the caller's transaction."""
    row = database.execute(
        """
        SELECT p.data_id, l.base_level, s.applied_max_hp FROM global_active_artifact s
        JOIN global_artifact_pack p USING (character_id, pack_pos)
        LEFT JOIN global_artifact_levels l USING (character_id, pack_pos)
        WHERE s.character_id = ?
    """,
        (role_id,),
    ).fetchone()
    if row is None:
        return False
    data_id, level, applied = row
    artifact = catalog.get(data_id)
    bonus = artifact.max_hp_bonus if artifact else 0
    if artifact and level is not None and artifact.upgrade_material:
        upgraded = artifact.upgrade_material.max_hp_bonus
        if upgraded is not None:
            bonus = upgraded
    delta = bonus - applied
    if not delta:
        return False
    if (
        database.execute(
            """
        UPDATE global_role_stats SET max_hp = max_hp + ?, hp = MIN(hp, max_hp + ?)
        WHERE character_id = ? AND max_hp + ? BETWEEN 1 AND 2147483647
    """,
            (delta, delta, role_id, delta),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not apply artifact health")
    if (
        database.execute(
            """
        UPDATE global_active_artifact SET applied_max_hp = ? WHERE character_id = ?
    """,
            (bonus, role_id),
        ).rowcount
        != 1
    ):
        raise IntegrityError("Could not record artifact health")
    return True


def sync_entry(data_id, level, shards=None):
    """Encode an active artifact record with its current Sync level.

    Args:
        data_id: Artifact base ID, shared by its pack entries.
        level: Current Sync level for this role and artifact.
        shards: Stored temper shards when present.
    Returns:
        The nested artifact record in the repeated tag 1 of the Sync payload.
    """
    return {"f1": data_id, "f2": True, "f3": level, "f6": shards}


def sync_request(payload, *, decoded=None):
    """Decode an explicit artifact base ID and target Sync level.

    Args:
        payload: Protobuf bytes without framing or transport encoding.
        decoded: Optional request model from the dispatcher.
    Returns:
        The base ID and target level, or None for malformed requests.
    """
    values = single_values(UPGRADE_ARTIFACT_SYNC, payload, decoded=decoded)
    if values and values.keys() == {1, 2} and all(map(positive_item_integer, values.values())):
        return values[1], values[2]
    return None


def pack_position_request(payload, *, command=EQUIP_ARTIFACT, decoded=None):
    """Accept an explicitly supplied nonnegative artifact pack position.

    Args:
        command: Artifact equip or upgrade command.
        payload: Protobuf bytes without framing or transport encoding.
        decoded: Optional request model from the dispatcher.
    Returns:
        The requested position, or None for malformed or unsupported requests.
    """
    values = single_values(command, payload, decoded=decoded)
    if values and values.keys() == {1} and 0 <= values[1] <= MAX_ITEM_INTEGER:
        return values[1]
    return None

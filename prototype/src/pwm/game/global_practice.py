"""Wire and persistence rules for Global Practice ranks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from graphlib import TopologicalSorter
from random import choice, randrange
from sqlite3 import IntegrityError

from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_missions import MAX_MISSION_ID, mission_is_turned_in
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.protocol.catalog import command_type, single_values

UPGRADE_REQUEST = 11710
UPGRADE_RESPONSE = 10377
SYNC_PRACTICE = 11515
XIU_ZHEN_LEVEL_FIELD = 43
XIU_ZHEN_COPY_SCENE_SYNC = 12713
XIU_ZHEN_COPY_SCENE_HAS_PASS = 0
BREAKTHROUGH_REQUEST = 10393
BREAKTHROUGH_OPEN = 12018
BREAKTHROUGH_CHARGE = 10508
BREAKTHROUGH_UPDATE = 10481
BREAKTHROUGH_SYNC = 10698
BREAKTHROUGH_RESULT = 12955
PRACTICE_BONUSES = {"max_hp", "physical_attack_min", "physical_attack_max"}
PRACTICE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_ranks (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        node_id INTEGER NOT NULL CHECK (node_id BETWEEN 1 AND 2147483647),
        rank INTEGER NOT NULL DEFAULT 1 CHECK (rank BETWEEN 1 AND 2147483647),
        PRIMARY KEY (character_id, node_id)
    )
"""
PILL_MIN_LEVEL = 179
CHARGE_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_charges (
        character_id INTEGER NOT NULL,
        node_id INTEGER NOT NULL,
        stage INTEGER NOT NULL,
        chance INTEGER NOT NULL CHECK (chance BETWEEN 1 AND 100),
        PRIMARY KEY (character_id, node_id, stage),
        FOREIGN KEY (character_id, node_id) REFERENCES global_practice_ranks (character_id, node_id)
            ON DELETE CASCADE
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
OPEN_BREAKTHROUGH_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_practice_open_breakthroughs (
        character_id INTEGER NOT NULL REFERENCES global_roles (character_id) ON DELETE CASCADE,
        stage INTEGER NOT NULL,
        PRIMARY KEY (character_id, stage)
    )
"""


def ensure_practice_schema(database):
    """Create or migrate the Practice rank table without changing existing ranks."""
    database.execute(PRACTICE_SCHEMA)
    columns = {row[1] for row in database.execute("PRAGMA table_info(global_practice_ranks)")}
    if "rank" not in columns:
        database.execute("""
            ALTER TABLE global_practice_ranks ADD COLUMN rank
            INTEGER NOT NULL DEFAULT 1 CHECK (rank BETWEEN 1 AND 2147483647)
        """)


def node_rank(database, role_id, node_id):
    """Read the persisted rank, or zero for an unlearned node."""
    row = database.execute(
        """
        SELECT rank FROM global_practice_ranks WHERE character_id=? AND node_id=?
    """,
        (role_id, node_id),
    ).fetchone()
    return row[0] if row else 0


@dataclass(frozen=True)
class Breakthrough:
    """Define one authored breakthrough and its optional luck bonus."""

    stage: int
    silver_cost: int | None
    luck_bonus: int = 0
    pill_id: int | None = None
    chance_per_pill: int = 100
    required_mission: int | None = None
    native: bool = False
    previous_stage: int | None = None
    candidate_node_ids: tuple[int, ...] = ()
    node_id: int = 0
    min_level: int = 0
    previous: Breakthrough | None = None
    required_ranks: tuple[tuple[int, int], ...] = ()

    @classmethod
    def parse(cls, config):
        """Validate one silver-funded or pill-funded breakthrough.

        Args:
            config: Stage, funding rule and optional luck bonus, or None.
        Returns:
            The configured breakthrough, or None if disabled.
        Raises:
            ValueError: The stage or price is invalid.
        """
        if config is None:
            return None
        if (
            not isinstance(config, dict)
            or not positive_item_integer(config.get("stage"))
            or ("luck_bonus" in config and not positive_item_integer(config["luck_bonus"]))
        ):
            raise ValueError("Invalid Practice breakthrough stage or luck bonus")
        options = dict(config)
        candidates = options.pop("candidate_node_ids", None)
        if "candidate_node_ids" in config and (
            not isinstance(candidates, list)
            or not candidates
            or not all(positive_item_integer(node) for node in candidates)
            or len(candidates) != len(set(candidates))
        ):
            raise ValueError("Invalid Practice breakthrough candidates")
        candidates = tuple(candidates or ())
        if "pill_id" in options:
            chance = options.get("chance_per_pill", 100)
            mission = options.get("required_mission")
            previous = options.get("previous_stage")
            if (
                options.keys()
                - {
                    "stage",
                    "luck_bonus",
                    "pill_id",
                    "chance_per_pill",
                    "required_mission",
                    "native",
                    "previous_stage",
                }
                or type(options.get("native", False)) is not bool
                or (
                    "previous_stage" in options
                    and (
                        not options.get("native") or not positive_item_integer(previous) or previous >= options["stage"]
                    )
                )
                or ("required_mission" in options and (not positive_item_integer(mission) or mission > MAX_MISSION_ID))
                or not positive_item_integer(options["pill_id"])
                or type(chance) is not int
                or not 1 <= chance <= 100
            ):
                raise ValueError("Invalid Practice pill or chance per pill")
            return cls(silver_cost=None, candidate_node_ids=candidates, **options)
        if (
            options.keys() - {"luck_bonus"} != {"stage", "silver_cost"}
            or type(options["silver_cost"]) is not int
            or not 0 < options["silver_cost"] <= MAX_BALANCE
        ):
            raise ValueError("Invalid Practice breakthrough silver cost")
        return cls(candidate_node_ids=candidates, **options)

    @property
    def required_nodes(self):
        """Return the rank IDs required to open this stage."""
        return {self.node_id, *self.candidate_node_ids}

    def unlocked(self, database, role_id, ranks):
        """Check that the required ranks and previous stage are complete.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.
            ranks: Purchased ranks keyed by Practice node ID.
        Returns:
            Whether the rank and stage prerequisites are met.
        """
        if (
            self.previous_stage is not None
            and database.execute(
                "SELECT 1 FROM global_practice_breakthroughs WHERE character_id=? AND stage=?",
                (role_id, self.previous_stage),
            ).fetchone()
            is None
        ):
            return False
        return (
            self.required_nodes <= ranks.keys() and all(ranks[node] >= rank for node, rank in self.required_ranks)
        ) and (self.previous is None or self.previous.completed(database, role_id))

    def eligible(self, database, role):
        """Check the persisted stage and the role before accepting payment.

        Args:
            database: Connection holding the game database write transaction.
            role: Authenticated character read in the current transaction.
        Returns:
            Whether the stage accepts a charge or an attempt.
        """
        role_id = role["id"]
        return (
            role["hp"]
            and role["level"] >= self.min_level
            and self.unlocked(database, role_id, learned_nodes(database, role_id))
            and not self.completed(database, role_id)
            and (self.pill_id is None or self.allows_pills(database, role))
        )

    def allows_pills(self, database, role):
        """Check the level and optional turn-in independently of the ordinary rank."""
        return role["level"] >= PILL_MIN_LEVEL and (
            self.required_mission is None or mission_is_turned_in(database, role["id"], self.required_mission)
        )

    def opened(self, database, role_id):
        """Return whether the role has opened this stage through the client."""
        return (
            database.execute(
                "SELECT 1 FROM global_practice_open_breakthroughs WHERE character_id=? AND stage=?",
                (role_id, self.stage),
            ).fetchone()
            is not None
        )

    def charge(self, database, role_id):
        """Read accumulated percentage points for one stage under its owning node.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.
        Returns:
            The saved chance or zero when no charge is stored.
        """
        if self.pill_id is None:
            return 0
        row = database.execute(
            """
            SELECT chance FROM global_practice_charges WHERE character_id=? AND node_id=? AND stage=?
        """,
            (role_id, self.node_id, self.stage),
        ).fetchone()
        return row[0] if row else 0

    def completed(self, database, role_id):
        """Check for a saved result among the candidates or under the legacy owner.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.

        Returns:
            Whether the character already completed this stage.
        """
        nodes = self.required_nodes
        return any(
            row[0] in nodes
            for row in database.execute(
                """
            SELECT node_id FROM global_practice_breakthroughs WHERE character_id = ? AND stage = ?
        """,
                (role_id, self.stage),
            )
        )

    def snapshot(self, database, role_id, ranks):
        """Encode the saved stage state and whether its prerequisites are met.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.
            ranks: Purchased ranks keyed by Practice node ID.
        Returns:
            The protobuf list containing the stage's breakthrough state.
        """
        completed = self.completed(database, role_id)
        return self.state_payload(
            learned=completed
            or (self.opened(database, role_id) if self.native else self.unlocked(database, role_id, ranks)),
            completed=completed,
            charge=self.charge(database, role_id),
        )

    def state_payload(self, *, learned, completed, charge=0):
        """Encode one breakthrough row for the full snapshot or update.

        Args:
            learned: Whether the native stage is open or the legacy rank condition is met.
            completed: Whether the character has completed this breakthrough.
            charge: Saved percentage points for a pill-funded attempt.
        Returns:
            The protobuf list containing the stage's breakthrough state.
        """
        success_rate = (100 if self.pill_id is None else charge) if learned and not completed else 0
        break_level = (2 if completed else int(learned)) if self.native else int(completed)
        stage = {"f1": self.stage, "f2": bool(learned), "f3": break_level, "f4": success_rate}
        return command_type(BREAKTHROUGH_UPDATE)(f1=[stage]).SerializeToString()

    def result_payload(self, node_id):
        """Encode a successful ordinary breakthrough result.

        Args:
            node_id: Practice node associated with the successful stage.
        Returns:
            The protobuf result for the ordinary breakthrough operation.
        """
        return command_type(BREAKTHROUGH_RESULT)(f1=self.stage, f2=2, f3=0, f4=node_id).SerializeToString()

    def charge_with_pill(self, database, role, count=1):
        """Add charge in the same transaction that consumes backpack pills.

        Args:
            database: Connection holding the game database write transaction.
            role: Authenticated character read in the current transaction.
            count: Number of pills to charge with.
        Returns:
            The encoded stage update, or None when no charge was added.
        Raises:
            IntegrityError: The charge write was rejected.
        """
        if not self.eligible(database, role):
            return None
        role_id = role["id"]
        current = self.charge(database, role_id)
        if current == 100:
            return None
        chance = min(100, current + count * self.chance_per_pill)
        saved = database.execute(
            """
            INSERT INTO global_practice_charges (character_id, node_id, stage, chance) VALUES (?, ?, ?, ?)
            ON CONFLICT(character_id, node_id, stage) DO UPDATE SET chance=excluded.chance
        """,
            (role_id, self.node_id, self.stage, chance),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Missing Practice charge")
        return self.state_payload(learned=True, completed=False, charge=chance)

    def purchase(self, database, role, starting_silver):
        """Resolve the selected stage and save a successful candidate in the write transaction.

        Args:
            database: Connection holding the game database write transaction.
            role: Authenticated character read in the current transaction.
            starting_silver: Balance to use before a wallet row has been saved.
        Returns:
            The selected node (None on a failed roll) and optional silver balance, or
            None when the attempt is ineligible.
        Raises:
            IntegrityError: A charge, wallet or breakthrough write was rejected.
        """
        if not self.eligible(database, role) or (self.native and not self.opened(database, role["id"])):
            return None
        role_id = role["id"]
        remaining = None
        if self.pill_id is not None:
            chance = self.charge(database, role_id)
            if not chance:
                return None
            spent = database.execute(
                """
                DELETE FROM global_practice_charges WHERE character_id=? AND node_id=? AND stage=?
            """,
                (role_id, self.node_id, self.stage),
            )
            if spent.rowcount != 1:
                raise IntegrityError("Missing Practice attempt")
            if randrange(100) >= chance:
                return None, None
        else:
            remaining = wallet_balance(database, role_id, SILVER_COIN, starting_silver) - self.silver_cost
            if remaining < 0:
                return None
            save_wallet_balance(database, role_id, SILVER_COIN, remaining)
        chosen = choice(self.candidate_node_ids) if self.candidate_node_ids else self.node_id
        saved = database.execute(
            """
            INSERT INTO global_practice_breakthroughs (character_id, node_id, stage) VALUES (?, ?, ?)
        """,
            (role_id, chosen, self.stage),
        )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Practice breakthrough")
        return chosen, remaining


@dataclass(frozen=True)
class PracticeRank:
    """Define the cost and attribute increment for one rank."""

    silver_cost: int
    bonus: dict | None = None


@dataclass(frozen=True)
class Practice:
    """An authored node with one or more ranks available to eligible characters."""

    node_id: int
    min_level: int
    silver_cost: int
    luck_bonus: int = 0
    breakthroughs: tuple[Breakthrough, ...] = ()
    profession: int | None = None
    prerequisite_id: int | None = None
    mission_id: int | None = None
    bonus: dict | None = None
    ranks: tuple[PracticeRank, ...] = ()
    prerequisite_rank: int = 1

    @classmethod
    def parse(cls, config):
        """Parse one configured Practice node.

        Args:
            config: Node ID, minimum level and price, with optional gates,
                attribute increase and breakthrough.

        Returns:
            The configured Practice node.

        Raises:
            ValueError: The profile fields or their values are invalid.
        """
        if isinstance(config, dict) and "ranks" in config:
            entries = config["ranks"]
            if (
                "silver_cost" in config
                or "bonus" in config
                or not isinstance(entries, list)
                or not entries
                or any(
                    not isinstance(entry, dict) or entry.keys() - {"silver_cost", "bonus"} or "silver_cost" not in entry
                    for entry in entries
                )
            ):
                raise ValueError("Invalid Practice rank sequence")
            for entry in entries:
                bonus = entry.get("bonus")
                if (
                    type(entry["silver_cost"]) is not int
                    or not 0 < entry["silver_cost"] <= MAX_BALANCE
                    or (
                        "bonus" in entry
                        and (
                            not isinstance(bonus, dict)
                            or not bonus
                            or bonus.keys() - PRACTICE_BONUSES
                            or not all(positive_item_integer(value) for value in bonus.values())
                        )
                    )
                ):
                    raise ValueError("Invalid Practice rank cost or bonus")
            base = dict(config)
            base.pop("ranks")
            base["silver_cost"] = entries[0]["silver_cost"]
            node = cls.parse(base)
            return replace(node, ranks=tuple(PracticeRank(**entry) for entry in entries))
        required = {"node_id", "min_level", "silver_cost"}
        optional = {
            "luck_bonus",
            "breakthrough",
            "breakthroughs",
            "profession",
            "prerequisite_id",
            "prerequisite_rank",
            "mission_id",
            "bonus",
        }
        if (
            not isinstance(config, dict)
            or not required <= config.keys()
            or config.keys() - required - optional
            or not all(positive_item_integer(config[field]) for field in ("node_id", "min_level"))
            or type(config["silver_cost"]) is not int
            or not 0 < config["silver_cost"] <= MAX_BALANCE
            or any(
                not positive_item_integer(config[field])
                for field in ("luck_bonus", "prerequisite_id", "prerequisite_rank", "mission_id")
                if field in config
            )
            or ("prerequisite_rank" in config and "prerequisite_id" not in config)
            or config.get("mission_id", 0) > MAX_MISSION_ID
            or (
                "profession" in config
                and (type(config["profession"]) is not int or not 0 <= config["profession"] < 2**31)
            )
        ):
            raise ValueError("Invalid Practice rank profile")
        bonus = config.get("bonus")
        if "bonus" in config and (
            not isinstance(bonus, dict)
            or not bonus
            or bonus.keys() - PRACTICE_BONUSES
            or not all(positive_item_integer(value) for value in bonus.values())
        ):
            raise ValueError("Invalid Practice rank attribute increase")
        options = dict(config)
        single = options.pop("breakthrough", None)
        entries = options.pop("breakthroughs", [single] if single is not None else [])
        if (
            "breakthroughs" in config
            and ("breakthrough" in config or not isinstance(entries, list) or not entries)
            or any(entry is None for entry in entries)
        ):
            raise ValueError("Invalid Practice breakthrough sequence")
        breakthroughs = []
        previous = None
        for entry in entries:
            rule = Breakthrough.parse(entry)
            if previous is not None and rule.stage <= previous.stage:
                raise ValueError("Practice breakthrough stages must increase")
            previous = replace(rule, node_id=config["node_id"], min_level=config["min_level"], previous=previous)
            breakthroughs.append(previous)
        return cls(breakthroughs=tuple(breakthroughs), **options)

    def learned(self, database, role_id):
        """Check whether the character has purchased this node's rank.

        Args:
            database: Open game database connection.
            role_id: Character whose Practice state is requested.

        Returns:
            Whether the rank is saved.
        """
        return (
            database.execute(
                """
            SELECT 1 FROM global_practice_ranks WHERE character_id = ? AND node_id = ?
        """,
                (role_id, self.node_id),
            ).fetchone()
            is not None
        )

    @property
    def max_rank(self):
        """Return the number of purchasable ranks."""
        return len(self.ranks) if self.ranks else 1

    def rank(self, database, role_id):
        """Read the current rank for this node."""
        return node_rank(database, role_id, self.node_id)

    def bonus_for_rank(self, rank):
        """Sum attribute increments through the purchased rank."""
        if not self.ranks:
            return dict(self.bonus or {}) if rank else {}
        bonuses = {}
        for step in self.ranks[:rank]:
            for key, value in (step.bonus or {}).items():
                bonuses[key] = bonuses.get(key, 0) + value
        return bonuses

    def rank_payload(self, rank=1):
        """Encode the node ID and completed rank.

        Returns:
            The protobuf body shared by the purchase response and entry snapshot.
        """
        return command_type(UPGRADE_RESPONSE)(f1=self.node_id, f2=rank).SerializeToString()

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
        current = self.rank(database, role["id"])
        if not role["hp"] or role["level"] < self.min_level or current >= self.max_rank:
            return None
        if self.profession is not None and role["profession"] != self.profession:
            return None
        if self.mission_id is not None and not mission_is_turned_in(database, role["id"], self.mission_id):
            return None
        if (
            self.prerequisite_id is not None
            and node_rank(database, role["id"], self.prerequisite_id) < self.prerequisite_rank
        ):
            return None
        step = self.ranks[current] if self.ranks else PracticeRank(self.silver_cost, self.bonus)
        max_hp_bonus = (step.bonus or {}).get("max_hp", 0)
        if max_hp_bonus and not positive_item_integer(role["max_hp"] + max_hp_bonus):
            return None
        remaining = wallet_balance(database, role["id"], SILVER_COIN, starting_silver) - step.silver_cost
        if remaining < 0:
            return None
        save_wallet_balance(database, role["id"], SILVER_COIN, remaining)
        if current:
            saved = database.execute(
                """
                UPDATE global_practice_ranks SET rank=? WHERE character_id=? AND node_id=? AND rank=?
            """,
                (current + 1, role["id"], self.node_id, current),
            )
        else:
            saved = database.execute(
                """
                INSERT INTO global_practice_ranks (character_id, node_id) VALUES (?, ?)
            """,
                (role["id"], self.node_id),
            )
        if saved.rowcount != 1:
            raise IntegrityError("Could not save Practice rank")
        if max_hp_bonus:
            updated = database.execute(
                "UPDATE global_role_stats SET max_hp = max_hp + ? WHERE character_id = ?",
                (max_hp_bonus, role["id"]),
            )
            if updated.rowcount != 1:
                raise IntegrityError("Could not save Practice maximum health")
        return remaining


def pill_rules(rules, items, reserved):
    """Reserve pills without ambiguous backpack use or another item effect.

    Native stage requests carry the destination stage, so those profiles may
    share a pill. Backpack use only needs to recognize the item in that case.
    """
    pills = {}
    for rule in rules:
        pill = rule.pill_id
        if pill is None:
            continue
        item = items.get(pill)
        if (
            item is None
            or (pill in pills and not (rule.native and pills[pill].native))
            or pill in reserved
            or item.wallet_credit is not None
            or item.restore_resource is not None
            or item.mount_skin is not None
            or item.costume is not None
            or item.exp_rune_card is not None
            or item.auto_use_category is not None
        ):
            raise ValueError("Practice needs a unique backpack pill with no other use effect")
        pills[pill] = rule
    return pills


def parse_nodes(config, *, breakthrough_bonus=None):
    """Index the Practice nodes and validate their prerequisite graph.

    A single object keeps the existing one-node configuration working.
    A list can describe the sequence of ranks for more than one profession.

    Args:
        config: Single node object, nonempty list of nodes, or None.
        breakthrough_bonus: Optional fraction of success added by one pill.
    Returns:
        Configured nodes keyed by their unique wire IDs.
    Raises:
        ValueError: A node is malformed or a prerequisite cannot be reached.
    """
    if config is None:
        return {}
    entries = config if isinstance(config, list) else [config]
    nodes = {}
    stages = set()
    for entry in entries:
        node = Practice.parse(entry)
        if node.node_id in nodes:
            raise ValueError("Duplicate Practice node")
        nodes[node.node_id] = node
        for rule in node.breakthroughs:
            if rule.stage in stages:
                raise ValueError("Duplicate Practice breakthrough stage")
            stages.add(rule.stage)
    if not nodes or any(
        node.prerequisite_id is not None and node.prerequisite_id not in nodes for node in nodes.values()
    ):
        raise ValueError("Missing Practice node or prerequisite")
    if any(not rule.required_nodes <= nodes.keys() for node in nodes.values() for rule in node.breakthroughs):
        raise ValueError("Missing Practice breakthrough candidate")
    native_stages = {rule.stage for node in nodes.values() for rule in node.breakthroughs if rule.native}
    if any(
        rule.previous_stage is not None and rule.previous_stage not in native_stages
        for node in nodes.values()
        for rule in node.breakthroughs
    ):
        raise ValueError("Missing previous native Practice breakthrough stage")
    for node in nodes.values():
        if node.prerequisite_id is not None and node.prerequisite_rank > nodes[node.prerequisite_id].max_rank:
            raise ValueError("Unreachable Practice prerequisite rank")
    for node_id, node in tuple(nodes.items()):
        previous = None
        rules = []
        for rule in node.breakthroughs:
            required = tuple((key, nodes[key].max_rank) for key in sorted(rule.required_nodes))
            if rule.pill_id is not None and breakthrough_bonus is not None:
                rule = replace(rule, chance_per_pill=round(100 * breakthrough_bonus))
            previous = replace(rule, required_ranks=required, previous=previous)
            rules.append(previous)
        nodes[node_id] = replace(node, breakthroughs=tuple(rules))
    graph = {node.node_id: () if node.prerequisite_id is None else (node.prerequisite_id,) for node in nodes.values()}
    tuple(TopologicalSorter(graph).static_order())
    return nodes


def parse_profile(config, *, breakthrough_bonus=None):
    """Parse Practice nodes and validate their role-scoped XiuZhen display settings.

    Args:
        config: Legacy node object/list, or an object with ``xiu_zhen`` and
            ``nodes`` keys. The role ID is required for the latter format.
        breakthrough_bonus: Optional fraction of success added by one pill.
    Returns:
        A pair of the indexed nodes and an optional ``(role_id, level)``.
    Raises:
        ValueError: The profile envelope or its role-scoped level is invalid.
    """
    if not isinstance(config, dict) or "xiu_zhen" not in config:
        return parse_nodes(config, breakthrough_bonus=breakthrough_bonus), None
    if config.keys() != {"xiu_zhen", "nodes"}:
        raise ValueError("Invalid Practice profile envelope")
    xiu_zhen = config["xiu_zhen"]
    if (
        not isinstance(xiu_zhen, dict)
        or xiu_zhen.keys() - {"cleared_scenes"} != {"role_id", "level"}
        or not positive_item_integer(xiu_zhen["role_id"])
        or not positive_item_integer(xiu_zhen["level"])
    ):
        raise ValueError("Invalid Practice XiuZhen role or level")
    scenes = xiu_zhen.get("cleared_scenes", [])
    if not isinstance(scenes, list) or not all(map(positive_item_integer, scenes)) or len(set(scenes)) != len(scenes):
        raise ValueError("Expected distinct positive scene IDs in XiuZhen cleared_scenes")
    nodes = parse_nodes(config["nodes"], breakthrough_bonus=breakthrough_bonus)
    return nodes, (xiu_zhen["role_id"], xiu_zhen["level"])


def cleared_scene_snapshot(scene_ids):
    """Encode the explicitly cleared cultivation scenes for display.

    Args:
        scene_ids: Validated scene class IDs listed for the selected role.

    Returns:
        A list of scene IDs and their completed states in wire format.
    """
    return command_type(XIU_ZHEN_COPY_SCENE_SYNC)(
        f1=[{"f1": scene, "f2": XIU_ZHEN_COPY_SCENE_HAS_PASS} for scene in scene_ids]
    ).SerializeToString()


def learned_nodes(database, role_id):
    """Read all persisted ranks by node ID, including earlier profiles."""
    return dict(database.execute("SELECT node_id, rank FROM global_practice_ranks WHERE character_id = ?", (role_id,)))


def upgrade_node(payload, *, decoded=None):
    """Decode a single positive Practice node ID.

    Args:
        payload: Protobuf body of the upgrade request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested node ID, or None if the body is malformed.
    """
    fields = single_values(UPGRADE_REQUEST, payload, decoded=decoded)
    if not fields or fields.keys() != {1}:
        return None
    node_id = fields[1]
    return node_id if positive_item_integer(node_id) else None

"""Evaluate the optional authored loadout on the server's saved inventory."""

from dataclasses import dataclass

from pwm.game import global_fate_presets as presets
from pwm.game import global_missions
from pwm.game.global_inventory import owned_bag_stack, positive_item_integer
from pwm.game.local_rules import RuleError
from pwm.protocol.global_wire import scalar_fields

OPEN_FATE_OPERATIONS = 2136
CHANGE_SLOT = 10134
UPGRADE_ITEM = 11331
GLOBAL_FATE_LEVEL = 239
GLOBAL_FATE_COMPANION_LEVELS = {1: 259, 2: 319, 3: 339}


@dataclass(frozen=True)
class NativeAction:
    """A decoded Global Fate request that still requires ownership checks."""

    action: str
    guid: int
    group: int = 0
    slot: int = -1
    materials: tuple[tuple[int, int], ...] = ()


def native_action(message, payload):
    """Decode the supported native operations without trusting their selections.

    Args:
        message: Global request opcode.
        payload: Protobuf fields after removing the transport transformation.

    Returns:
        Parsed request or None for an unsupported or malformed operation.
    """
    try:
        if message == CHANGE_SLOT:
            fields = list(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 0}))
            values = dict(fields)
            if len(fields) != 4 or values.keys() != {1, 2, 3, 4}:
                return None
            operation, guid, group, slot = (values[key] for key in range(1, 5))
            if operation not in (0, 1) or not 0 < guid < 2**63 or group not in range(4):
                return None
            if operation == 0 and slot == 2**64 - 1:
                return NativeAction("equip", guid, group)
            if slot in range(8):
                return NativeAction("equip" if operation == 0 else "remove", guid, group, slot)
            return None
        if message != UPGRADE_ITEM:
            return None
        values = {1: [], 2: [], 3: []}
        for field, value in scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0}):
            values[field].append(value)
    except (IndexError, ValueError):
        return None
    target, materials, quantities = (values[key] for key in range(1, 4))
    if (
        len(target) != 1
        or not 0 < target[0] < 2**63
        or not materials
        or len(materials) != len(quantities)
        or len(set(materials)) != len(materials)
        or not all(0 < guid < 2**63 for guid in materials)
        or not all(map(positive_item_integer, quantities))
    ):
        return None
    return NativeAction("upgrade", target[0], materials=tuple(zip(materials, quantities, strict=True)))


DEPLOYMENT_SCHEMA = """
    CREATE TABLE IF NOT EXISTS global_fate_companions (
        character_id INTEGER NOT NULL REFERENCES global_roles(character_id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 3),
        guid TEXT NOT NULL,
        PRIMARY KEY (character_id, position),
        UNIQUE (character_id, guid)
    )
"""


@dataclass(frozen=True)
class CharmProfile:
    slots: dict[int, frozenset[int]]
    strength: int
    resonance_strength: int
    material_id: int
    quantity: int
    upgrade_strength: int
    slot_missions: dict[int, int]
    slot_levels: dict[int, int]
    slot_companions: dict[int, int]
    companion_rates: dict[int, int]
    companion_missions: dict[int, int]
    native_wire: bool

    @classmethod
    def parse(cls, config, bag, missions=None):
        """Read a local loadout rule with an explicit one-step material cost.

        Args:
            config: Authored slot, bonus and upgrade settings.
            bag: Validated inventory catalogue.
            missions: Companion GUIDs and their required missions.

        Returns:
            The validated rule for the current server.

        Raises:
            ValueError: A slot, item, bonus or cost cannot be applied.
        """
        required = {"slots", "strength", "resonance_strength", "upgrade"}
        if (
            bag is None
            or not isinstance(config, dict)
            or not required.issubset(config)
            or config.keys()
            - required
            - {"slot_missions", "slot_levels", "slot_companions", "companion_rates", "native_wire"}
            or not isinstance(config["slots"], dict)
            or not config["slots"]
        ):
            raise ValueError("Fate charms require a bag and a nonempty slot profile")
        cost = config["upgrade"]
        if (
            not isinstance(cost, dict)
            or cost.keys() != {"item_id", "quantity", "strength"}
            or not all(positive_item_integer(value) for value in cost.values())
            or cost["item_id"] not in bag.items
            or not positive_item_integer(config["strength"])
            or not positive_item_integer(config["resonance_strength"])
        ):
            raise ValueError("Invalid Fate charm material or bonus")
        slots = {}
        for key, items in config["slots"].items():
            if (
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdecimal()
                or len(key) > 10
                or str(int(key)) != key
                or int(key) >= 2**31
                or not isinstance(items, list)
                or not items
                or any(
                    not positive_item_integer(item)
                    or item == cost["item_id"]
                    or item not in bag.items
                    or bag.items[item].max_stack != 1
                    for item in items
                )
            ):
                raise ValueError("Invalid Fate charm slot or item")
            slots[int(key)] = frozenset(items)

        def requirements(field, maximum):
            """Read positive requirements keyed by the profile's own slot names.

            Args:
                field: Configuration key for one requirement type.
                maximum: Highest supported value for that type.

            Returns:
                Thresholds indexed by numeric slot ID.

            Raises:
                ValueError: A slot or its requirement is invalid.
            """
            values = config.get(field, {})
            if not isinstance(values, dict) or any(
                key not in config["slots"] or type(value) is not int or not 1 <= value <= maximum
                for key, value in values.items()
            ):
                raise ValueError(f"Invalid Fate charm requirements for {field}")
            return {int(key): value for key, value in values.items()}

        positions = requirements("slot_companions", 3)
        native_wire = config.get("native_wire", False)
        if type(native_wire) is not bool or native_wire and any(slot // 8 != positions.get(slot, 0) for slot in slots):
            raise ValueError("Native Fate positions require eight slots per group, numbered from zero")
        levels = requirements("slot_levels", 2**31 - 1)
        if native_wire:
            for slot, group in positions.items():
                levels[slot] = max(levels.get(slot, 1), GLOBAL_FATE_COMPANION_LEVELS[group])
        rates = config.get("companion_rates", {})
        known = {str(guid) for guid in missions or {}}
        if (
            not isinstance(rates, dict)
            or bool(positions) != bool(rates)
            or any(key not in known or type(rate) is not int or not 1 <= rate <= 100 for key, rate in rates.items())
        ):
            raise ValueError("Expected deployment rates for quest companions")
        return cls(
            slots,
            config["strength"],
            config["resonance_strength"],
            cost["item_id"],
            cost["quantity"],
            cost["strength"],
            requirements("slot_missions", global_missions.MAX_MISSION_ID),
            levels,
            positions,
            {int(key): rate for key, rate in rates.items()},
            missions or {},
            native_wire,
        )

    def _deploy(self, database, role_id, position, guid):
        """Assign an earned companion to a single position or release it.

        Args:
            database: Connection in the current write transaction.
            role_id: Owner of the companion.
            position: Configured position shared by the role's presets.
            guid: Companion to assign, or None to clear the position.

        Raises:
            RuleError: The position or companion is unavailable or already occupied elsewhere.
        """
        if type(position) is not int or position not in self.slot_companions.values():
            raise RuleError("fate_position_unavailable", 409)
        if guid is None:
            database.execute(
                "DELETE FROM global_fate_companions WHERE character_id = ? AND position = ?", (role_id, position)
            )
            return
        if (
            type(guid) is not int
            or guid not in self.companion_rates
            or not global_missions.mission_is_turned_in(database, role_id, self.companion_missions[guid])
        ):
            raise RuleError("fate_companion_unavailable", 409)
        if database.execute(
            """
            SELECT 1 FROM global_fate_companions WHERE character_id = ? AND guid = ? AND position != ?
        """,
            (role_id, str(guid), position),
        ).fetchone():
            raise RuleError("fate_companion_deployed", 409)
        database.execute(
            """
            INSERT INTO global_fate_companions (character_id, position, guid) VALUES (?, ?, ?)
            ON CONFLICT(character_id, position) DO UPDATE SET guid = excluded.guid
        """,
            (role_id, position, str(guid)),
        )

    def deployments(self, database, role_id):
        """Recheck saved deployments against the current profile and mission history.

        Args:
            database: World database in the current transaction.
            role_id: Owner of the deployment slots.

        Returns:
            Eligible companion GUIDs by position.
        """
        if not self.slot_companions:
            return {}
        rows = database.execute("SELECT position, guid FROM global_fate_companions WHERE character_id = ?", (role_id,))
        deployed = {}
        for position, saved in rows:
            guid = int(saved)
            if (
                position in self.slot_companions.values()
                and guid in self.companion_rates
                and global_missions.mission_is_turned_in(database, role_id, self.companion_missions[guid])
            ):
                deployed[position] = guid
        return deployed

    def _contribution(self, equipped, upgraded, deployed):
        """Apply each group's resonance before its companion percentage.

        Args:
            equipped: Active slots mapped to owned charm GUIDs.
            upgraded: Equipped charm GUIDs with the upgrade applied.
            deployed: Active companion GUIDs by position.

        Returns:
            The sum of the individual groups' integer strength bonuses.
        """
        total = 0
        for position in {0, *self.slot_companions.values()}:
            group = {slot for slot in self.slots if self.slot_companions.get(slot, 0) == position}
            active = group.intersection(equipped)
            if not active:
                continue
            amount = len(active) * self.strength
            amount += sum(equipped[slot] in upgraded for slot in active) * self.upgrade_strength
            if active == group:
                amount += self.resonance_strength
            rate = self.companion_rates[deployed[position]] if position else 100
            total += amount * rate // 100
        return total

    def available_slots(self, database, role_id, *, level=1, deployed=None):
        """Apply level, quest and deployment conditions for this role.

        Args:
            database: Connection holding the current quest progress.
            role_id: Owner of the loadout.
            level: Saved role level, defaulting to the starting level.
            deployed: Current role deployments, read from storage if omitted.

        Returns:
            Eligible slots and their allowed item types.
        """
        if deployed is None:
            deployed = self.deployments(database, role_id)
        return {
            slot_id: items
            for slot_id, items in self.slots.items()
            if level >= self.slot_levels.get(slot_id, 1)
            and (slot_id not in self.slot_companions or self.slot_companions[slot_id] in deployed)
            and (
                slot_id not in self.slot_missions
                or global_missions.mission_is_turned_in(database, role_id, self.slot_missions[slot_id])
            )
        }

    def wire_items(self, database, role_id, stacks, *, level):
        """Read the three preset positions and rank of each native charm.

        Closed slots retain their saved selection but are omitted from the
        item data until the role becomes eligible for them again.

        Args:
            database: Connection holding the current inventory and loadouts.
            role_id: Owner of the items.
            stacks: Backpack stacks, including any cleared slots.
            level: Current character level.

        Returns:
            Encoded positions and rank indexed by each native charm GUID.
        """
        item_ids = set().union(*self.slots.values())
        items = {stack.guid: stack.item_id for stack in stacks if stack is not None and stack.item_id in item_ids}
        if not items:
            return {}
        positions = {guid: [0, 0, 0] for guid in items}
        allowed = self.available_slots(database, role_id, level=level)
        for preset, slot, guid in database.execute(
            "SELECT preset_id, slot_id, guid FROM global_fate_preset_slots WHERE character_id = ?", (role_id,)
        ):
            if guid in items and items[guid] in allowed.get(slot, ()):
                group, index = divmod(slot, 8)
                positions[guid][preset] = 100 * group + index + 1
        return {guid: (tuple(where), int(presets.upgraded(database, guid))) for guid, where in positions.items()}

    def owned_native_change(self, database, role_id, action, *, level):
        """Map a client selection to the active preset's local slot operation.

        Auto-equipping uses the first compatible free position in the selected
        group. Removal requires the named item to still occupy the named slot.

        Args:
            database: Connection in the owner's write transaction.
            role_id: Current role requesting the operation.
            action: Parsed native request.
            level: Current character level.

        Returns:
            Validated operation in the authored loadout format.

        Raises:
            RuleError: The request names an unavailable item or slot.
        """
        if action.action == "upgrade":
            return {"action": "upgrade", "guid": action.guid}
        preset = presets.active_preset(database, role_id)
        occupied = dict(
            database.execute(
                "SELECT slot_id, guid FROM global_fate_preset_slots WHERE character_id = ? AND preset_id = ?",
                (role_id, preset),
            )
        )
        slot = 8 * action.group + action.slot
        if action.action == "remove":
            if occupied.get(slot) != action.guid:
                raise RuleError("fate_slot_unavailable", 409)
            return {"action": "remove", "slot": slot, "preset": preset}
        if action.slot == -1:
            selected = owned_bag_stack(database, role_id, action.guid)
            allowed = self.available_slots(database, role_id, level=level)
            slot = next(
                (
                    key
                    for key in sorted(allowed)
                    if selected is not None
                    and key // 8 == action.group
                    and key not in occupied
                    and selected[1].item_id in allowed[key]
                ),
                None,
            )
            if slot is None:
                raise RuleError("fate_slot_unavailable", 409)
        return {"action": "equip", "slot": slot, "preset": preset, "guid": action.guid}

    def state(self, database, role_id, change=None, *, level=1, changed_slots=None, upgrade_material=None):
        """Apply one owned item action and derive the bonus from the current set.

        Args:
            database: Connection in the caller's transaction.
            role_id: Owned character that passed the feature level gate.
            change: Optional action for the currently selected preset.
            level: Current role level from the server.
            changed_slots: Optional output for material changes to publish after commit.
            upgrade_material: Explicit material stacks selected by the native client.

        Returns:
            The active set, upgraded items and total strength contribution.

        Raises:
            RuleError: The action is invalid or cannot be applied.
        """
        if change is not None and change.get("action") == "deploy":
            if change.keys() != {"action", "position", "guid"}:
                raise RuleError("invalid_fate_action", 400)
            self._deploy(database, role_id, change["position"], change["guid"])
            change = None
        deployed = self.deployments(database, role_id)
        allowed_slots = self.available_slots(database, role_id, level=level, deployed=deployed)
        if change is not None:
            action = change.get("action")
            if action == "upgrade" and change.keys() == {"action", "guid"}:
                guid = change["guid"]
                if (
                    type(guid) is not int
                    or guid not in presets.slots(database, role_id, allowed_slots=allowed_slots).values()
                ):
                    raise RuleError("fate_upgrade_unavailable", 409)
                spent = presets.upgrade(
                    database,
                    role_id,
                    guid,
                    item_ids=set().union(*allowed_slots.values()),
                    material_id=self.material_id,
                    quantity=self.quantity,
                    selected=upgrade_material,
                )
                if spent is None:
                    raise RuleError("fate_upgrade_unavailable", 409)
                if changed_slots is not None:
                    changed_slots.update(spent)
            elif (
                action == "equip"
                and change.keys() == {"action", "slot", "preset", "guid"}
                and change["guid"] is not None
            ) or (action == "remove" and change.keys() == {"action", "slot", "preset"}):
                if not presets.update_slot(
                    database, role_id, change["preset"], change["slot"], change.get("guid"), allowed_slots=allowed_slots
                ):
                    raise RuleError("fate_slot_unavailable", 409)
            else:
                raise RuleError("invalid_fate_action", 400)
        equipped = presets.slots(database, role_id, allowed_slots=allowed_slots)
        upgraded = sorted(guid for guid in equipped.values() if presets.upgraded(database, guid))
        state = {
            "preset": presets.active_preset(database, role_id),
            "slots": equipped,
            "upgraded": upgraded,
            "strength_bonus": self._contribution(equipped, upgraded, deployed),
        }
        if self.slot_companions:
            state["companions"] = deployed
        return state

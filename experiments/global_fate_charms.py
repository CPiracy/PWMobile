"""Evaluate the optional authored loadout on the server's saved inventory."""

from dataclasses import dataclass

import global_fate_presets as presets
import global_missions
from global_inventory import positive_item_integer
from local_rules import RuleError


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

    @classmethod
    def parse(cls, config, bag):
        """Read a local loadout rule with an explicit one-step material cost.

        Args:
            config: Authored slot, bonus and upgrade settings.
            bag: Validated inventory catalogue.

        Returns:
            The validated rule for the current server.

        Raises:
            ValueError: A slot, item, bonus or cost cannot be applied.
        """
        required = {"slots", "strength", "resonance_strength", "upgrade"}
        if (bag is None or not isinstance(config, dict)
                or not required.issubset(config)
                or config.keys() - required - {"slot_missions", "slot_levels"}
                or not isinstance(config["slots"], dict) or not config["slots"]):
            raise ValueError("Fate charms require a bag and a nonempty slot profile")
        cost = config["upgrade"]
        if (not isinstance(cost, dict) or cost.keys() != {"item_id", "quantity", "strength"}
                or not all(positive_item_integer(value) for value in cost.values())
                or cost["item_id"] not in bag.items
                or not positive_item_integer(config["strength"])
                or not positive_item_integer(config["resonance_strength"])):
            raise ValueError("Invalid Fate charm material or bonus")
        slots = {}
        for key, items in config["slots"].items():
            if (not isinstance(key, str) or not key.isascii() or not key.isdecimal() or len(key) > 10
                    or str(int(key)) != key or int(key) >= 2**31 or not isinstance(items, list) or not items
                    or any(not positive_item_integer(item) or item == cost["item_id"] or item not in bag.items
                           or bag.items[item].max_stack != 1 for item in items)):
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
                    for key, value in values.items()):
                raise ValueError(f"Invalid Fate charm requirements for {field}")
            return {int(key): value for key, value in values.items()}

        return cls(slots, config["strength"], config["resonance_strength"],
                   cost["item_id"], cost["quantity"], cost["strength"],
                   requirements("slot_missions", global_missions.MAX_MISSION_ID),
                   requirements("slot_levels", 2**31 - 1))

    def available_slots(self, database, role_id, *, level=1):
        """Apply level and quest conditions together for this role.

        Args:
            database: Connection holding the current quest progress.
            role_id: Owner of the loadout.
            level: Saved role level, defaulting to the starting level.

        Returns:
            Eligible slots and their allowed item types.
        """
        return {slot_id: items for slot_id, items in self.slots.items()
                if level >= self.slot_levels.get(slot_id, 1)
                and (slot_id not in self.slot_missions
                     or global_missions.mission_is_turned_in(database, role_id, self.slot_missions[slot_id]))}

    def state(self, database, role_id, change=None, *, level=1, changed_slots=None):
        """Apply one owned item action and derive the bonus from the current set.

        Args:
            database: Connection in the caller's transaction.
            role_id: Owned character that passed the feature level gate.
            change: Optional action for the currently selected preset.
            level: Current role level from the server.
            changed_slots: Optional output for material changes to publish after commit.

        Returns:
            The active set, upgraded items and total strength contribution.

        Raises:
            RuleError: The action is invalid or cannot be applied.
        """
        allowed_slots = self.available_slots(database, role_id, level=level)
        if change is not None:
            action = change.get("action")
            if action == "upgrade" and change.keys() == {"action", "guid"}:
                guid = change["guid"]
                if type(guid) is not int or guid not in presets.slots(database, role_id, allowed_slots=allowed_slots).values():
                    raise RuleError("fate_upgrade_unavailable", 409)
                spent = presets.upgrade(database, role_id, guid, item_ids=set().union(*allowed_slots.values()),
                                        material_id=self.material_id, quantity=self.quantity)
                if spent is None:
                    raise RuleError("fate_upgrade_unavailable", 409)
                if changed_slots is not None:
                    changed_slots.update(spent)
            elif ((action == "equip" and change.keys() == {"action", "slot", "preset", "guid"}
                   and change["guid"] is not None)
                  or (action == "remove" and change.keys() == {"action", "slot", "preset"})):
                if not presets.update_slot(database, role_id, change["preset"], change["slot"],
                                           change.get("guid"), allowed_slots=allowed_slots):
                    raise RuleError("fate_slot_unavailable", 409)
            else:
                raise RuleError("invalid_fate_action", 400)
        equipped = presets.slots(database, role_id, allowed_slots=allowed_slots)
        upgraded = sorted(guid for guid in equipped.values() if presets.upgraded(database, guid))
        bonus = len(equipped) * self.strength + len(upgraded) * self.upgrade_strength
        if len(equipped) == len(self.slots):
            bonus += self.resonance_strength
        return {"preset": presets.active_preset(database, role_id), "slots": equipped,
                "upgraded": upgraded, "strength_bonus": bonus}

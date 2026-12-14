"""Evaluate the optional authored loadout on the server's saved inventory."""

from dataclasses import dataclass

import global_fate_presets as presets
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
        if (bag is None or not isinstance(config, dict)
                or config.keys() != {"slots", "strength", "resonance_strength", "upgrade"}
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
        return cls(slots, config["strength"], config["resonance_strength"],
                   cost["item_id"], cost["quantity"], cost["strength"])

    def state(self, database, role_id, change=None):
        """Apply one owned item action and derive the bonus from the current set.

        Args:
            database: Connection in the caller's transaction.
            role_id: Owned character that passed the feature level gate.
            change: Optional action for the currently selected preset.

        Returns:
            The active set, upgraded items and total strength contribution.

        Raises:
            RuleError: The action is invalid or cannot be applied.
        """
        if change is not None:
            action = change.get("action")
            if action == "upgrade" and change.keys() == {"action", "guid"}:
                guid = change["guid"]
                if (type(guid) is not int or guid not in presets.slots(database, role_id, allowed_slots=self.slots).values()
                        or not presets.upgrade(database, role_id, guid, item_ids=set().union(*self.slots.values()),
                                               material_id=self.material_id, quantity=self.quantity)):
                    raise RuleError("fate_upgrade_unavailable", 409)
            elif ((action == "equip" and change.keys() == {"action", "slot", "preset", "guid"}
                   and change["guid"] is not None)
                  or (action == "remove" and change.keys() == {"action", "slot", "preset"})):
                if not presets.update_slot(database, role_id, change["preset"], change["slot"],
                                           change.get("guid"), allowed_slots=self.slots):
                    raise RuleError("fate_slot_unavailable", 409)
            else:
                raise RuleError("invalid_fate_action", 400)
        equipped = presets.slots(database, role_id, allowed_slots=self.slots)
        upgraded = sorted(guid for guid in equipped.values() if presets.upgraded(database, guid))
        bonus = len(equipped) * self.strength + len(upgraded) * self.upgrade_strength
        if len(equipped) == len(self.slots):
            bonus += self.resonance_strength
        return {"preset": presets.active_preset(database, role_id), "slots": equipped,
                "upgraded": upgraded, "strength_bonus": bonus}

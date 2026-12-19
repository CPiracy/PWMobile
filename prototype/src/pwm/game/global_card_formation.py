"""Maintain prepared cards across configured local formations."""

from dataclasses import dataclass

from pwm.db import cards as store
from pwm.db.cards import ACTIVE_SCHEMA as ACTIVE_SCHEMA
from pwm.db.cards import RANK_SCHEMA as RANK_SCHEMA
from pwm.db.cards import SCHEMA as SCHEMA
from pwm.db.cards import initialize as initialize
from pwm.game.global_inventory import positive_item_integer
from pwm.game.global_missions import mission_is_turned_in
from pwm.protocol.catalog import command_type

CARD_OPERATION = 10498
SYNC_CARD = 11656
OPEN_CARD_FIELD = 1306
INITIAL = 0
EQUIP = 0
UNEQUIP = 1
RANK_UP = 4
RANKED_UP = 1
EQUIPPED = 4
UNEQUIPPED = 5
OPEN_ARRAY = 7
CLOSE_ARRAY = 8
BATTLEARRAY = 6
RUNE_CAPACITY = 200
ORDINARY_SLOT_COUNT = 5
SLOT_COUNT = 6


@dataclass(frozen=True)
class PreparedCard:
    """Describe the slots allowed for one card instance."""

    guid: int
    card_id: int
    slots: frozenset[int]

    @classmethod
    def parse(cls, config):
        """Validate one ordinary card without assigning an equipment slot."""
        if not isinstance(config, dict) or config.keys() != {"guid", "card_id", "slots"}:
            raise ValueError("Expected card GUID, ID and slots")
        if (
            type(config["guid"]) is not int
            or not 0 < config["guid"] < 2**63
            or not positive_item_integer(config["card_id"])
        ):
            raise ValueError("Invalid card identifier")
        slots = config["slots"]
        if (
            not isinstance(slots, list)
            or not slots
            or any(type(slot) is not int or slot not in range(ORDINARY_SLOT_COUNT) for slot in slots)
            or len(set(slots)) != len(slots)
        ):
            raise ValueError("Card formation requires distinct ordinary slots")
        return cls(config["guid"], config["card_id"], frozenset(slots))


@dataclass(frozen=True)
class Resonance:
    """Define one optional bonus for a complete set in the active array."""

    card_ids: frozenset[int]
    critical_bonus: int

    @classmethod
    def parse(cls, rule, cards):
        """Require distinct ordinary card templates and an explicit positive bonus."""
        if not isinstance(rule, dict) or rule.keys() != {"card_ids", "critical_bonus"}:
            raise ValueError("Invalid card resonance rule")
        ids = rule["card_ids"]
        if (
            not isinstance(ids, list)
            or not 2 <= len(ids) <= ORDINARY_SLOT_COUNT
            or not all(map(positive_item_integer, ids))
            or len(set(ids)) != len(ids)
            or not set(ids) <= {card.card_id for card in cards}
            or not positive_item_integer(rule["critical_bonus"])
        ):
            raise ValueError("Invalid resonance card IDs or critical bonus")
        return cls(frozenset(ids), rule["critical_bonus"])


@dataclass(frozen=True)
class CardFormation:
    """Group one role's primary upgradeable card and optional ordinary companions."""

    role_id: int
    primary: PreparedCard
    additional_cards: tuple[PreparedCard, ...]
    array_count: int = 1
    upgrade_material_id: int | None = None
    upgrade_material_quantity: int = 0
    rank_material_guid: int | None = None
    reward_mission_id: int | None = None
    resonance: Resonance | None = None

    @classmethod
    def parse(cls, config):
        """Validate the authored card and permitted positions before listening.

        Args:
            config: JSON formation profile, or None to disable it.

        Returns:
            The configured formation, or None if disabled.

        Raises:
            ValueError: A role, card identifier, or declared slot is invalid.
        """
        if config is None:
            return None
        optional = {
            "upgrade",
            "array_count",
            "rank_material_guid",
            "reward_mission_id",
            "additional_cards",
            "resonance",
        }
        if not isinstance(config, dict) or config.keys() - optional != {"role_id", "guid", "card_id", "slots"}:
            raise ValueError("Card formation requires role_id, guid, card_id and slots")
        if type(config["role_id"]) is not int or not 0 < config["role_id"] < 2**63:
            raise ValueError("Invalid card formation role_id")
        primary = PreparedCard.parse({key: config[key] for key in ("guid", "card_id", "slots")})
        extra = config.get("additional_cards", [])
        if not isinstance(extra, list):
            raise ValueError("Expected a list of additional cards")
        additional = tuple(PreparedCard.parse(card) for card in extra)
        guids = {primary.guid, *(card.guid for card in additional)}
        if len(guids) != 1 + len(additional):
            raise ValueError("Duplicate card GUID")
        array_count = config.get("array_count", 1)
        if type(array_count) is not int or array_count not in (1, 2):
            raise ValueError("Card formation array_count must be one or two")
        if "reward_mission_id" in config and not positive_item_integer(config["reward_mission_id"]):
            raise ValueError("Rune reward requires a positive mission ID")
        upgrade = config.get("upgrade")
        rank_material_guid = config.get("rank_material_guid")
        if "rank_material_guid" in config and (
            upgrade is not None
            or type(rank_material_guid) is not int
            or not 0 < rank_material_guid < 2**63
            or rank_material_guid in guids
        ):
            raise ValueError("Rune rank requires a distinct material card GUID")
        if upgrade is None:
            material_id, quantity = None, 0
        elif (
            not isinstance(upgrade, dict)
            or upgrade.keys() != {"item_id", "quantity"}
            or not all(map(positive_item_integer, upgrade.values()))
        ):
            raise ValueError("Card upgrade requires a positive material item and quantity")
        else:
            material_id, quantity = upgrade["item_id"], upgrade["quantity"]
        return cls(
            config["role_id"],
            primary,
            additional,
            array_count,
            material_id,
            quantity,
            rank_material_guid,
            config.get("reward_mission_id"),
            Resonance.parse(config["resonance"], (primary, *additional)) if "resonance" in config else None,
        )

    @property
    def guid(self):
        """Return the single card eligible for upgrades."""
        return self.primary.guid

    @property
    def card_id(self):
        """Return the template used for the primary and rank material cards."""
        return self.primary.card_id

    def available(self, database):
        """Check ownership against the committed quest reward.

        Args:
            database: Connection used to read or change the formation.

        Returns:
            Whether the configured role has earned the cards or starts with them.
        """
        return self.reward_mission_id is None or mission_is_turned_in(database, self.role_id, self.reward_mission_id)

    def grant_exp_runes(self, database, role_id, card_id, count):
        """Credit one EXP template in the owner's open inventory transaction."""
        if role_id != self.role_id or not self.available(database):
            return False
        templates = {template for template, _ in store.runes(database, role_id)}
        if card_id not in templates:
            duplicate = self.rank_material_guid is not None and not self.card_rank(database)
            if 1 + len(self.additional_cards) + duplicate + len(templates) >= RUNE_CAPACITY:
                return False
        store.grant(database, role_id, card_id, count)
        return True

    def requested_change(self, values):
        """Accept placement or removal of the prepared card in a valid slot.

        Args:
            values: Validated card operation fields with ordered coordinates.

        Returns:
            The operation, card GUID, array index and slot, or None for a refusal.
        """
        if values.keys() != {1, 2, 4}:
            return None
        coordinates = values[4]
        card = next((entry for entry in (self.primary, *self.additional_cards) if entry.guid == values.get(2)), None)
        if (
            values.get(1) in (EQUIP, UNEQUIP)
            and card is not None
            and len(coordinates) == 2
            and coordinates[0] in range(self.array_count)
            and coordinates[1] in card.slots
        ):
            return values[1], card.guid, coordinates[0], coordinates[1]
        return None

    def requested_active_array(self, values):
        """Decode a native open or close operation for a configured array.

        The client can write an explicit zero card GUID because an array
        operation selects a formation without acting on an individual card.

        Args:
            values: Validated card operation fields with ordered coordinates.

        Returns:
            The operation and index, or None for a different request.
        """
        coordinates = values.get(4, ())
        if (
            values.keys() <= {1, 2, 4}
            and values.get(2, 0) == 0
            and values.get(1) in (OPEN_ARRAY, CLOSE_ARRAY)
            and len(coordinates) == 1
            and coordinates[0] in range(self.array_count)
        ):
            return values[1], coordinates[0]
        return None

    def requests_rank_up(self, values):
        """Match the native rank request for the configured Rune and its duplicate.

        Args:
            values: Validated card operation fields with ordered coordinates.

        Returns:
            Whether the packet matches the prepared rank operation.
        """
        if self.rank_material_guid is None:
            return False
        return values == {1: RANK_UP, 2: self.guid, 3: (self.rank_material_guid,)}

    def save_rank(self, database):
        """Save the first rank in the caller's write transaction."""
        store.save_rank(database, self.role_id, self.guid)

    def active_index(self, database):
        """Resolve the stored active array within the configured profile.

        Args:
            database: World database used to read the saved array index.

        Returns:
            The saved index when configured, zero for an unavailable saved index, or -1 when closed.
        """
        active_idx = store.active_index(database, self.role_id)
        return active_idx if active_idx == -1 or active_idx in range(self.array_count) else 0

    def equipped_slot(self, database):
        """Read the primary card's slot in the active array, if any."""
        active = self.active_index(database)
        if active < 0:
            return None
        return self.placements(database, active).get(self.guid)

    def placements(self, database, active):
        """Read the small active formation by card identifier."""
        return {guid: slot for _, slot, guid in store.placements(database, self.role_id, array=active)}

    def critical_bonus(self, database):
        """Compute the configured bonus from earned cards in valid active positions.

        Args:
            database: Read transaction for a consistent formation snapshot.

        Returns:
            Zero for an inactive, incomplete or unavailable set.
        """
        if self.resonance is None or not self.available(database):
            return 0
        active = self.active_index(database)
        if active < 0:
            return 0
        placed = self.placements(database, active)
        equipped = {
            card.card_id for card in (self.primary, *self.additional_cards) if placed.get(card.guid) in card.slots
        }
        return self.resonance.critical_bonus if self.resonance.card_ids <= equipped else 0

    def card_rank(self, database):
        """Return the rank of the prepared card.

        Args:
            database: World database in the caller's transaction.
        Returns:
            The saved rank or zero with an upgrade configured, otherwise the prepared rank of one.
        """
        if self.upgrade_material_id is None and self.rank_material_guid is None:
            return 1
        return store.rank(database, self.role_id, self.guid)

    def snapshot(self, database, *, change=None, active_change=None, rank_up=False):
        """Encode the formation after applying a requested change in the caller's transaction.

        Only an explicit placement can replace a hidden occupant left by a
        different profile. Reading or switching arrays preserves that state.

        Args:
            database: World database in the caller's transaction.
            change: Validated placement or removal with its array index, or None to restore state.
            active_change: Validated open or close operation for a configured array.
            rank_up: Whether to consume the prepared duplicate and save the first rank.

        Returns:
            Encoded cards and slots, or None if unavailable or refused.

        Raises:
            pwm.db.errors.Error: SQLite could not record or read the placement.
        """
        if not self.available(database):
            return None
        sync_type = INITIAL
        rank = self.card_rank(database)
        if rank_up:
            if self.rank_material_guid is None or rank:
                return None
            self.save_rank(database)
            rank = 1
            sync_type = RANKED_UP
        active_idx = self.active_index(database)
        if active_change is not None:
            operation, array_idx = active_change
            if operation == CLOSE_ARRAY and active_idx != array_idx:
                return None
            next_active_idx = array_idx if operation == OPEN_ARRAY else -1
            if next_active_idx != active_idx and not store.activate(database, self.role_id, next_active_idx):
                return None
            active_idx = next_active_idx
            sync_type = BATTLEARRAY
        prepared = (self.primary, *self.additional_cards)
        allowed = {entry.guid: entry.slots for entry in prepared}
        if change is not None:
            operation, guid, array_idx, slot = change
            if operation == EQUIP:
                occupant = store.occupant(database, self.role_id, array_idx, slot)
                if occupant is not None and occupant != guid and slot in allowed.get(occupant, ()):
                    return None
                saved = store.equip(database, self.role_id, array_idx, guid, slot)
                sync_type = EQUIPPED
            else:
                saved = store.remove(database, self.role_id, array_idx, guid, slot)
                sync_type = UNEQUIPPED
            if not saved:
                return None
        rows = store.placements(database, self.role_id)
        equipped = {(idx, slot): guid for idx, slot, guid in rows if slot in allowed.get(guid, ())}
        snapshot = command_type(SYNC_CARD)(f3=active_idx, f4=0, f5=sync_type)
        for idx in range(self.array_count):
            snapshot.f2.add(f1=[equipped.get((idx, slot), 0) for slot in range(SLOT_COUNT)])
        records = [(entry.guid, entry.card_id, rank if entry is self.primary else 1) for entry in prepared]
        if self.rank_material_guid is not None and not rank:
            records.append((self.rank_material_guid, self.card_id, 0))
        for guid, template, level in records:
            snapshot.f1.add(f1=guid, f2=template, f3=level, f4=1, f6=1)
        for card_id, quantity in store.runes(database, self.role_id):
            snapshot.f1.add(f1=(1 << 63) | card_id, f2=card_id, f3=0, f4=1, f6=quantity)
        return snapshot.SerializeToString()

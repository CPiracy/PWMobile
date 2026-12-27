"""Select quest-earned companions independently of ordinary pet slots."""

from dataclasses import dataclass

from pwm.db import eidolons as store
from pwm.db import missions as mission_store
from pwm.db.eidolons import SCHEMA as SCHEMA
from pwm.db.eidolons import SKILL_SCHEMA as SKILL_SCHEMA
from pwm.db.roles import level
from pwm.game.global_inventory import positive_item_integer, spend_material
from pwm.game.global_missions import mission_is_turned_in
from pwm.protocol.catalog import command_type, single_values

REQUEST_PACK = 12770
OPEN_SKILL_FIELD = 1963
SYNC_PACK = 11652
SELECT = 10365
SYNC = 11999
LEARN = 11276
LEARNED = 12923
SYNC_FORMATION = 10306
MOON_DEITY = 23
MOON_SHIFT = 25
SWINGING_STRIKE_II = 421
SKILL_BOOKS = {(MOON_SHIFT, 0): 11550, (SWINGING_STRIKE_II, 0): 12276}


@dataclass(frozen=True)
class Companion:
    """Define a quest companion and its optional authored mutation level."""

    data_id: int
    mutant: bool = False
    variant_level: int | None = None
    egg_item: int | None = None


def parse(profile, missions):
    """Validate a map from unsigned decimal companion IDs to required quests.

    Args:
        profile: Nonempty JSON object keyed by canonical GUID strings.
        missions: Configured mission definitions indexed by ID.

    Returns:
        Mission and optional roster entries keyed by unsigned companion GUID.

    Raises:
        ValueError: If an ID or a quest reference is invalid.
    """
    if not isinstance(profile, dict) or not profile:
        raise ValueError("Expected a nonempty companion mission map")
    result = {}
    roster = {}
    for key, mission in profile.items():
        companion = None
        if isinstance(mission, dict):
            mutant = mission.get("mutant", False)
            variant_level = mission.get("variant_level")
            egg_item = mission.get("egg_item")
            if (
                mission.keys() - {"mutant", "variant_level", "egg_item"} != {"mission_id", "data_id"}
                or type(mutant) is not bool
                or type(mission["data_id"]) is not int
                or not 0 <= mission["data_id"] < 2**31
                or "egg_item" in mission
                and not positive_item_integer(egg_item)
            ):
                raise ValueError("Expected a mission ID and nonnegative Eidolon data ID")
            if "variant_level" in mission and (not mutant or not positive_item_integer(variant_level)):
                raise ValueError("Expected a positive Eidolon variant level for a mutant companion")
            companion = Companion(mission["data_id"], mutant, variant_level, egg_item)
            mission = mission["mission_id"]
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or len(key) > 20
            or int(key) >= 2**64 - 1
            or type(mission) is not int
            or mission not in missions
        ):
            raise ValueError("Expected a valid companion GUID and a configured mission")
        result[int(key)] = mission
        if companion is not None:
            roster[int(key)] = companion
    if roster and len(roster) != len(result):
        raise ValueError("Supply data IDs for all companions or none")
    return result, roster


def fate_formation(deployed):
    """Encode the one authored formation read by the client's Fate screen.

    All three positions are present so a vacant entry clears any former
    companion. This snapshot does not enable formation editing or effects.

    Args:
        deployed: Eligible companion GUIDs by the one-based server position.

    Returns:
        The selected plan and its three positions as a formation snapshot.
    """
    positions = [deployed.get(index, 2**64 - 1) for index in range(1, 4)]
    return command_type(SYNC_FORMATION)(f1=0, f2=[{"f1": 0, "f2": positions}]).SerializeToString()


def eligible(database, role_id, mission, companion):
    """Require the completed source and any configured item opening."""
    return mission_is_turned_in(database, role_id, mission) and (
        companion is None
        or companion.egg_item is None
        or mission_store.has_item_operation(database, role_id, "eidolon_egg", str(companion.egg_item))
    )


def pack(database, role_id, missions, roster, *, open_ui=False):
    """Build the parallel lists of earned slots and companions for one role.

    Args:
        database: World connection holding a snapshot or a write transaction.
        role_id: Owner of the companion list.
        missions: Required mission per companion GUID.
        roster: Companion records for the configured slots.
        open_ui: Whether the player explicitly requested the list.

    Returns:
        Encoded pack, or None when no unsolicited update is needed.
    """
    packet = command_type(SYNC_PACK)(f1=len(roster), f4=open_ui)
    for slot, guid in enumerate(sorted(roster)):
        mission = missions[guid]
        companion = roster[guid]
        if not eligible(database, role_id, mission, companion):
            continue
        packet.f2.append(slot)
        entry = packet.f3.add(f1=guid, f2=companion.data_id, f6=1, f7=companion.variant_level)
        for skill in store.skills(database, role_id, guid, mission):
            traits = entry.f41 if skill == MOON_SHIFT and companion.data_id == MOON_DEITY else entry.f42
            traits.add(f1=skill, f2=1)
    if packet.f3 or open_ui:
        return packet.SerializeToString()


def active_guid(database, role_id, missions, *, roster=None):
    """Return the selected GUID only while the matching quest is complete.

    Args:
        database: World database connection.
        role_id: Current character.
        missions: Current GUID to mission mapping.
        roster: Optional data and egg requirements by GUID.

    Returns:
        The selected companion GUID or None.
    """
    row = store.selection(database, role_id)
    if row is None:
        return None
    guid, mission = int(row[0]), row[1]
    if missions.get(guid) == mission and eligible(database, role_id, mission, (roster or {}).get(guid)):
        return guid


def selection(database, role_id, missions, payload=None, *, roster=None, decoded=None):
    """Restore or select a companion whose quest this role has turned in.

    The caller holds a transaction. SQLite uses signed integers, so the saved
    GUID uses decimal text. Both IDs must still match after a profile change.

    Args:
        database: World connection.
        role_id: Current role.
        missions: Validated GUID to quest mapping.
        payload: Single GUID field, or None to restore the previous selection.
        roster: Optional data and egg requirements by GUID.
        decoded: Optional request model from the dispatcher.

    Returns:
        Active GUID sync body, or None if no valid selection exists.
    """
    if payload is None:
        guid = active_guid(database, role_id, missions, roster=roster)
        return None if guid is None else command_type(SYNC)(f1=0, f2=guid).SerializeToString()
    values = single_values(SELECT, payload, decoded=decoded)
    if not values or values.keys() != {1}:
        return None
    guid = values[1]
    mission = missions.get(guid)
    if mission is None or not eligible(database, role_id, mission, (roster or {}).get(guid)):
        return None
    store.choose(database, role_id, guid, mission)
    return command_type(SYNC)(f1=0, f2=guid).SerializeToString()


def learn(database, role_id, missions, roster, payload, *, decoded=None):
    """Teach a selected quest companion a supported core or general trait.

    Args:
        database: Connection in the caller's immediate transaction.
        role_id: Owner of the companion and book.
        missions: Configured companion GUID to quest mapping.
        roster: Species and mutation status by GUID.
        payload: Companion GUID, skill ID and learning type.
        decoded: Optional request model from the dispatcher.

    Returns:
        Changed inventory slots and the learning result, or None on refusal.
    """
    values = single_values(LEARN, payload, decoded=decoded)
    if not values or values.keys() != {1, 2, 3}:
        return None
    guid, skill, kind = values[1], values[2], values[3]
    book = SKILL_BOOKS.get((skill, kind))
    companion = roster.get(guid)
    if book is None or companion is None or active_guid(database, role_id, missions, roster=roster) != guid:
        return None
    if skill == MOON_SHIFT and companion.data_id != MOON_DEITY:
        return None
    if skill == SWINGING_STRIKE_II and not companion.mutant:
        return None
    if not 100 <= (level(database, role_id) or 0) <= 999:
        return None
    if skill in store.skills(database, role_id, guid, missions[guid]):
        return None
    slots = spend_material(database, role_id, book, 1)
    if slots is None:
        return None
    store.learn(database, role_id, guid, missions[guid], skill, kind)
    return slots, command_type(LEARNED)(f1=guid, f2=skill, f3=kind).SerializeToString()

"""Authored body costumes for the local Global wardrobe."""

from pwm.db import costumes
from pwm.db.costumes import COSTUME_DYE_SCHEMA as COSTUME_DYE_SCHEMA
from pwm.db.costumes import COSTUME_HIDDEN_SCHEMA as COSTUME_HIDDEN_SCHEMA
from pwm.db.costumes import COSTUME_SCHEMA as COSTUME_SCHEMA
from pwm.db.costumes import COSTUME_SELECTION_SCHEMA as COSTUME_SELECTION_SCHEMA
from pwm.db.costumes import costume_color as costume_color
from pwm.db.costumes import costume_shown as costume_shown
from pwm.db.costumes import equip_costume as equip_costume
from pwm.db.costumes import load_costumes as load_costumes
from pwm.db.costumes import save_dye as save_dye
from pwm.db.costumes import toggle_costume as toggle_costume
from pwm.db.costumes import unlock_costume as unlock_costume
from pwm.protocol.catalog import single_values

EQUIP_COSTUME = 10631
COSTUME_EQUIPPED = 10540
DYE_COSTUME = 10640
TOGGLE_COSTUME_VISIBILITY = 11614
COSTUME_VISIBILITY = 13027
BODY_FASHION_PART = 2
CREATE_BODY_FASHION_VISUAL = 54
CREATE_BODY_FASHION_COLOR = 55
BROADCAST_BODY_VISUAL = 8
BROADCAST_BODY_FASHION_VISUAL = 42
BROADCAST_BODY_FASHION_COLOR = 43
CHARMING_YOUTH = 4
CHARMING_YOUTH_VISUAL = 131
BLACK_COLOR = 4
WHITE_COLOR = 0
BLACK_DYE_ITEM = 24535
WHITE_DYE_ITEM = 24500
CHARMING_YOUTH_DYE_COST = 8
CHARMING_YOUTH_BLACK_MAIN = BLACK_COLOR + 100
CHARMING_YOUTH_BLACK_WHITE = BLACK_COLOR + 100 * WHITE_COLOR
CHARMING_YOUTH_CHARM = 80
BLACK_DYE_CHARM = 4
WHITE_DYE_CHARM = 8
FASHION_COLOR_COUNT = 50


def dye_depot_enabled(bag):
    """Check whether the bag supports at least one configured dye recipe.

    Args:
        bag: Parsed backpack or None for a world without inventory.

    Returns:
        True if the supported body costume and its required dye are present.
    """
    return (
        bag is not None
        and BLACK_DYE_ITEM in bag.items
        and any(
            item.costume == CHARMING_YOUTH and item.costume_visual == CHARMING_YOUTH_VISUAL
            for item in bag.items.values()
        )
    )


def costume_argument(payload, *, command=EQUIP_COSTUME, decoded=None):
    """Read the single positive ID used by wardrobe selection and visibility.

    Args:
        payload: Protobuf body containing a wardrobe ID or part.
        command: Equipment or visibility request.
        decoded: Optional request model from the dispatcher.

    Returns:
        The requested positive ID, or None for other forms.
    """
    fields = single_values(command, payload, decoded=decoded)
    if not fields or fields.keys() != {1}:
        return None
    fashion_id = fields[1]
    return fashion_id if 0 < fashion_id < 2**31 else None


def charming_youth_dye(payload, *, decoded=None):
    """Read one supported native Fixed Dye request for Charming Youth.

    Args:
        payload: Protobuf body carrying the costume, color and part flags.
        decoded: Optional request model from the dispatcher.

    Returns:
        The saved composite color and required items, or None for other requests.
    """
    fields = single_values(DYE_COSTUME, payload, decoded=decoded)
    if fields == {1: CHARMING_YOUTH, 2: BLACK_COLOR, 3: True, 4: False}:
        return CHARMING_YOUTH_BLACK_MAIN, (BLACK_DYE_ITEM,)
    if fields == {1: CHARMING_YOUTH, 2: CHARMING_YOUTH_BLACK_WHITE, 3: True, 4: True}:
        return CHARMING_YOUTH_BLACK_WHITE, (BLACK_DYE_ITEM, WHITE_DYE_ITEM)
    return None


def costume_entry(fashion_id, color=None):
    """Build a permanent wardrobe entry and any authored fixed dye.

    Args:
        fashion_id: Authored body costume ID.
        color: Saved composite color index, or None for the default appearance.

    Returns:
        Fields for the embedded Protobuf wardrobe entry.
    """
    body = {"f1": fashion_id, "f2": -1}
    if fashion_id == CHARMING_YOUTH or color is not None:
        selected = set() if color is None else {color % 100}
        if fashion_id == CHARMING_YOUTH and color == CHARMING_YOUTH_BLACK_WHITE:
            selected.add(WHITE_COLOR)
        body["f3"] = [index in selected for index in range(FASHION_COLOR_COUNT)]
    if color is not None:
        body["f4"] = color
    return body


def can_dye(database, role_id, fashion_id):
    """Allow the equipped male Blademaster outfit to be dyed once."""
    return costumes.eligible_selection(database, role_id, fashion_id, profession=4, sex=0)


def charming_youth_charm(database, role_id):
    """Read the permanent Charming Youth and Black dye charm for male Blademasters."""
    row = costumes.owned_color(database, role_id, CHARMING_YOUTH, profession=4, sex=0)
    if row is None:
        return 0
    color = row[0]
    if color == CHARMING_YOUTH_BLACK_WHITE:
        return CHARMING_YOUTH_CHARM + BLACK_DYE_CHARM + WHITE_DYE_CHARM
    return CHARMING_YOUTH_CHARM + BLACK_DYE_CHARM * (color == CHARMING_YOUTH_BLACK_MAIN)


def change_look(database, role_id, wardrobe):
    """Apply a different visible outfit and return any newly earned entry."""
    _, selected, _ = load_costumes(database, role_id)
    fashion = next(fashion for fashion, _ in wardrobe if fashion != selected)
    unlocked = unlock_costume(database, role_id, fashion)
    if equip_costume(database, role_id, fashion) is False:
        toggle_costume(database, role_id)
    return fashion if unlocked else None

"""Earned titles and a role's saved display choice."""

from pwm.db import titles as store
from pwm.db.roles import owns_role
from pwm.db.titles import TITLE_SCHEMA as TITLE_SCHEMA
from pwm.db.titles import TITLE_SELECTION_SCHEMA as TITLE_SELECTION_SCHEMA
from pwm.db.titles import award_title as award_title
from pwm.db.titles import load_titles as load_titles
from pwm.game.local_rules import require
from pwm.protocol.catalog import command_type, single_values

SYNC_TITLE_INFO = 11489
UPDATE_TITLE = 12951
BROADCAST_CURRENT_TITLE = 10574
EQUIP_TITLE = 11173
UNEQUIP_TITLE = 11849


def parse_title_luck_bonuses(profile, maximum):
    """Parse an optional mapping of authored title IDs to luck bonuses.

    Args:
        profile: JSON object with decimal title IDs and positive integer bonuses.
        maximum: Inclusive bound on IDs and bonuses.

    Returns:
        Bonuses indexed by integer title ID.

    Raises:
        ValueError: The profile contains an invalid title ID or bonus.
    """
    if profile is None:
        return {}
    if not isinstance(profile, dict):
        raise ValueError("Title luck bonuses require a JSON object")
    bonuses = {}
    for key, bonus in profile.items():
        if (
            not isinstance(key, str)
            or not key.isascii()
            or not key.isdecimal()
            or key.startswith("0")
            or len(key) > 10
            or int(key) > maximum
            or type(bonus) is not int
            or not 1 <= bonus <= maximum
        ):
            raise ValueError("Invalid title ID or luck bonus")
        bonuses[int(key)] = bonus
    return bonuses


def title_update(title_id, acquired_at):
    """Announce a newly earned title.

    Args:
        title_id: Title shown by the character.
        acquired_at: Time at which the character acquired the title.

    Returns:
        Serialized update to the title collection.
    """
    return command_type(UPDATE_TITLE)(f1=0, f3=title_id, f4=acquired_at, f5=1, f8=0).SerializeToString()


def current_title(role_id, title_id):
    """Publish a character's selected title to observers.

    Args:
        role_id: ID of the affected character.
        title_id: Title shown by the character.

    Returns:
        Serialized current title notification.
    """
    return command_type(BROADCAST_CURRENT_TITLE)(f1=role_id, f2=title_id).SerializeToString()


def selected_title(database, role_id, titles=()):
    """Resolve the saved display choice or use the latest earned title.

    An explicit zero hides titles. Saves with no selection retain the
    default of wearing their most recently earned title.

    Args:
        database: Connection containing title and selection records.
        role_id: Owner whose title to display.
        titles: Earned titles in acquisition order, if loaded by the caller.

    Returns:
        The visible title ID, zero for an explicit hide, or None if absent.
    """
    selected = store.choice(database, role_id)
    if selected is not None:
        return selected
    return titles[-1][0] if titles else None


def title_choice_request(message, payload, *, decoded=None):
    """Read a native request to select or hide a displayed title.

    Args:
        message: Equip or unequip request ID.
        payload: Unmasked request body.
        decoded: Optional request model from the dispatcher.

    Returns:
        The choice accepted by the shared title operation, or None for malformed input.
    """
    if message == UNEQUIP_TITLE:
        return {"title_id": None} if not payload else None
    fields = single_values(message, payload, decoded=decoded)
    if fields and fields.keys() == {1} and fields[1] > 0:
        return {"title_id": fields[1]}
    return None


def title_state(database, account_id, role_id, body):
    """Read owned titles and apply an optional display choice.

    Keep the choice separate from the earned set so hiding a title or
    wearing an earlier title never removes a reward.

    Args:
        database: Database connection within the caller's transaction.
        account_id: Account in the authenticated session.
        role_id: Role whose titles are being read or selected.
        body: Display selection containing an earned ID or null, if present.

    Returns:
        Owned titles and the active title for the API, plus whether it changed.

    Raises:
        RuleError: The role, selection or title cannot be used.
        IntegrityError: The display choice could not be saved.
    """
    require(owns_role(database, account_id, role_id), "character_not_found", 404)
    titles = load_titles(database, role_id)
    old_title = selected_title(database, role_id, titles)
    earned = [{"title_id": key, "acquired_at": at} for key, at in titles]
    if body is None:
        return {"active_title": old_title or None, "titles": earned}, False
    title_id = body.get("title_id")
    require(
        body.keys() == {"title_id"} and (title_id is None or (type(title_id) is int and title_id > 0)),
        "invalid_title_selection",
        400,
    )
    require(title_id is None or any(key == title_id for key, _ in titles), "title_not_owned")
    store.choose(database, role_id, title_id or 0)
    return {"active_title": title_id, "titles": earned}, (old_title or None) != title_id


def title_info(titles, title_id=None):
    """Encode the earned titles and current display selection.

    An explicit zero remains in the message so a role can hide an earned
    title. Omitting the selection retains the most recent title default.

    Args:
        titles: Earned titles in acquisition order.
        title_id: Current ID, zero to hide, or None to use the default.

    Returns:
        Encoded title information for the local game connection.
    """
    if title_id is None and titles:
        title_id = titles[-1][0]
    return command_type(SYNC_TITLE_INFO)(
        f1=[earned for earned, _ in titles],
        f2=[acquired for _, acquired in titles],
        f7=title_id,
        f8=0,
        f9=[0] * len(titles),
    ).SerializeToString()

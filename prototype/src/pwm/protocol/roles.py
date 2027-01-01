"""Local world entry and role creation payloads for Global 17990."""

from google.protobuf.message import DecodeError

from pwm.protocol.integrity import field_occurrences
from pwm.protocol.messages import message_type

LocalGameLogin = message_type("LocalGameLogin")
CreateRole = message_type("CreateRole")
CreateRoleResult = message_type("CreateRoleResult")


def game_ticket(payload):
    """Read the opaque local ticket from either login field.

    The diagnostic login branch places the ticket in field 6 (accountname),
    while the normal Unity branch places the account name there and the
    ticket in field 7 (token). Accept whichever field carries the 32-byte
    ticket so both branches admit the same connection.

    Args:
        payload: Unmasked CG_LOGIN body.

    Returns:
        The ticket bytes, or None when no field carries a valid ticket.
    """
    try:
        request = LocalGameLogin.FromString(payload)
    except DecodeError:
        return None
    ticket = request.ticket if request.HasField("ticket") else None
    if ticket is not None and len(ticket) == 32:
        return ticket
    try:
        for number, wire, value in field_occurrences(payload):
            if number == 7 and wire == 2 and len(value) == 32:
                return value
    except ValueError:
        return None
    return ticket


def lab_accountname(payload):
    """Read the account name the native debug client places in CG_LOGIN.

    The Windows and Android lab builds authenticate through the debug login
    route, which puts the account set in the Unity profile into field 5
    (accountname) instead of a 32-byte ticket. A lab-mode stand accepts that
    name directly so the standard client can log in without an SDK token.

    Args:
        payload: Unmasked CG_LOGIN body.

    Returns:
        The account name bytes, or None when field 5 is absent or not a string.
    """
    try:
        for number, wire, value in field_occurrences(payload):
            if number == 5 and wire == 2:
                return value
    except ValueError:
        return None
    return None


def role_request(payload):
    """Validate a creation request before the database transaction.

    Args:
        payload: Unmasked role creation bytes.

    Returns:
        Name, explicitly supplied role attributes and ordered appearance values.

    Raises:
        ValueError: A field is malformed, missing or outside its encoded range.
    """
    try:
        request = CreateRole.FromString(payload)
        if not isinstance(request.name, str) or len(request.name.encode("utf-8")) > 128:
            raise ValueError("Invalid role name")
        if not all(request.HasField(key) for key in ("name", "sex", "profession")):
            raise ValueError("Missing role attributes")
        if len(request.nie_ren_value) > 4096:
            raise ValueError("Invalid role appearance")
        for number, wire, value in field_occurrences(payload):
            if 2 <= number <= 6 and (wire != 0 or 2**31 <= value < 2**64 - 2**31):
                raise ValueError("Invalid role attribute")
            if number == 7 and (wire != 0 or value >= 2**32):
                raise ValueError("Invalid role appearance")
    except (DecodeError, IndexError, UnicodeError) as error:
        raise ValueError("Malformed role creation request") from error
    fields = {key.number: value for key, value in request.ListFields() if 2 <= key.number <= 6}
    return request.name, fields, list(request.nie_ren_value)


def created_role(role, fields, appearance):
    """Keep the original byte order by emitting the identity before the visuals.

    Args:
        role: Saved character record.
        fields: Supplied attributes with the resolved default visuals.
        appearance: Ordered unsigned appearance values.

    Returns:
        A single Protobuf payload in the recorded order.
    """
    identity = CreateRoleResult(create_result=0, name=role["name"], guid=role["id"])
    visuals = CreateRoleResult(nie_ren_value=appearance)
    for number, name in enumerate(("sex", "profession", "hair_visual", "face_visual", "body_visual"), start=2):
        if number in fields:
            setattr(visuals, name, fields[number])
    return identity.SerializeToString() + visuals.SerializeToString()

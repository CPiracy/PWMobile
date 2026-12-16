"""Local world entry and role creation payloads for Global 17990."""

from google.protobuf.message import DecodeError

from pwm.protocol.global_wire import scalar_fields
from pwm.protocol.messages import message_type

LocalGameLogin = message_type("LocalGameLogin")
CreateRole = message_type("CreateRole")
CreateRoleResult = message_type("CreateRoleResult")


def game_ticket(payload):
    """Read the opaque local ticket from the login projection or reject the request."""
    try:
        request = LocalGameLogin.FromString(payload)
    except DecodeError:
        return None
    return request.ticket if request.HasField("ticket") else None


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
        for number, value in scalar_fields(payload):
            if 2 <= number <= 6 and (type(value) is not int or 2**31 <= value < 2**64 - 2**31):
                raise ValueError("Invalid role attribute")
            if number == 7 and (type(value) is not int or value >= 2**32):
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
    visuals = CreateRoleResult(sex=fields[2], profession=fields[3], nie_ren_value=appearance)
    for number, name in ((4, "hair_visual"), (5, "face_visual"), (6, "body_visual")):
        if number in fields:
            setattr(visuals, name, fields[number])
    return identity.SerializeToString() + visuals.SerializeToString()

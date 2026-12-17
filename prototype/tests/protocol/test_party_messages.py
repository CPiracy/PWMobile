"""Preserve Global party request bounds and ordered multi-member responses."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pwm.game import global_party as party
from pwm.game import global_phoenix as phoenix
from pwm.protocol.catalog import command_type, request
from pwm.protocol.global_wire import blob, integer, scalar_fields


@pytest.mark.parametrize(
    ("opcode", "decode", "fields", "expected"),
    [
        (party.INVITE, party.invite_target, [(1, 25), (2, -1), (3, 0)], 25),
        (party.REQUEST_JOIN, party.join_request_target, [(1, 1), (2, 17), (3, 0)], 17),
        (party.ACCEPT_JOIN_REQUEST, party.accepted_applicant, [(1, 9), (2, 1)], 9),
        (party.CONVERT_TO_GROUP, party.requests_group_conversion, [(1, -1), (2, 10), (3, 20)], True),
        (party.RESPOND, party.invite_response, [(1, 1), (3, 9), (5, 6), (6, -1)], (9, 6, True)),
    ],
)
def test_preserve_order_independence_and_reject_duplicates(opcode, decode, fields, expected):
    """Reuse the decoded party request for reversed tags and reject duplicates and extensions.

    Args:
        opcode: Party command number.
        decode: Action-specific argument reader.
        fields: Tag and value pairs to transmit in reverse order.
        expected: Accepted target, decision or invitation response.
    """
    body = b"".join(integer(*pair) for pair in reversed(fields))
    decoded = request(opcode, body)
    with patch("pwm.protocol.catalog.request", side_effect=AssertionError):
        assert decode(body, decoded=decoded) == expected
    assert not decode(body + integer(*fields[0]))
    assert not decode(body + integer(99, 0))


def test_single_invitee_and_explicit_boolean_values():
    """Allow the no-target sentinel while rejecting repeated invitees, invalid flags and malformed text."""
    assert party.invite_target(integer(1, -1)) == party.NO_TARGET
    assert party.invite_target(integer(1, 4) + integer(1, 5)) is None
    assert party.invite_target(integer(1, 4) + integer(4, -1)) is None
    assert party.join_request_target(integer(1, 2) + integer(2, 7) + integer(3, 0)) is None
    assert party.invite_response(integer(1, 1) + integer(3, 2) + blob(4, b"\xff") + integer(5, 3)) is None


def test_roster_wire_groups_members_and_orientation_pairs():
    """Keep member blocks and six orientation pairs interleaved while preserving partner order."""
    role = dict(
        target_id=-1,
        min_level=15,
        max_level=90,
        scene_class=6,
        name="Mage",
        level=15,
        profession=1,
        hp=100,
        max_hp=120,
        x=1.5,
        y=0.0,
        z=2.0,
        sex=1,
        is_group=True,
    )
    members = [dict(role, id=1), dict(role, id=2)]
    scene = SimpleNamespace(class_id=6, instance=11)
    result = party.roster_message(5, members, {}, {}, scene, partner_guids=(8, 9))
    tags = [number for number, _ in scalar_fields(result)]
    assert tags == [1, 2, 3, 4] + [*range(5, 18), 20] * 2 + [25, 25] + [21, 22] * 6 + [26, 40, 40]
    roster = command_type(party.SYNC_TEAM).FromString(result)
    assert list(roster.f5) == [1, 2]
    assert list(roster.f40) == [8, 9]


def test_solo_queue_requires_all_six_vacancies():
    """Require a complete six-slot vacancy list before accepting the solo queue level range."""
    model = command_type(party.AUTO_TEAM_REQUEST)(
        f1=party.PHOENIX_VALE_TARGET,
        f2=phoenix.DESTINATION,
        f4=15,
        f5=90,
        f6=False,
        f7=[3] * 6,
        f8=[-1] * 6,
        f9=False,
    )
    assert phoenix.solo_range(model.SerializeToString()) == (15, 90)
    model.f7.pop()
    assert phoenix.solo_range(model.SerializeToString()) is None

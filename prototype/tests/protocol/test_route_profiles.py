"""Check synthetic route profiles without using a running server or client materials."""

from functools import partial
from pathlib import Path

import pytest
from protocol.examples import PROFILES, example_body, fingerprint
from protocol.fixture_fields import integer
from protocol.inbound_cases import INBOUND_CASES, expected_requests, validate_requests, variation
from protocol.observe_global import Layouts, only_field_order_changed
from protocol.outbound_cases import OUTBOUND_CASES
from protocol.route_effects import FOLLOW_UP, PEER, REFUSALS, REPLIES, SCENARIO_REPLIES, SCENE_MARKERS, STATE

from pwm.game import global_auction as auction
from pwm.game import global_common_limit_shop as limits
from pwm.game import global_costumes as costumes
from pwm.game import global_decompose as decompose
from pwm.game import global_flight as flight
from pwm.game import global_inventory as bag
from pwm.game import global_missions as missions
from pwm.game import global_party as party
from pwm.game import global_personal_chat as chat
from pwm.game import global_pneuma as pneuma
from pwm.game import global_shop as shop
from pwm.game import global_star_shift as stars
from pwm.game import global_token_shop as tokens
from pwm.protocol.catalog import COMMANDS, command_type, request

MODELS = {int(key): command_type(int(key))(**fields) for group in PROFILES.values() for key, fields in group.items()}


def test_project_profiles_are_client_only_and_reproducible():
    """Tie each unique request profile to an existing test and round-trip it in strict mode."""
    assert 10002 not in MODELS
    assert len(MODELS) == sum(map(len, PROFILES.values()))
    assert not (PROFILES.keys() & OUTBOUND_CASES.keys())
    for source in PROFILES.keys() | OUTBOUND_CASES.keys():
        module, function = source.split("::")
        test = Path(__file__).parents[1] / "game" / f"{module}.py"
        assert f"def {function}(" in test.read_text(encoding="utf-8-sig"), source
    for number, model in MODELS.items():
        wire = model.SerializeToString(deterministic=True)
        assert request(number, wire, strict=True) == model, number
        assert wire or not model.DESCRIPTOR.fields, number


def test_nested_shape_checks_include_field_paths_but_ignore_values():
    """Include nested field presence in fingerprints without recording scalar or repeated values."""
    model = MODELS[12064]
    child = command_type(12064)(f1={"f1": 99, "f2": 0}, f2=2)
    assert fingerprint(model) == fingerprint(child)
    child.f1.ClearField("f2")
    assert fingerprint(model) != fingerprint(child)


ARGUMENT_CASES = [
    (10033, flight.aircraft_mark_request, 1),
    (10285, flight.flight_request, (1, (1.5, 1.5, 1.5))),
    (10944, partial(flight.flight_request, command=10944), (1, (1.5, 1.5, 1.5))),
    (11782, flight.fast_flight_request, True),
    (10371, chat.personal_chat_request, (1, "sample", None)),
    (10879, chat.tell_chat_request, (1, "sample")),
    (10058, party.join_request_target, 1),
    (12994, party.accepted_applicant, 1),
    (12245, party.member_target, 1),
    (12485, party.requests_group_conversion, True),
    (10640, costumes.charming_youth_dye, (costumes.CHARMING_YOUTH_BLACK_MAIN, (costumes.BLACK_DYE_ITEM,))),
    (11385, partial(missions.requested_mission_id, message=11385), 916),
    (12493, stars.shift_request, 1),
    (12905, partial(stars.shift_request, command=12905), 1),
    (10668, partial(shop.shop_arguments, 10668), (14, 5)),
    (11596, partial(shop.shop_arguments, 11596), (0, 2**40)),
    (12393, partial(shop.shop_arguments, 12393), (37, 2**40)),
    (10215, bag.reward_box_exchange_arguments, (1, 1)),
    (11256, partial(decompose.arguments, decoded=None), (1, 1)),
    (11120, partial(limits.common_limit_arguments, count=3), (1, 1, 1)),
    (12846, partial(limits.common_limit_arguments, count=1), (1,)),
    (10400, partial(tokens.token_shop_arguments, 10400), (1, 1, 1)),
    (12824, partial(tokens.token_shop_arguments, 12824), (1,)),
    (10280, partial(auction.arguments, 10280), {1: 1}),
    (11352, partial(auction.arguments, 11352), {1: 1}),
    (11944, partial(auction.arguments, 11944), {1: 0, 2: 4, 4: 100}),
    (12061, partial(auction.arguments, 12061), {1: 1, 2: 1, 3: 1}),
    (12164, partial(auction.arguments, 12164), {1: 0}),
]


def test_profile_checkpoints_cover_every_profile():
    """Assign one effect, refusal or state check per request and disjoint sources for server replies."""
    arguments = {number for number, _, _ in ARGUMENT_CASES} | {10628}
    assert arguments <= REPLIES.keys()
    assert set(MODELS) == REPLIES.keys() | REFUSALS.keys() | STATE.keys()
    assert len(MODELS) == len(REPLIES) + len(REFUSALS) + len(STATE)
    assert PEER | FOLLOW_UP.keys() <= REPLIES.keys()
    for follow_up in FOLLOW_UP.values():
        assert COMMANDS[follow_up].name.startswith("CG_")
    replies = {reply for reply, _ in (REPLIES | REFUSALS).values()}
    assert not (SCENARIO_REPLIES.keys() & SCENE_MARKERS.keys())
    scenarios = SCENARIO_REPLIES | SCENE_MARKERS
    assert not (scenarios.keys() & replies)
    for anchor, _ in scenarios.values():
        assert anchor in MODELS
    additional = {number for group in OUTBOUND_CASES.values() for number in group}
    assert len(additional) == sum(map(len, OUTBOUND_CASES.values()))
    assert not additional & (replies | scenarios.keys())
    for reply in replies | scenarios.keys() | additional:
        assert COMMANDS[reply].name.startswith("GC_")


@pytest.mark.parametrize(
    ("name", "operation", "card"),
    [("equip_pneuma", 0, 1), ("unequip_pneuma", 1, 1), ("unequip_pneuma_by_slot", 1, 0)],
)
def test_pneuma_formation_examples_preserve_native_position_fields(name, operation, card):
    """Keep the explicit zero selectors in the example used by the local route audit."""
    body = example_body(12445, name)
    assert pneuma.requested_deployment(body) == (operation, card, 0, 2)


@pytest.mark.parametrize("number,decode,expected", ARGUMENT_CASES)
def test_handler_arguments(number, decode, expected):
    """Decode the stored request into the arguments consumed by the game action.

    Args:
        number: Request profile to serialize.
        decode: Action-specific argument reader.
        expected: Values the handler must receive.
    """
    assert decode(MODELS[number].SerializeToString()) == expected


def test_cancel_auto_team():
    """Recognize the recorded cancellation and exclude a different action on the same command."""
    assert MODELS[10628].SerializeToString() in party.CANCEL_AUTO_TEAM_REQUESTS
    assert command_type(10628)(f1=7).SerializeToString() not in party.CANCEL_AUTO_TEAM_REQUESTS


def test_unsupported_options_are_rejected():
    """Reject unsupported group targets, fast-flight flags and decomposition options."""
    assert not party.requests_group_conversion(command_type(12485)(f1=-1, f2=7, f3=1).SerializeToString())
    assert flight.fast_flight_request(command_type(11782)(f1=2).SerializeToString()) is None
    assert decompose.arguments(command_type(11256)(f1=1, f2=1, f3=True).SerializeToString(), None) is None


def test_reordering_preserves_every_occurrence_and_repeated_values():
    """Allow different tags to move without merging duplicates or reversing any repeated list."""
    cls = command_type(12638)
    first, second = cls(f1=[1]), cls(f1=[2])
    ranks = cls(f2=[7, 8])
    body = b"".join(m.SerializeToString() for m in (first, ranks, second))
    canonical = cls(f1=[1, 2], f2=[7, 8]).SerializeToString()
    assert Layouts(report_order=True).classify("GC", 12638, body) == "field_order"
    assert only_field_order_changed(body, canonical)
    assert not only_field_order_changed(body, cls(f1=[2, 1], f2=[7, 8]).SerializeToString())
    assert not only_field_order_changed(body, cls(f1=[1], f2=[7, 8]).SerializeToString())
    assert not only_field_order_changed(canonical, canonical)
    duplicate = command_type(11332)(f1=53).SerializeToString() * 2
    assert Layouts(report_order=True).classify("GC", 11332, duplicate) == "normalised"


def test_extra_requests_match_named_sources_and_preserve_explicit_zeroes():
    """Check all additional client models and their source tests without starting a server."""
    assert not INBOUND_CASES.keys() & (PROFILES.keys() | OUTBOUND_CASES.keys())
    models = {}
    for source in INBOUND_CASES:
        module, function = source.split("::")
        test = Path(__file__).parents[1] / "game" / f"{module}.py"
        assert f"def {function}(" in test.read_text(encoding="utf-8-sig"), source
        for number, message in expected_requests(source).items():
            assert number not in models
            assert request(number, message.SerializeToString(), strict=True) == message
            models[number] = message
    assert set(models) == {10053, 10120, 10404, 10589, 11689, 12172, 12445, 12535}
    assert models[12445].HasField("f3") and models[12445].HasField("f5")


@pytest.mark.parametrize(
    "number,body,reason",
    [
        (12933, example_body(12933, "second_door_packed"), "packed"),
        (12933, example_body(12933, "first_door_reordered"), "field_order"),
        (12933, example_body(12933, "multiple_door_choices"), "other_normalisation"),
        (10361, integer(1, 0) * 2, "last_selector"),
        (11600, integer(1, 0) * 2, "last_selector"),
        (12802, integer(1, 16) + integer(2, 1) + integer(1, 120) + integer(2, 0), "last_selector"),
        (12802, integer(1, 120) + integer(2, 1) + integer(1, 16) + integer(2, 0), "last_selector"),
        (12802, integer(1, 120) + integer(1, 120), "duplicate"),
        (10361, integer(1, 0) * 3, "duplicate"),
        (12453, command_type(12453)(f2=True).SerializeToString() * 2, "duplicate"),
        (12453, integer(2, 2), "invalid_bool"),
        (12453, command_type(12453)(f2=True).SerializeToString()[:-1], "decode_error"),
        (
            10051,
            command_type(10051)(f2=0).SerializeToString() + command_type(10051)(f1=12).SerializeToString(),
            "unexpected_order",
        ),
    ],
)
def test_request_variations_distinguish_rejected_inputs(number, body, reason):
    """Distinguish validated equivalent encodings from deliberate rejection inputs.

    Args:
        number: Local command number.
        body: Synthetic request before normalization.
        reason: Expected review classification.
    """
    result = Layouts(report_order=True).classify("CG", number, body)
    assert variation(number, body, result) == reason


def test_request_audit_checks_source_and_number():
    """Reject changed send sites, hidden errors and missing request routes."""
    reviewed = {"source": {"12933:packed": 1}}
    rows = {12933: {"route": True, "direction": "CG"}}
    report = {
        "passed": 1,
        "excluded": 0,
        "exit_status": 0,
        "observations": {"CG:12933": {"exact": 1, "normalised": 1}, "CG:10922": {"exact": 1}},
        "request_variations": {"source": {"12933:packed": 1}},
    }
    assert validate_requests(rows, report, reviewed)["variations"] == {"packed": 1}
    with pytest.raises(ValueError, match="Review changed"):
        validate_requests(rows, report | {"request_variations": {"other": {"12933:packed": 1}}}, reviewed)
    with pytest.raises(ValueError, match="Missing requests"):
        validate_requests(rows | {10053: {"route": True, "direction": "CG"}}, report, reviewed)
    report["observations"]["CG:12933"]["normalised"] += 1
    with pytest.raises(ValueError, match="totals"):
        validate_requests(rows, report, reviewed)

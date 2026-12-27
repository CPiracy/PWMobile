"""Check reproducibility and numeric identity of the packaged Global codec."""

import json
from collections import Counter, defaultdict
from importlib.resources import files
from pathlib import Path

import pytest
from google.protobuf import descriptor_pb2
from protocol.audit_boundaries import audit, compare_package
from protocol.compile_catalog import compile_catalog, render_catalog
from protocol.coverage_report import observed_fields
from protocol.examples import PACKETS, example_body
from protocol.observe_global import Layouts

from pwm.game import global_missions as missions
from pwm.game import global_shop as shop
from pwm.game.global_pneuma import requested_star_up
from pwm.protocol.catalog import COMMANDS, command_type, request, response
from pwm.protocol.integrity import field_occurrences
from pwm.protocol.messages import message_type, varint_request


def test_rebuild_package(tmp_path):
    """Rebuild the packaged descriptors byte for byte from the numeric source.

    Args:
        tmp_path: Isolated destination for the regenerated descriptor set.
    """
    source = Path(__file__).resolve().parents[3] / "experiments/protocol/catalog.proto"
    output = tmp_path / "catalog.pb"
    compile_catalog(source, output)
    assert output.read_bytes() == files("pwm.protocol").joinpath("catalog.pb").read_bytes()
    [file] = descriptor_pb2.FileDescriptorSet.FromString(output.read_bytes()).file
    assert len(file.message_type) == 3484
    assert sum(len(message.field) for message in file.message_type) == 14807
    assert set(COMMANDS) == set(range(10001, 13083))


def test_all_packaged_fields_match_wire_boundaries_and_fixtures():
    """Compare every named Global 17990 model except the local-only login projection.

    The five extra actions have typed tests outside the shared payload corpus.
    Record their command IDs independently so a change of route cannot silently
    redirect a model to another message with the same shape.
    """
    data = files("pwm.protocol").joinpath("catalog.pb").read_bytes()
    [schema] = descriptor_pb2.FileDescriptorSet.FromString(data).file
    commands = {str(number): definition.full_name for number, definition in COMMANDS.items()}
    report = audit(schema, commands)
    assert report["field_vectors"] == 75282
    assert report["packed_inputs"] == 1840
    extra = {
        str(missions.MISSION_SPECIAL_OPERATE): {"message": "MissionSpecialOperate"},
        str(missions.MISSION_PARAM): {"message": "MissionParam"},
        str(shop.SHOP_SELL): {"message": "StaticShopSell"},
        str(shop.SHOP_BUYBACK): {"message": "StaticShopBuyback"},
        str(shop.EXCHANGE_BUY): {"message": "ExchangeBuy"},
    }
    assert {COMMANDS[int(k)].name: v["message"] for k, v in extra.items()} == {
        "CG_11385": "MissionSpecialOperate",
        "GC_11525": "MissionParam",
        "CG_11596": "StaticShopSell",
        "CG_12393": "StaticShopBuyback",
        "CG_10668": "ExchangeBuy",
    }
    assert PACKETS["12445"]["message"] == "PneumaOperation"
    comparison = compare_package(schema, commands, PACKETS | extra, message_type)
    assert comparison["fixture_commands"] == 114
    assert comparison["type_pairs"] == 147
    assert comparison["compared"] == 984
    assert comparison["differences"] == []
    assert comparison["required_differences"] == [
        f"pwmobile.global17990.PneumaOperation.{field}" for field in ("card_id", "operation", "param0", "param1")
    ]
    assert comparison["absent_from_package"] == 0
    assert [f.number for f in message_type("PneumaOperation").DESCRIPTOR.fields if f.is_required] == [1, 2, 3, 4]
    assert not any(f.is_required for f in COMMANDS[12445].fields)


@pytest.mark.parametrize(
    "packet",
    [
        pytest.param(example_body(12445, "snowfox_star_up"), id="snowfox"),
        pytest.param(command_type(12445)(f1=3, f2=4, f3=0, f4=-1, f5=0).SerializeToString(), id="firephoenix"),
    ],
)
@pytest.mark.parametrize("omitted", [None, 1, 2, 3, 4, 5])
def test_star_up_distinguishes_wire_presence_from_action_requirements(packet, omitted):
    """Check independent decoding, named initialization and ordinary star-up rules.

    Args:
        packet: Complete request with explicit zeroes for one of two cards.
        omitted: Tag removed from the request, or None for the full input.
    """
    numeric = command_type(12445).FromString(packet)
    if omitted is not None:
        numeric.ClearField(f"f{omitted}")
    payload = numeric.SerializeToString()
    assert request(12445, payload, strict=True) == numeric

    named = message_type("PneumaOperation")
    model = named.FromString(payload)
    assert [(f.number, v) for f, v in model.ListFields()] == [(f.number, v) for f, v in numeric.ListFields()]
    assert model.SerializePartialToString() == payload
    assert model.IsInitialized() == (omitted in (None, 5))
    assert (varint_request(named, payload) is not None) == model.IsInitialized()
    assert requested_star_up(payload) == (numeric.f2 if omitted is None else None)


def _fixture_models():
    """Associate each example with its declared direction and numeric model.

    Yields:
        The fixture key, original bytes, parsed numeric model and canonical
        bytes built from the independently named fields.
    """
    directions = {"client_to_server": "CG", "server_to_client": "GC"}
    for number, packet in PACKETS.items():
        direction = directions[packet["direction"]]
        named = message_type(packet["message"])
        numeric = command_type(int(number))
        assert named.DESCRIPTOR.file.package == "pwmobile.global17990"
        assert numeric.DESCRIPTOR.name == f"{direction}_{number}"
        for case, values in packet["cases"].items():
            key = number, case
            body = example_body(number, case)
            model = numeric.FromString(body)
            expected = named(**values["fields"]).SerializeToString(deterministic=True)
            assert model.SerializeToString(deterministic=True) == expected, key
            yield key, body, model, expected


def test_observed_fixture_fields_have_named_sources():
    """Count explicitly present fields once per example, including nested fields and zeroes."""
    source = Path(__file__).resolve().parents[3] / "experiments/protocol/global_17990_reviews.json"
    reviews = json.loads(source.read_text(encoding="utf-8"))
    linked = {(n, case) for n, row in reviews.items() for case in row.get("client_observations", {})}
    evidence = defaultdict(set)
    sources = set()
    for key, _, model, _ in _fixture_models():
        sources.add(key)
        for field in observed_fields(model):
            evidence[field].add(key)
    assert len(sources) == 247
    assert linked <= sources
    assert ("12933", "challenge") in evidence["pwm.wire.CG_12933.f1"]
    assert len(evidence) == 405
    assert sum(map(len, evidence.values())) == 990
    assert (
        evidence["pwm.wire.CG_12445.f3"]
        == evidence["pwm.wire.CG_12445.f5"]
        == {
            ("12445", "snowfox_star_up"),
            ("12445", "equip_pneuma"),
            ("12445", "unequip_pneuma"),
            ("12445", "unequip_pneuma_by_slot"),
        }
    )
    assert evidence["pwm.wire.GC_11109.f2"] == evidence["pwm.wire.GC_11109.f4"] == {("11109", "snowfox_assigned")}
    active = ("10769", "snowfox_euphoria_active")
    assert evidence["pwm.wire.GC_10769.f1"] == evidence["pwm.wire.GC_10769.f2"] == {active}
    assert evidence["pwm.wire.GC_10769.f3"] == {active, ("10769", "formation_without_combinations")}
    assert ("12933", "challenge") not in evidence["pwm.wire.CG_12933.f2"]
    assert (len(linked), len({n for n, _ in linked})) == (36, 27)
    assert sum(bool(sources & linked) for sources in evidence.values()) == 47


def test_classify_every_fixture_wire_change():
    """Separate field reordering from changes in repeated field encoding.

    A packed list of two one-byte indices has the same size as its unpacked form.
    Inspect its wire kind even when serialization preserves the payload size.
    """
    layouts = Layouts(report_order=True)
    outcomes = Counter()
    reordered, packed = set(), set()
    for key, body, model, expected in _fixture_models():
        number, case = key
        direction = model.DESCRIPTOR.name[:2]
        kind = layouts.classify(direction, int(number), body)
        outcomes[kind] += 1
        if kind == "field_order":
            reordered.add(key)
        elif kind == "normalised":
            assert number == "12933"
            assert [(tag, wire) for tag, wire, _ in field_occurrences(body) if tag == 2] == [(2, 2)]
            assert [wire for tag, wire, _ in field_occurrences(expected) if tag == 2] == [0] * len(model.f2)
            packed.add((case, tuple(model.f2), len(body), len(expected)))
    assert outcomes == {"exact": 236, "field_order": 8, "normalised": 3}
    assert reordered == {
        ("10005", "created"),
        ("10137", "reverse_decline"),
        ("10426", "reverse"),
        ("12500", "world_buyout_explicit_activity"),
        ("12500", "world_buyout_other_activity"),
        ("12510", "waypost"),
        ("12867", "two_completed_sales"),
        ("12933", "first_door_reordered"),
    }
    assert packed == {
        ("second_door_packed", (1,), 5, 4),
        ("second_door_packed_reordered", (1,), 5, 4),
        ("multiple_door_choices", (0, 1), 6, 6),
    }


def test_numeric_source_drops_names_and_unreferenced_constants():
    """Keep nested type references and signed enum values while removing the original identifiers."""
    schema = descriptor_pb2.FileDescriptorProto(package="sample")
    message = schema.message_type.add(name="CG_Action")
    message.field.add(name="private", number=3, type=11, type_name=".sample.Hidden", label=3)
    nested = schema.message_type.add(name="Hidden")
    state = nested.enum_type.add(name="Action")
    state.value.add(name="PRIVATE", number=-1)
    state.value.add(name="OTHER", number=2)
    nested.field.add(name="details", number=1, type=14, label=1, type_name=".sample.Hidden.Action")
    output = render_catalog(schema, {"10": "sample.CG_Action"})
    assert "message CG_10" in output and "repeated Aux_1 f3 = 3;" in output
    assert " = -1;" in output and " = 2;" in output
    assert all(name not in output for name in ("sample", "Action", "private", "Hidden", "details", "PRIVATE", "OTHER"))


@pytest.mark.parametrize("number", PACKETS, ids=str)
def test_all_local_examples_use_typed_commands(number):
    """Verify the declared direction and typed round trip for every stored example of one command.

    Args:
        number: Command ID as stored in the local fixture index.
    """
    packet = PACKETS[number]
    number = int(number)
    cls = command_type(number)
    for case in packet["cases"]:
        body = example_body(number, case)
        if packet["direction"] == "client_to_server":
            parsed = request(number, body)
            assert type(parsed) is cls
        else:
            parsed = cls.FromString(body)
            assert cls.FromString(response(number, parsed)) == parsed


def test_direction_and_nested_unknown_fields():
    """Reject wrong-direction frames and strict unknown fields even inside nested messages."""
    assert request(10486, b"") is None
    assert request(0, b"") is None
    assert request(10371, b"\x32\x00") is not None
    assert request(10371, b"\x32\x03\xf8\x07\x01", strict=True) is None
    assert request(11257, b"\x08") is None
    assert request(11257, b"\x10\x01", strict=True) is None
    with pytest.raises(ValueError):
        response(10486, command_type(12599)())
    with pytest.raises(ValueError):
        response(11257, command_type(11257)())


@pytest.mark.parametrize(("number", "body"), [(11257, b"\x08\x01\x10\x03"), (10371, b"\x32\x03\xf8\x07\x01")])
def test_optional_unknown_extensions_round_trip(number, body):
    """Retain optional extensions by default and reject the same input under strict validation.

    Args:
        number: Command whose schema lacks the extension.
        body: Request with an unknown top-level or nested field.
    """
    assert request(number, body).SerializeToString() == body
    assert request(number, body, strict=True) is None

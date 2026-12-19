"""Audit protobuf layouts at the synthetic Global client's payload boundary."""

import argparse
import json
from collections import Counter, defaultdict
from functools import wraps
from operator import itemgetter
from pathlib import Path
from unittest.mock import patch

import pytest
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError

FIXTURE_SOURCES = {
    "test_authored_guild_alliance::test_authority_view_keeps_its_roster_when_alliance_is_enabled": "guild",
    "test_global_game::test_native_member_authority": "guild",
    "test_global_game::test_map_lab_loads_a_profile_and_transfers_the_owned_role": "controls",
    "test_global_game::test_map_lab_places_points_on_the_ready_scene_surface": "controls",
    "test_cuju_board::test_copy_and_cuju_results_are_ordered_with_a_concurrent_scene_transfer": "controls",
}


def only_field_order_changed(original, encoded):
    """Match complete occurrences, preserving the order of every repeated field."""
    from pwm.protocol.integrity import field_occurrences

    try:
        actual = list(field_occurrences(original))
        expected = list(field_occurrences(encoded))
    except ValueError:
        return False
    return actual != expected and sorted(actual, key=itemgetter(0)) == sorted(expected, key=itemgetter(0))


class Layouts:
    """Load the server catalog or a caller-supplied descriptor set for offline observations."""

    def __init__(self, schema_dir=None, *, report_order=False):
        """Resolve command IDs to message classes for a single observation run.

        Args:
            schema_dir: Directory with the descriptor set and command map.
                Omit it to use the installed numeric catalog.
            report_order: Separate inter-tag reordering from other wire changes.
        """
        self.report_order = report_order
        self.numeric = schema_dir is None
        if self.numeric:
            from pwm.protocol.catalog import COMMANDS, command_type

            self.types = {number: command_type(number) for number in COMMANDS}
            return
        pool = descriptor_pool.DescriptorPool()
        descriptor = (schema_dir / "global17990.proto.pb").read_bytes()
        for file in descriptor_pb2.FileDescriptorSet.FromString(descriptor).file:
            pool.Add(file)
        ids = json.loads((schema_dir / "global17990.json").read_text(encoding="utf-8"))
        self.types = {
            int(number): message_factory.GetMessageClass(pool.FindMessageTypeByName(name))
            for number, name in ids.items()
        }

    def classify(self, direction, number, body, *, paths=None):
        """Classify a message and optionally retain paths in stable non-login bodies.

        Args:
            direction: Client request or server response prefix.
            number: Command identifier from the transport.
            body: Protobuf bytes without framing.
            paths: Optional set of triples containing direction, command and tag path.

        Returns:
            Wire classification without message contents.
        """
        cls = self.types.get(number)
        if cls is None:
            return "unmapped"
        if not cls.DESCRIPTOR.name.startswith(direction + "_"):
            return "wrong_direction"
        try:
            instance = cls.FromString(body)
            if not instance.IsInitialized():
                return "missing_required"
            encoded = instance.SerializeToString()
            instance.DiscardUnknownFields()
            if encoded != instance.SerializeToString():
                return "unknown_fields"
            if cls.FromString(encoded) != instance:
                return "unstable"
            if body == encoded:
                result = "exact"
            elif self.report_order and only_field_order_changed(body, encoded):
                result = "field_order"
            else:
                return "normalised"
            if paths is not None and number != 10002:
                from protocol.examples import fingerprint

                paths.update((direction, number, path) for path in fingerprint(instance))
            return result
        except (DecodeError, UnicodeError, ValueError):
            return "decode_error"


def check_local_cases(layouts):
    """Check synthetic fixture values against a numeric or named descriptor set.

    Args:
        layouts: Catalog of generated message classes to exercise.

    Returns:
        Sorted command numbers that passed both value and wire checks.

    Raises:
        ValueError: A local example disagrees with the declared fields or encoding.
    """
    from pwm.protocol.global_wire import blob, integer, real

    def key(tag, name):
        """Select the field spelling used by this catalog.

        Args:
            tag: Expected wire field number.
            name: Expected name in an external descriptor.

        Returns:
            The constructor keyword for the same field in the selected model.
        """
        return f"f{tag}" if layouts.numeric else name

    role = 2
    scene = 147
    examples = {
        12878: (
            integer(1, 1) + integer(2, 0) + integer(3, 3) + integer(4, 23),
            {key(1, "currencyType"): 1, key(2, "exchangeCurrencyType"): 0, key(3, "amount"): 3, key(4, "index"): 23},
        ),
        11952: (integer(1, 1) + integer(2, 23), {key(1, "isSuccess"): True, key(2, "index"): 23}),
        12433: (integer(1, role) + integer(2, 1), {key(1, "guid"): role, key(2, "realAddFrienType"): 1}),
        11407: (integer(1, role), {key(1, "guid"): role}),
        12640: (integer(1, 0), {key(1, "HasFreeSettle"): False}),
        11795: (b"", {}),
        12766: (integer(1, 0) * 12, {key(1, "homeNum"): [0] * 12}),
        11162: (integer(1, 11), {key(1, "RegionIndex"): 11}),
        11847: (
            integer(1, 11) + integer(2, 0) + blob(3, b"") + integer(4, 0) + integer(5, 0) + blob(6, b""),
            {
                key(1, "RegionIndex"): 11,
                key(2, "HordeIndex"): [0],
                key(3, "HordeName"): [""],
                key(4, "BoomVal"): [0],
                key(5, "DailyBoomVal"): [0],
                key(6, "LeaderName"): [""],
            },
        ),
        10051: (integer(1, 11) + integer(2, 0), {key(1, "RegionIndex"): 11, key(2, "HordeIndex"): 0}),
        11251: (
            integer(1, 11) + integer(2, 0) + integer(6, 2**64 - 1),
            {key(1, "RegionIndex"): 11, key(2, "HordeIndex"): 0, key(6, "LeaderGuid"): 2**64 - 1},
        ),
        11271: (integer(1, role), {key(1, "roleguid"): role}),
        12354: (integer(1, 0) + integer(2, role), {key(1, "result"): 0, key(2, "playerGuid"): role}),
        12035: (integer(587, 0), {key(587, "OpenZhibo"): False}),
        10954: (
            integer(1, scene) + integer(2, 37) + integer(5, role) + real(6, 48.0) + real(7, 0.0) + real(8, 64.0),
            {
                key(1, "sceneclass"): scene,
                key(2, "sceneinst"): 37,
                key(5, "mainplayerserverid"): role,
                key(6, "posX"): 48.0,
                key(7, "posY"): 0.0,
                key(8, "posZ"): 64.0,
            },
        ),
        12507: (
            blob(1, integer(11, 1)) + integer(3, scene) + integer(4, role) + integer(21, 2**64 - 1),
            {
                key(1, "charBaseAttr"): {key(11, "curLevel"): 1},
                key(3, "sceneClass"): scene,
                key(4, "guid"): role,
                key(21, "TransforId"): -1,
            },
        ),
        10276: (integer(1, 1), {key(1, "isOK"): 1}),
    }
    for number, (body, fields) in examples.items():
        cls = layouts.types[number]
        expected = cls(**fields)
        if cls.FromString(body) != expected or expected.SerializeToString() != body:
            raise ValueError(f"{number}: local example does not round trip")
    return sorted(examples)


def pytest_addoption(parser):
    """Use the installed catalog by default and require an explicit output location."""
    parser.addoption(
        "--global-schemas", type=Path, help="Override the installed numeric catalog with reviewed local schemas"
    )
    parser.addoption("--global-audit", type=Path, required=True)
    parser.addoption(
        "--global-split-fixtures", action="store_true", help="Report guild, map and staged Cuju tests separately"
    )
    parser.addoption("--global-fields", action="store_true", help="Include numeric field paths for stable messages")
    parser.addoption(
        "--global-report-order", action="store_true", help="Separate wire field order from other normalisations"
    )


def pytest_configure(config):
    """Keep the per-test results separate until each outcome is known."""
    if getattr(config.option, "numprocesses", None):
        raise pytest.UsageError("Run the observation in a single pytest process")
    config.global_layouts = Layouts(
        config.getoption("--global-schemas"), report_order=config.getoption("--global-report-order")
    )
    config.global_counts = defaultdict(Counter)
    config.global_fields = defaultdict(set) if config.getoption("--global-fields") else None
    config.global_passed = set()
    config.global_failed = set()
    config.global_fixtures = defaultdict(set)


def pytest_collection_finish(session):
    """Select whole fixture scenarios so shared command numbers retain their source.

    Args:
        session: Local test collection after all filters.

    Raises:
        pytest.UsageError: A designated fixture is missing from a split run.
    """
    if not session.config.getoption("--global-split-fixtures"):
        return
    from protocol.verify_profiles import source

    missing = set(FIXTURE_SOURCES)
    for item in session.items:
        case = source(item)
        if case in FIXTURE_SOURCES:
            session.config.global_fixtures[FIXTURE_SOURCES[case]].add(item.nodeid)
            missing.discard(case)
    if missing:
        raise pytest.UsageError(f"Missing fixture scenarios: {sorted(missing)}")


@pytest.fixture(autouse=True)
def observe_client(request):
    """Inspect only the test client at its public send and receive boundaries.

    Args:
        request: Current local test and plugin options.

    Yields:
        Control to the test with observation active.
    """
    from test_global_game import Client

    layouts = request.config.global_layouts
    counts = request.config.global_counts[request.node.nodeid]
    fields = request.config.global_fields
    paths = fields[request.node.nodeid] if fields is not None else None
    inbound = request.config.getoption("--global-inbound", default=False)
    if inbound:
        from protocol.inbound_cases import variation
        from protocol.verify_profiles import source

        case = source(request.node)
    send, receive = Client.send, Client.receive

    @wraps(send)
    def observed_send(client, message, body=b""):
        """Classify an outgoing synthetic request without storing its data.

        Args:
            client: Local client instance.
            message: Command number.
            body: Protobuf payload before framing.
        """
        send(client, message, body)
        result = layouts.classify("CG", message, body, paths=paths)
        counts["CG", message, result] += 1
        from pwm.protocol.global_wire import is_crypto_packet

        if inbound and is_crypto_packet(message) and result != "exact":
            counts[case, message, variation(message, body, result)] += 1

    @wraps(receive)
    def observed_receive(client):
        """Classify a complete reply after the test client reads it.

        Args:
            client: Local client instance.

        Returns:
            The decoded frame, or None on an orderly shutdown.
        """
        frame = receive(client)
        if frame is not None:
            number, body = frame
            counts["GC", number, layouts.classify("GC", number, body, paths=paths)] += 1
        return frame

    with patch.object(Client, "send", observed_send), patch.object(Client, "receive", observed_receive):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Exclude failures, skips and failed teardowns from the aggregate."""
    report = (yield).get_result()
    if not report.passed:
        item.config.global_failed.add(item.nodeid)
    elif report.when == "teardown":
        item.config.global_passed.add(item.nodeid)


def observations(config, nodes, exitstatus):
    """Collect wire counts and paths for a group without exporting test names.

    Args:
        config: Observer data from the local clients.
        nodes: Test IDs selected for this group.
        exitstatus: Pytest result code for the entire run.

    Returns:
        Counts by direction and number, plus requested field paths and variations.
    """
    passed = nodes - config.global_failed
    rows = defaultdict(Counter)
    variations = defaultdict(Counter)
    for node in passed:
        for (direction, number, result), count in config.global_counts[node].items():
            if direction in {"CG", "GC"}:
                rows[f"{direction}:{number}"][result] += count
            else:
                variations[direction][f"{number}:{result}"] += count
    output = {
        "passed": len(passed),
        "excluded": len(nodes & config.global_failed),
        "exit_status": int(exitstatus),
        "observations": rows,
    }
    if config.getoption("--global-inbound", default=False):
        output["request_variations"] = variations
    if config.getoption("--global-fields", default=False):
        paths = defaultdict(set)
        for node in passed:
            for direction, number, path in config.global_fields[node]:
                paths[f"{direction}:{number}"].add(path)
        output["field_paths"] = {key: sorted(tags) for key, tags in paths.items()}
    return output


def pytest_sessionfinish(session, exitstatus):
    """Write the selected observation groups as a single numerical report.

    Args:
        session: Finished local observation session.
        exitstatus: Pytest result code for the entire run.
    """
    config = session.config
    groups = config.global_fixtures
    nodes = config.global_passed | config.global_failed
    output = observations(config, nodes.difference(*groups.values()), exitstatus)
    if groups:
        output["fixtures"] = {name: observations(config, nodes & group, exitstatus) for name, group in groups.items()}
    config.getoption("--global-audit").write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--global-schemas", type=Path, help="Override the installed numeric catalog")
    print(check_local_cases(Layouts(parser.parse_args().global_schemas)))

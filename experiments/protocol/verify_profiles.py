"""Opt-in pytest plugin to verify selected request profiles with the local TCP client."""

from functools import wraps
from pathlib import Path
from unittest.mock import patch

import pytest
from protocol.examples import PROFILES
from protocol.inbound_cases import INBOUND_CASES, expected_requests
from protocol.outbound_cases import OUTBOUND_CASES
from protocol.route_effects import FOLLOW_UP, PEER, REFUSALS, REPLIES, SCENARIO_REPLIES, SCENE_MARKERS, STATE

from pwm.protocol.catalog import command_type
from pwm.protocol.catalog import request as decode


def source(item):
    """Use only the checked-in module and function name, never parameter values."""
    return f"{Path(item.path).stem}::{item.originalname or item.name}"


def pytest_addoption(parser):
    """Register opt-in scenario groups.

    Args:
        parser: Pytest command line parser.
    """
    parser.addoption(
        "--global-inbound", action="store_true", help="Include all dispatch routes and audit request variations"
    )
    parser.addoption(
        "--global-outbound", action="store_true", help="Include server response tests beyond the request profiles"
    )


def pytest_collection_modifyitems(config, items):
    """Run only the referenced local tests and reject a partial selection.

    Args:
        config: Pytest options for the local scenario groups.
        items: Collected tests to filter in place.

    Raises:
        pytest.UsageError: A requested source or the request observer is absent.
    """
    sources = set(PROFILES)
    if config.getoption("--global-outbound"):
        sources.update(OUTBOUND_CASES)
    if config.getoption("--global-inbound"):
        if not config.getoption("--global-report-order", default=False):
            raise pytest.UsageError("Use -p protocol.observe_global --global-report-order to audit requests")
        sources.update(OUTBOUND_CASES)
        sources.update(INBOUND_CASES)
    selected = []
    others = []
    for item in items:
        (selected if source(item) in sources else others).append(item)
    missing = sources - {source(item) for item in selected}
    if missing:
        raise pytest.UsageError(f"Missing profile sources: {sorted(missing)}")
    config.hook.pytest_deselected(items=others)
    items[:] = selected


def fingerprint(message):
    """Compare field paths without retaining identifiers, text or repeated values."""
    paths = set()
    for field, value in message.ListFields():
        paths.add((field.number,))
        if field.message_type is not None:
            for child in value if field.is_repeated else (value,):
                paths.update((field.number, *path) for path in fingerprint(child))
    return paths


def observe_state(monkeypatch, pending):
    """Check observable results for two commands without a direct GC response."""
    from pwm.game import global_game, local_partners

    if 11214 in pending:
        record = global_game.record
        active = []

        @wraps(record)
        def journal(event, **fields):
            """Track activation followed by deactivation for the first role.

            Args:
                event: Journal event name.
                **fields: Event attributes forwarded to the real recorder.

            Returns:
                The recorder's original result.
            """
            if event == "game_auto_probe_state" and fields["role_id"] == 1:
                active.append(fields["active"])
                if active == [True, False]:
                    pending.discard(11214)
            return record(event, **fields)

        monkeypatch.setattr(global_game, "record", journal)

    if 11911 in pending:
        appointment = local_partners.appointment

        @wraps(appointment)
        def calendar(database, character_id, now, slot, body=None):
            """Confirm the saved reservation interval on a subsequent read.

            Args:
                database: Scenario database.
                character_id: Role whose reservation is being checked.
                now: Current time on the test clock.
                slot: Requested appointment slot.
                body: Booking input, or None for a read.

            Returns:
                The original appointment result.
            """
            result = appointment(database, character_id, now, slot, body)
            if (
                body is None
                and result
                and result["reservation_id"] == 1
                and (result["starts_at"], result["ends_at"]) == (1010, 1020)
            ):
                pending.discard(11911)
            return result

        monkeypatch.setattr(local_partners, "appointment", calendar)


@pytest.fixture(autouse=True)
def verify_profile(request, monkeypatch):
    """Check declared field paths and explicit response conditions for the same test.

    Args:
        request: Current local test and its selected scenario.
        monkeypatch: Temporary instrumentation for effects without a direct reply.

    Yields:
        Control to the scenario while request and reply checks are active.
    """
    from test_global_game import Client

    case = source(request.node)
    additional = OUTBOUND_CASES.get(case, {})
    expected = expected_requests(case)
    profiles = {
        int(key): fingerprint(command_type(int(key))(**fields)) for key, fields in PROFILES.get(case, {}).items()
    }
    shapes = set(profiles)
    checks = REPLIES | REFUSALS
    pending = (checks.keys() | STATE.keys()) & shapes
    if pending & STATE.keys():
        observe_state(monkeypatch, pending)
    scenario = {gc for gc, (anchor, _) in (SCENARIO_REPLIES | SCENE_MARKERS).items() if anchor in profiles}
    scenario.update(additional)
    marked = {}
    active = set()
    send, receive = Client.send, Client.receive

    @wraps(send)
    def checked(client, number, body=b""):
        """Send a request and track complete models or field paths for this scenario.

        Args:
            client: Local test client.
            number: Command ID.
            body: Unframed synthetic request.
        """
        send(client, number, body)
        if number in expected and decode(number, body, strict=True) == expected[number]:
            del expected[number]
        if number in (1, 2):
            return
        for origin, previous in tuple(active):
            if client is origin and FOLLOW_UP.get(previous) != number:
                active.remove((origin, previous))
        if number == 10002 or number not in profiles:
            return
        model = decode(number, body, strict=True)
        if model is not None and fingerprint(model) == profiles[number]:
            shapes.discard(number)
            if number in pending and number in checks:
                active.add((client, number))

    @wraps(receive)
    def observe(client):
        """Check reply predicates before passing the original frame to the test.

        An empty scene marker needs the next assignment from the same
        client. A peer notification can instead complete another client's
        pending request.

        Args:
            client: Local client reading the response.

        Returns:
            The original frame or None when no frame was received.
        """
        frame = receive(client)
        if frame is not None:
            reply_id, payload = frame
            if reply_id in scenario:
                if reply_id in SCENE_MARKERS:
                    if not payload:
                        marked[client] = reply_id
                else:
                    predicate = additional.get(reply_id) or SCENARIO_REPLIES[reply_id][1]
                    if predicate(command_type(reply_id).FromString(payload)):
                        scenario.remove(reply_id)
            if reply_id == 10954 and client in marked:
                marker = marked.pop(client)
                if command_type(10954).FromString(payload).f1 == SCENE_MARKERS[marker][1]:
                    scenario.discard(marker)
            for origin, number in active:
                if number not in pending or (origin is not client) != (number in PEER):
                    continue
                reply, check = checks[number]
                if frame[0] == reply and check(command_type(reply).FromString(frame[1])):
                    pending.remove(number)
        return frame

    with patch.object(Client, "send", checked), patch.object(Client, "receive", observe):
        yield
    assert not expected, f"Missing complete request models: {sorted(expected)}"
    assert not shapes, f"Missing request profiles: {sorted(shapes)}"
    assert not scenario, f"Missing scenario replies: {sorted(scenario)}"
    assert not pending, f"Missing effect checkpoints: {sorted(pending)}"

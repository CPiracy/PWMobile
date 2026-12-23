"""Exercise an authored intercity exchange service on two synthetic public maps."""

import struct
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from test_city_mission_portal import prepare_handler, walk
from test_compile_quest_trade_plan import compile_plan
from test_compile_quest_trade_plan import inputs as inputs
from test_mission_trade import ACCOUNT, STATS, status

from pwm.api.local_world import LocalWorldServer
from pwm.config.mission_trade_cycle import TradeCycle
from pwm.db import party
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, add_items, consume_item_stack
from pwm.game.mission_trade import TradeOffice
from pwm.game.mission_trade_travel import depart
from pwm.game.navigation import PoleGrid

SOURCE, DESTINATION = 6, 7
ROUTES = frozenset({(SOURCE, DESTINATION), (DESTINATION, SOURCE)})
POINTS = [(i + 1.25, 2.5 if i % 2 == 0 else 4.0, 0.25) for i in range(10)]
SPAWNS = {SOURCE: (0.25, 2.5, 0.25), DESTINATION: (0.25, 4.0, 0.25)}
ROOT = 31


@pytest.fixture
def cycle(inputs):
    """Compile the neutral four-rotation cycle with alternating public cities."""
    for variant in inputs[1].values():
        variant["activity"]["minimum_level"] = 1
        for step in variant["steps"]:
            for name in ("giver", "recipient"):
                contact = step[name]
                index = contact["npc_id"] - 500
                contact.update(scene_id=SOURCE + index % 2, position=list(POINTS[index]), radius=0.25)
    plan = compile_plan(inputs)
    return TradeCycle.model_validate(plan.model_dump(include=set(TradeCycle.model_fields)))


@contextmanager
def serve(path, cycle, *, recipient_spawn=False, source_lines=0, wet_destination=False, ready_check=False):
    """Open or restart an isolated trade world with two grounded public cities.

    Args:
        path: Persistent database for the trade attempt.
        cycle: Synthetic exchange contract.
        recipient_spawn: Whether the destination spawn overlaps the first recipient.
        source_lines: Number of additional public lines in the source city.
        wet_destination: Whether one otherwise usable arrival cell is water.
        ready_check: Enable the optional group gateway in the public source city.

    Yields:
        Active trade office with a real persisted inventory.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 12.0, 0.5, 10.0, 24, 1)
    scenes = tuple(
        Scene(
            scene_id,
            POINTS[1] if recipient_spawn and scene_id == DESTINATION else SPAWNS[scene_id],
            ground=PoleGrid(
                header
                + struct.pack("<IBBHH", 0, 1, 0, height, height - 50) * 2
                + (
                    struct.pack("<IBBHH", 0, 0, 1, height, 100)
                    if wet_destination and scene_id == DESTINATION
                    else struct.pack("<IBBHH", 0, 1, 0, height, height - 50)
                )
                + struct.pack("<IBBHH", 0, 1, 0, height, height - 50) * 21
            ),
            require_ground_contact=True,
            allow_pole_swim=wet_destination and scene_id == DESTINATION,
            extra_lines=source_lines if scene_id == SOURCE else 0,
            phoenix_readiness=ready_check and scene_id == SOURCE,
            npcs=tuple(
                SceneNpc(600 + step.giver.npc_id - 500, step.giver.npc_id, tuple(step.giver.position), 1, 1)
                for step in cycle.variants[0].steps
                if step.giver.scene_id == scene_id
            ),
        )
        for scene_id, height in ((SOURCE, 250), (DESTINATION, 400))
    )
    bag = BagProfile(2, {k: BagItem(1, True) for k in range(501, 511)})
    with LocalWorldServer(path, port=0, accounts={ACCOUNT: "x" * 32, "witness": "y" * 32}) as server:
        server.clock = lambda: datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()
        with GlobalGameServer(
            server,
            port=0,
            scene=scenes[0],
            extra_scenes=(scenes[1], Scene(43, (0.25, 2.5, 0.25), exit_to=SOURCE)) if ready_check else (scenes[1],),
            scene_players=ready_check,
            send_mask=b"local",
            bag=bag,
            starting_stats=STATS,
            mail=[],
        ) as game:
            yield TradeOffice(game, cycle)


def connected(office, role):
    """Capture a confirmed handler while using normal server travel and state writes."""
    handler = prepare_handler(office.game.world, office.game, ACCOUNT, role)
    handler.pending_cast = handler.area_attempt = handler.pickup_attempt = handler.copy_victory = None
    handler.scene_player = None
    return handler


def start_trade(office):
    """Walk to the actual giver and issue an exact recorded starting token."""
    game = office.game
    role = game.create_role(ACCOUNT, "Courier", {2: 0, 3: 1}, [])["id"]
    handler = connected(office, role)
    walk(game, handler, POINTS[0])
    assert office.begin(ACCOUNT, role, ROOT, 600)
    return role, handler, status(office, role)


def test_solo_courier_can_leave_and_reenter_a_public_party_gateway(tmp_path, cycle):
    """Keep the group entrance independent of solo transport across the city.

    Args:
        tmp_path: Isolated world database directory.
        cycle: Two-city merchant rotation.
    """
    with serve(tmp_path / "gateway.db", cycle, ready_check=True) as office:
        role, handler, initial = start_trade(office)
        game = office.game
        token = initial[2].token_guid
        try:
            assert game.phoenix_readiness and handler.scene.phoenix_readiness
            with game.world.transaction(write=True) as database:
                team = party.create(database, role, 43)
                party.join(database, role, team, 1)
            assert not depart(office, ACCOUNT, role, ROOT, 600, token, ROUTES)
            assert status(office, role) == initial and handler.scene.class_id == SOURCE
            with game.world.transaction(write=True) as database:
                party.disband(database, team)
            assert depart(office, ACCOUNT, role, ROOT, 600, token, ROUTES)
            assert handler.scene.class_id == DESTINATION and status(office, role) == initial
            handler.scene_acknowledged = True
            walk(game, handler, POINTS[1])
            assert office.report(ACCOUNT, role, ROOT, 601, token)
            paid = status(office, role)
            assert depart(office, ACCOUNT, role, ROOT + 1, 601, paid[2].token_guid, ROUTES)
            assert handler.scene.class_id == SOURCE and status(office, role) == paid
        finally:
            game.connections.remove(handler)


def test_clock_rollback_keeps_the_courier_at_the_giver(tmp_path, cycle):
    """A receipt from the future cannot authorize travel or consume an item.

    Args:
        tmp_path: Isolated test directory.
        cycle: Validated daily rotation.
    """
    with serve(tmp_path / "clock.db", cycle) as office:
        role, handler, initial = start_trade(office)
        game = office.game
        now = game.world.clock()
        try:
            game.world.clock = lambda: now - 86400
            assert not depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
            assert game.role(ACCOUNT, role)["scene_class"] == SOURCE
            assert status(office, role) == initial
            game.world.clock = lambda: now
            assert depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
        finally:
            game.connections.remove(handler)


def test_departure_preserves_token_and_requires_the_later_recipient_walk(tmp_path, cycle):
    """Persist an authorized city assignment without buying, reporting or awarding anything."""
    path = tmp_path / "synthetic.db"
    with serve(path, cycle) as office:
        role, handler, initial = start_trade(office)
        game = office.game
        receipt = initial[2]
        try:
            assert not depart(office, "witness", role, ROOT, 600, receipt.token_guid, ROUTES)
            assert not depart(office, ACCOUNT, role, ROOT + 1, 600, receipt.token_guid, ROUTES)
            assert not depart(office, ACCOUNT, role, ROOT, 601, receipt.token_guid, ROUTES)
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid + 1, ROUTES)
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, frozenset())
            handler.scene_acknowledged = False
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES)
            handler.scene_acknowledged = True
            handler.position = SPAWNS[SOURCE]
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES)
            handler.position = POINTS[0]
            assert status(office, role) == initial
            with ThreadPoolExecutor(2) as pool:
                trips = [
                    pool.submit(depart, office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES) for _ in range(2)
                ]
                assert sorted(trip.result() for trip in trips) == [False, True]
            handler.enter_scene.assert_called_once()
            assert handler.scene.class_id == DESTINATION and handler.position == SPAWNS[DESTINATION]
            assert status(office, role) == initial
            assert game.role(ACCOUNT, role)["experience"] == 0
            assert not office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
        finally:
            game.connections.remove(handler)

    with serve(path, cycle) as office:
        game = office.game
        handler = connected(office, role)
        try:
            assert handler.scene.class_id == DESTINATION
            assert handler.position == SPAWNS[DESTINATION]
            assert status(office, role) == initial
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES)
            assert not office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
            walk(game, handler, POINTS[1])
            assert office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
            assert not office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
            following = status(office, role)
            assert following[2].next_mission_id == ROOT + 1
            assert following[2].token_guid != receipt.token_guid
            assert game.role(ACCOUNT, role)["experience"] == 4
            assert depart(office, ACCOUNT, role, ROOT + 1, 601, following[2].token_guid, ROUTES)
            assert handler.scene.class_id == SOURCE and handler.position == SPAWNS[SOURCE]
            assert status(office, role) == following
        finally:
            game.connections.remove(handler)


@pytest.mark.parametrize(
    "conflict",
    [
        "pending_cast",
        "area_attempt",
        "pickup_attempt",
        "copy_victory",
        "practice_aircraft",
        "airbus_ride",
        "copy_mount",
        "jump_attempt",
        "role_selection_pending",
    ],
)
def test_departure_refuses_a_conflicting_action(tmp_path, cycle, conflict):
    """Reject travel while the role's other authoritative action is pending."""
    with serve(tmp_path / "conflict.db", cycle) as office:
        role, handler, initial = start_trade(office)
        try:
            setattr(handler, conflict, True)
            assert not depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
            assert status(office, role) == initial
            handler.enter_scene.assert_not_called()
        finally:
            office.game.connections.remove(handler)


def test_departure_rejects_replaced_guid_and_rolls_back_a_failed_position(tmp_path, cycle):
    """Do not publish an assignment or alter trade progress after an invalid token or failed write."""
    with serve(tmp_path / "fault.db", cycle) as office:
        role, handler, initial = start_trade(office)
        game = office.game
        try:
            with game.world.transaction(write=True) as database:
                database.connection().exec_driver_sql(
                    "CREATE TRIGGER reject_travel BEFORE UPDATE OF scene_class ON global_roles "
                    "BEGIN SELECT RAISE(ABORT, 'fixture rejected assignment'); END"
                )
            assert not depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
            assert status(office, role) == initial
            assert game.role(ACCOUNT, role)["scene_class"] == SOURCE
            handler.enter_scene.assert_not_called()
            with game.world.transaction(write=True) as database:
                database.connection().exec_driver_sql("DROP TRIGGER reject_travel")
                old = initial[0][0]
                consume_item_stack(database, role, 0, old, 1)
                substitute = add_items(database, role, game.bag, old.item_id, 1, bound=True)[0]
            replacement = status(office, role)
            assert substitute.guid != initial[2].token_guid
            for guid in (substitute.guid, initial[2].token_guid):
                assert not depart(office, ACCOUNT, role, ROOT, 600, guid, ROUTES)
            assert status(office, role) == replacement
            handler.enter_scene.assert_not_called()
        finally:
            game.connections.remove(handler)


def test_departure_refuses_the_spawn_inside_the_recipient_contact(tmp_path, cycle):
    """Require a genuine additional movement after the arrival assignment."""
    with serve(tmp_path / "target.db", cycle, recipient_spawn=True) as office:
        role, handler, initial = start_trade(office)
        try:
            assert not depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
            assert status(office, role) == initial
            handler.enter_scene.assert_not_called()
        finally:
            office.game.connections.remove(handler)


@pytest.fixture
def local_cycle(cycle):
    """Provide the same token circuit with all contacts on one public map."""
    values = cycle.model_dump()
    for variant in values["variants"]:
        for step in variant["steps"]:
            step["route_status"] = "in_scene_unverified"
            for name in ("giver", "recipient"):
                step[name]["scene_id"] = SOURCE
                step[name]["position"][1] = 2.5
    return TradeCycle.model_validate(values)


def test_same_city_requires_explicit_stop_and_preserves_current_line(tmp_path, local_cycle):
    """Reposition within the configured line only to a stop apart from both merchants."""
    with serve(tmp_path / "line.db", local_cycle, source_lines=1) as office:
        role, handler, initial = start_trade(office)
        game = office.game
        try:
            original_assignment = handler.enter_scene

            def assign_line(saved, *, destination, entry_position):
                """Commit the normal public line assignment for the fixture."""
                assert game.persist_scene_entry(ACCOUNT, saved, destination, position=entry_position)
                handler.scene = destination
                handler.position = entry_position
                handler.scene_acknowledged = False

            handler.enter_scene = Mock(side_effect=assign_line)
            line = handler.scene.instance + 1
            assert game.switch_public_line(ACCOUNT, role, line)
            handler.scene_acknowledged = True
            handler.enter_scene = original_assignment
            receipt = initial[2]
            pair = (500, 501)
            stop = (1.75, 2.5, 0.25)
            target = (2.25, 2.5, 0.25)
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES)
            for unsafe in (POINTS[0], target, (1.75, 100, 0.25)):
                assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES, stops={pair: unsafe})
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES, stops={(501, 500): stop})
            handler.enter_scene.assert_not_called()
            destination = handler.scene
            assert depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, frozenset(), stops={pair: stop})
            assert handler.scene is destination and handler.position == stop
            assert game.role(ACCOUNT, role)["scene_instance"] == line
            assert status(office, role) == initial
            handler.scene_acknowledged = True
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, frozenset(), stops={pair: stop})
            assert not office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
            walk(game, handler, target)
            assert office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
        finally:
            game.connections.remove(handler)


@pytest.mark.parametrize("wet", [False, True])
def test_intercity_stop_requires_route_and_dry_ground(tmp_path, cycle, wet):
    """An explicit stop changes only the arrival point and never overrides the route gate."""
    with serve(tmp_path / "stop.db", cycle, wet_destination=wet) as office:
        role, handler, initial = start_trade(office)
        receipt = initial[2]
        stop = (1.25, 4.0, 0.25)
        stops = {(500, 501): stop}
        try:
            assert not depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, frozenset(), stops=stops)
            assert not depart(
                office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES, stops={(500, 501): POINTS[1]}
            )
            assert depart(office, ACCOUNT, role, ROOT, 600, receipt.token_guid, ROUTES, stops=stops) is not wet
            assert status(office, role) == initial
            if wet:
                handler.enter_scene.assert_not_called()
                assert handler.scene.class_id == SOURCE
            else:
                assert handler.position == stop and handler.scene.class_id == DESTINATION
                assert not office.report(ACCOUNT, role, ROOT, 601, receipt.token_guid)
        finally:
            office.game.connections.remove(handler)


def test_committed_assignment_survives_failed_scene_publication(tmp_path, cycle):
    """Keep the saved destination and token if the current connection cannot receive it."""
    path = tmp_path / "publication.db"
    with serve(path, cycle) as office:
        role, handler, initial = start_trade(office)
        try:
            handler.enter_scene.side_effect = OSError("fixture disconnected during assignment")
            assert depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
            assert not handler.scene_acknowledged
            assert status(office, role) == initial
            assert office.game.role(ACCOUNT, role)["scene_class"] == DESTINATION
            assert not office.report(ACCOUNT, role, ROOT, 601, initial[2].token_guid)
        finally:
            office.game.connections.remove(handler)
    with serve(path, cycle) as office:
        handler = connected(office, role)
        try:
            assert handler.scene.class_id == DESTINATION and handler.position == SPAWNS[DESTINATION]
            assert status(office, role) == initial
            walk(office.game, handler, POINTS[1])
            assert office.report(ACCOUNT, role, ROOT, 601, initial[2].token_guid)
        finally:
            office.game.connections.remove(handler)


def test_allowed_pair_cannot_override_the_destination_admission(tmp_path, cycle):
    """Reject an otherwise valid route to a configured protected map."""
    with serve(tmp_path / "protected.db", cycle) as office:
        role, handler, initial = start_trade(office)
        try:
            office.game.restricted_recovery_maps.add(DESTINATION)
            assert not depart(office, ACCOUNT, role, ROOT, 600, initial[2].token_guid, ROUTES)
            assert status(office, role) == initial
            handler.enter_scene.assert_not_called()
        finally:
            office.game.connections.remove(handler)

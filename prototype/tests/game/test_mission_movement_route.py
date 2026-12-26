"""Exercise ordered personal movement routes through the native game listener."""

import os
import struct
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_profile import load_profile, serve_profile
from attach_quest_movement_routes import Pack, movement_rows
from listeners import running_listeners
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.api.local_world import LocalWorldServer
from pwm.config.base import read_profile_document
from pwm.db import missions as mission_store
from pwm.db import roles as role_store
from pwm.game.global_flight import practice_surface
from pwm.game.global_game import LEAVE_COPY_SCENE, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, COMPLETED, MISSION_STATE, TURNED_IN, parse_mission, parse_missions
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

SOURCE, ROOM = 9431, 9432
PRIOR, ENTRY, SECOND, FINAL, REPORT = range(7510, 7515)
SPAWN = (0.25, 2.5, 0.25)
AIRCRAFT = 47101
POINTS = ((1.25, 4.5, 0.25), (2.0, 4.5, 0.25), (3.25, 4.5, 0.25))
LANDING = (3.25, 2.5, 0.25)
JUMP_POINTS = ((1.25, 2.5, 0.25), (2.25, 2.5, 0.25), LANDING)
CONTACT = {"data_id": 602, "position": list(SPAWN), "radius": 0.2}


def route_profiles(*, jump=False):
    """Define a public invitation, three private checkpoints and a public report.

    Args:
        jump: Use three ground-to-ground jumps instead of three flight targets.

    Returns:
        Ordered quest records with literal synthetic positions.
    """
    actions = [{"mode": "fly", "position": list(point), "radius": 0.25} for point in POINTS]
    if jump:
        actions = [
            {
                "mode": "jump",
                "position": list(destination),
                "radius": 0.25,
                "departure": {"position": list(origin), "radius": 0.25},
            }
            for origin, destination in zip((SPAWN, *JUMP_POINTS[:-1]), JUMP_POINTS, strict=True)
        ]
    return [
        {"mission_id": PRIOR, "scene_class": SOURCE, "npc": CONTACT, "action": {"complete_on_accept": True}},
        {
            "mission_id": ENTRY,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "action": {
                "arrival_scene": ROOM,
                "movement_checkpoint": actions[0],
            },
            "auto_accept_next": SECOND,
        },
        {
            "mission_id": SECOND,
            "scene_class": ROOM,
            "npc": None,
            "action": {"movement_checkpoint": actions[1]},
            "auto_accept_next": FINAL,
        },
        {
            "mission_id": FINAL,
            "scene_class": ROOM,
            "npc": None,
            "action": {"movement_checkpoint": actions[2]},
            "auto_accept_next": REPORT,
        },
        {"mission_id": REPORT, "scene_class": SOURCE, "npc": CONTACT, "action": {"speak": True}, "silver": 11},
    ]


def test_movement_checkpoint_reuses_the_arrival_and_mission_chain():
    """Load a private first checkpoint and automatic successors using the same mode."""
    missions = parse_missions(route_profiles())
    assert missions[ENTRY].arrival_scene == ROOM
    assert [missions[key].movement_checkpoint.mode for key in (ENTRY, SECOND, FINAL)] == ["fly", "fly", "fly"]
    assert [missions[key].prerequisites for key in (ENTRY, SECOND, FINAL, REPORT)] == [
        (PRIOR,),
        (ENTRY,),
        (SECOND,),
        (FINAL,),
    ]


@contextmanager
def serve_route(path, *, jump=False, legacy=None):
    """Start an independent test world with a private terrain-backed flight route.

    Args:
        path: SQLite filename owned by the test.
        jump: Whether to use the independent grounded jump route.
        legacy: Baseline before the route or migration behavior when supplied.

    Yields:
        The running world and game servers.
    """
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 5.0, 0.5, 0.0, 10, 1) + cell * 10)
    source = Scene(
        SOURCE,
        SPAWN,
        ground=ground,
        require_ground_contact=True,
        npcs=(SceneNpc(6002, 602, SPAWN, 1, 1),),
    )
    private = Scene(
        ROOM,
        list(SPAWN),
        ground=ground,
        require_ground_contact=True,
        arrival_only=True,
        exit_to=SOURCE,
        practice_jump=jump,
        practice_flight=None if jump else {"aircraft_id": AIRCRAFT, "profession": 1},
        exit_position=SPAWN,
    )
    quests = route_profiles(jump=jump)
    if legacy is True:
        quests = [quests[0], quests[-1]]
    elif legacy is False:
        quests[-1]["legacy_predecessor_id"] = PRIOR
    with (
        LocalWorldServer(path, port=0, accounts={"local": fixture.TEST_KEY, "second": fixture.OTHER_KEY}) as web,
        GlobalGameServer(
            web,
            0,
            source,
            extra_scenes=() if legacy is True else (private,),
            quest=quests,
            send_mask=fixture.SERVER_MASK,
            starting_stats=fixture.LAB_STARTING_STATS,
            scene_players=True,
        ) as game,
    ):
        web.game = game
        with running_listeners(web, game):
            yield web, game


def progress(game, role):
    """Read mission stages and wallet credit from the role's real SQLite state.

    Args:
        game: Active game server.
        role: Character whose mission stages are checked.

    Returns:
        The four checked stages followed by the silver balance.
    """
    with game.world.transaction() as database:
        stages = tuple(mission_store.mission_stage(database, role, key) for key in (ENTRY, SECOND, FINAL, REPORT))
        return stages, wallet_balance(database, role, SILVER_COIN, 0)


def test_native_flight_only_credits_in_order_and_finishes_on_verified_landing(tmp_path):
    """Drive takeoff, bounded movement, landing and report through the TCP dispatcher.

    Args:
        tmp_path: Isolated SQLite directory.
    """
    case = walk_fixture.ArrivalWalkTest()
    with serve_route(tmp_path / "flight.sqlite3") as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "RoutePilot", profession=1)
            case.assignment(client, role, SOURCE)
            client.send(11257, integer(1, PRIOR))
            assert case.reply(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert case.reply(client, 12550) == {1: PRIOR, 2: 1}
            client.send(11257, integer(1, ENTRY))
            assert case.reply(client, 10482)[2] == 1
            client.send(11385, integer(1, ENTRY))
            case.assignment(client, role, ROOM)
            assert progress(game, role) == ((ACCEPTED, None, None, None), 0)

            client.send(12040, integer(1, SECOND) + integer(2, 0) + integer(3, 2))
            client.send(13032, position(POINTS[0]))
            case.barrier(client)
            assert progress(game, role) == ((ACCEPTED, None, None, None), 0)

            client.send(10285, position(SPAWN) + integer(4, AIRCRAFT))
            assert case.reply(client, 10721)[2] == 1
            client.send(13032, position(POINTS[2]))
            case.barrier(client)
            assert game.role("local", role)["x"] == SPAWN[0]
            client.send(13032, position(POINTS[1]))
            case.barrier(client)
            assert game.role("local", role)["x"] == POINTS[1][0]
            assert progress(game, role) == ((ACCEPTED, None, None, None), 0)
            client.send(13032, position(POINTS[0]))
            case.barrier(client)
            assert progress(game, role) == ((TURNED_IN, ACCEPTED, None, None), 0)
            client.send(13032, position(POINTS[1]))
            case.barrier(client)
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, ACCEPTED, None), 0)
            client.send(10944, position(LANDING) + integer(4, AIRCRAFT))
            case.barrier(client)
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, ACCEPTED, None), 0)
            client.send(13032, position(POINTS[2]))
            case.barrier(client)
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, TURNED_IN, ACCEPTED), 0)
            client.send(LEAVE_COPY_SCENE)
            case.barrier(client)
            assert game.role("local", role)["scene_class"] == ROOM
            client.send(10944, position(LANDING) + integer(4, AIRCRAFT))
            assert case.reply(client, 10721)[2] == 0
            case.barrier(client)
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, TURNED_IN, ACCEPTED), 0)
            client.send(LEAVE_COPY_SCENE)
            case.assignment(client, role, SOURCE)
            client.send(10254, integer(1, REPORT) + integer(3, 3) + integer(4, 6002))
            case.barrier(client)
            client.send(12895, integer(1, REPORT))
            assert case.reply(client, 12550) == {1: REPORT, 2: 1}
            client.send(12895, integer(1, REPORT))
            assert case.reply(client, 12550) == {1: REPORT, 2: 0}
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, TURNED_IN, TURNED_IN), 11)


def assign(case, client, role, scene, *, jump=False, instance=None):
    """Acknowledge the expected public map or the selected role's private instance.

    Args:
        case: Packet assertion fixture.
        client: Connected TCP client.
        role: Expected role ID and private instance owner.
        scene: Scene class expected in the assignment.
        jump: Whether to require the native jump serial after acknowledgment.
        instance: Explicit expected scene instance for a composed-world test.

    Returns:
        The confirmed serial for a jump instance, or None.
    """
    assert (packet := case.reply(client, 10954))[1] == scene
    expected = instance if instance is not None else role if scene == ROOM else 1
    assert (packet[2], packet[5]) == (expected, role)
    case.reply(client, 12507)
    client.send(10276, integer(1, 1))
    serial = case.reply(client, 11804)[1] if jump else None
    case.barrier(client)
    return serial


def perform_jump(case, client, start, end, serial, *, matching=True):
    """Send every native motion phase before the exact or mismatched landing request.

    Args:
        case: Packet assertion fixture.
        client: Connected TCP client.
        start: Ground departure of the jump.
        end: Ground landing of the jump.
        serial: Movement sequence supplied by the game server.
        matching: Whether the final movement agrees with the active sequence.
    """
    phases = ((1, 1), (1, 2), (2, 1), (3, 1), (3, 2), (3, 3), (3, 4), (3, 5), (0, 0))
    advance = (0, 0, 0.25, 0.5, 0.75, 0.875, 1, 1, 1)
    heights = (0, 0, 0.75, 1, 0.75, 0.5, 0.25, 0, 0)
    now = monotonic()
    with patch("pwm.game.global_game.monotonic", lambda: now):
        for index, (phase, fraction, height) in enumerate(zip(phases, advance, heights, strict=True)):
            now += 0.125
            x, y, z = (a + (b - a) * fraction for a, b in zip(start, end, strict=True))
            point = (x, y + height, z)
            client.send(
                12027,
                integer(1, phase[0])
                + position(point, 2)
                + position((27 + index / 8,), 5)
                + integer(6, phase[1])
                + position((0, 0, 0, 0.125), 7),
            )
            reply = case.reply(client, 11101)
            assert (reply.get(2, 0), reply.get(7, 0)) == phase
        client.send(13032, position(end) + integer(4, 1) + integer(6, serial if matching else serial + 1))
        case.barrier(client)


def test_native_jump_requires_confirmed_landing_and_resumes_after_leave_and_restart(tmp_path):
    """Keep ordered jump receipts while rejecting ordinary ground movement and stale reports.

    Args:
        tmp_path: Isolated SQLite directory.
    """
    case = walk_fixture.ArrivalWalkTest()
    database_path = tmp_path / "jump.sqlite3"
    with serve_route(database_path, jump=True) as (web, game):
        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as witness:
            case.take(witness, 10003)
            other = case.create(witness, "RouteWitness", profession=1)
            assign(case, witness, other, SOURCE)
            witness.send(11385, integer(1, ENTRY))
            case.barrier(witness)
            assert game.role("second", other)["scene_class"] == SOURCE
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "RouteJumper", profession=1)
            assign(case, client, role, SOURCE)
            client.send(11257, integer(1, PRIOR))
            assert case.reply(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert case.reply(client, 12550) == {1: PRIOR, 2: 1}
            client.send(11257, integer(1, ENTRY))
            assert case.reply(client, 10482)[2] == 1
            client.send(11385, integer(1, ENTRY))
            serial = assign(case, client, role, ROOM, jump=True)
            template = game.scenes[ROOM]
            with web.transaction(write=True) as db:
                foreign_room = replace(template, instance=other)
                assert (
                    role_store.update_role_position(db, "local", role, SPAWN, foreign_room, foreign_room.ground_profile)
                    == 1
                )
            client.send(13032, position(JUMP_POINTS[0]))
            case.barrier(client)
            assert game.role("local", role)["x"] == SPAWN[0]
            assert progress(game, role) == ((ACCEPTED, None, None, None), 0)
            with web.transaction(write=True) as db:
                own_room = replace(template, instance=role)
                assert role_store.update_role_position(db, "local", role, SPAWN, own_room, own_room.ground_profile) == 1
            client.send(13032, position(JUMP_POINTS[0]))
            case.barrier(client)
            assert progress(game, role) == ((ACCEPTED, None, None, None), 0)
            client.send(13032, position(SPAWN))
            case.barrier(client)
            perform_jump(case, client, SPAWN, JUMP_POINTS[0], serial, matching=False)
            assert progress(game, role) == ((ACCEPTED, None, None, None), 0)
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, SOURCE)
            client.send(11385, integer(1, ENTRY))
            serial = assign(case, client, role, ROOM, jump=True)
            perform_jump(case, client, SPAWN, JUMP_POINTS[0], serial)
            assert progress(game, role) == ((TURNED_IN, ACCEPTED, None, None), 0)
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, SOURCE)
            assert progress(game, role) == ((TURNED_IN, ACCEPTED, None, None), 0)
            client.send(11385, integer(1, SECOND))
            assert case.reply(client, MISSION_STATE)[1] == SECOND
            serial = assign(case, client, role, ROOM, jump=True)
            client.send(13032, position(JUMP_POINTS[0]))
            case.barrier(client)
            perform_jump(case, client, JUMP_POINTS[0], JUMP_POINTS[1], serial)
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, ACCEPTED, None), 0)

    with serve_route(database_path, jump=True) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            serial = assign(case, client, role, ROOM, jump=True)
            assert game.role("local", role)["x"] == JUMP_POINTS[1][0]
            perform_jump(case, client, JUMP_POINTS[1], JUMP_POINTS[2], serial)
            assert progress(game, role) == ((TURNED_IN, TURNED_IN, TURNED_IN, ACCEPTED), 0)
            assert progress(game, other) == ((None, None, None, None), 0)


@pytest.mark.parametrize("old_stage", [ACCEPTED, COMPLETED, TURNED_IN])
def test_new_report_reuses_open_legacy_records_without_repeating_the_payout(tmp_path, old_stage):
    """Restart from a prior profile and keep only the original role's report available.

    Args:
        tmp_path: Isolated SQLite directory.
        old_stage: Report state committed by the prior profile.
    """
    case = walk_fixture.ArrivalWalkTest()
    database_path = tmp_path / "legacy.sqlite3"
    with serve_route(database_path, legacy=True) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "PriorReport", profession=1)
            assign(case, client, role, SOURCE)
            client.send(11257, integer(1, PRIOR))
            assert case.reply(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert case.reply(client, 12550) == {1: PRIOR, 2: 1}
            client.send(11257, integer(1, REPORT))
            assert case.reply(client, 10482)[2] == 1
            if old_stage in (COMPLETED, TURNED_IN):
                client.send(10254, integer(1, REPORT) + integer(3, 3) + integer(4, 6002))
                case.barrier(client)
            if old_stage == TURNED_IN:
                client.send(12895, integer(1, REPORT))
                assert case.reply(client, 12550) == {1: REPORT, 2: 1}
            assert progress(game, role) == ((None, None, None, old_stage), 11 if old_stage == TURNED_IN else 0)

    with serve_route(database_path, legacy=False) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, SOURCE)
            assert progress(game, role) == ((None, None, None, old_stage), 11 if old_stage == TURNED_IN else 0)
            client.send(10254, integer(1, REPORT) + integer(3, 3) + integer(4, 6002))
            case.barrier(client)
            client.send(12895, integer(1, REPORT))
            assert case.reply(client, 12550) == {1: REPORT, 2: int(old_stage != TURNED_IN)}
            assert progress(game, role) == ((None, None, None, TURNED_IN), 11)

        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as client:
            case.take(client, 10003)
            other = case.create(client, "FreshReport", profession=1)
            assign(case, client, other, SOURCE)
            client.send(11257, integer(1, PRIOR))
            assert case.reply(client, 10482)[2] == 1
            client.send(12895, integer(1, PRIOR))
            assert case.reply(client, 12550) == {1: PRIOR, 2: 1}
            client.send(11257, integer(1, REPORT))
            assert case.reply(client, 10482) == {2: 0}
            assert progress(game, other) == ((None, None, None, None), 0)


PACK_FILE = Path(__file__).parents[2] / "config" / "acceptance" / "quest-movement-routes.toml"


@pytest.mark.parametrize(
    ("key", "prior", "next_id", "scene", "mode", "copy"),
    [
        (2867, 2866, 2881, 92, "jump", 360),
        (2881, 2867, 2883, 360, "jump", None),
        (2883, 2881, 2884, 360, "jump", None),
        (2884, 2883, 2885, 360, "jump", None),
        (2885, 2884, 2886, 360, "jump", None),
        (2886, 2885, 2887, 360, "jump", None),
        (2887, 2886, 2888, 360, "jump", None),
        (2888, 2887, 2882, 360, "jump", None),
        (3202, 3201, 3203, 4, "fly", 283),
        (3203, 3202, 3204, 283, "fly", None),
        (3204, 3203, 3205, 283, "fly", None),
        (3205, 3204, 3206, 283, "fly", None),
        (3206, 3205, 3207, 283, "fly", None),
        (3207, 3206, 3208, 283, "fly", None),
        (3208, 3207, 3209, 283, "fly", None),
        (3209, 3208, 3210, 283, "fly", None),
        (3210, 3209, 3212, 283, "fly", None),
    ],
)
def test_authored_checkpoint_selects_only_its_ordered_successor(key, prior, next_id, scene, mode, copy):
    """Compile each reviewed quest ID using grounded inputs without requiring local assets.

    Args:
        key: Expected objective mission.
        prior: Expected earlier paid mission.
        next_id: Expected automatic successor.
        scene: Public admission or private checkpoint scene.
        mode: Required movement mode.
        copy: Expected private scene on entry objectives.
    """
    pack = Pack.model_validate(read_profile_document(PACK_FILE))
    route = next(route for route in pack.routes if route.mode == mode)
    adjusted = [(stop.xz[0], float(index), stop.xz[1]) for index, stop in enumerate(route.steps)]
    rows = movement_rows(route, SPAWN, adjusted, CONTACT)
    row = next(item for item in rows if item["mission_id"] == key)
    rule = parse_mission(row, None)
    assert (rule.prerequisites, rule.auto_accept_next, rule.scene_class, rule.arrival_scene) == (
        (prior,),
        next_id,
        scene,
        copy,
    )
    assert rule.movement_checkpoint.mode == mode
    assert (rule.npc is None, rule.experience, rule.silver, rule.items) == (copy is None, 0, 0, ())
    if key == 3202:
        assert rule.access.min_level == 50


def prepare_source(game, web, role, entry, start_level):
    """Seed only a selected starting predecessor for the disposable integrated test.

    Args:
        game: Active loaded game profile.
        web: Its database owner.
        role: Freshly created test character.
        entry: World profile's course entry mission.
        start_level: Initial level for the prepared character.
    """
    public = game.scenes[entry.scene_class]
    with web.transaction(write=True) as db:
        role_store.save_stats(db, role, level=start_level)
        for key in entry.prerequisites:
            assert mission_store.accept(db, role, key, TURNED_IN, None)
        assert (
            role_store.update_role_position(db, "local", role, entry.npc.area.position, public, public.ground_profile)
            == 1
        )


@pytest.fixture(scope="module")
def composed_route_profile():
    """Load the selected mounted profile once for isolated jump and flight worlds."""
    selected = os.environ.get("PWM_MOVEMENT_ROUTE_PROFILE")
    if selected is None:
        pytest.skip("composed route profile was not selected")
    with pytest.MonkeyPatch.context() as config:
        config.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


@pytest.mark.parametrize(("room", "first", "report"), [(360, 2867, 2882), (283, 3202, 3212)])
def test_composed_routes_settle_every_checkpoint_and_the_existing_report(
    tmp_path, composed_route_profile, room, first, report
):
    """Run all authored checkpoints against the mounted profile through real TCP.

    Args:
        tmp_path: Isolated SQLite directory.
        composed_route_profile: Loaded local world layers for both routes.
        room: Mounted private copy class.
        first: First expected checkpoint.
        report: Existing public report at the route's exit.
    """
    case = walk_fixture.ArrivalWalkTest()
    with serve_profile(composed_route_profile, tmp_path / "composed.sqlite3", fixture.ACCOUNTS) as (web, game):
        route = game.movement_routes[room]
        assert route.entry.mission_id == first
        public, private = game.scenes[route.entry.scene_class], game.scenes[room]
        flight = private.practice_flight
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "MountedPilot" if flight else "MountedJumper", profession=1)
            assign(case, client, role, game.start_scenes.get(1, game.scene).class_id)
        prepare_source(game, web, role, route.entry, 49 if flight else 1)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, public.class_id)
            if flight:
                client.send(11257, integer(1, first))
                assert case.reply(client, 10482) == {2: 0}
                with web.transaction(write=True) as db:
                    role_store.save_stats(db, role, level=50)
            client.send(11257, integer(1, first))
            assert case.reply(client, 10482)[2] == 1
            client.send(11385, integer(1, first))
            serial = assign(case, client, role, room, jump=flight is None, instance=role)
            if flight:
                client.send(10285, position(private.spawn) + integer(4, flight.aircraft_id))
                assert case.reply(client, 10721)[2] == 1
            origin = private.spawn
            default_silver = game.wallet_defaults[SILVER_COIN]
            with web.transaction() as db:
                initial_silver = wallet_balance(db, role, SILVER_COIN, default_silver)
            for quest in route.checkpoints:
                point = quest.movement_checkpoint.landing.position
                if flight:
                    client.send(13032, position(point))
                    case.barrier(client)
                else:
                    perform_jump(case, client, origin, point, serial)
                with web.transaction() as db:
                    assert mission_store.mission_stage(db, role, quest.mission_id) == TURNED_IN
                    assert mission_store.mission_stage(db, role, quest.auto_accept_next) == ACCEPTED
                    assert wallet_balance(db, role, SILVER_COIN, default_silver) == initial_silver
                origin = point
            if flight:
                landing = practice_surface(private.ground, origin, highest=flight.highest_surface)
                client.send(10944, position(landing) + integer(4, flight.aircraft_id))
                assert case.reply(client, 10721)[2] == 0
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, public.class_id)
            quest = game.missions[report]
            npc = next(actor for actor in public.npcs if actor.data_id == quest.turn_in_npc.data_id)
            client.send(10254, integer(1, report) + integer(3, 3) + integer(4, npc.server_id))
            case.barrier(client)
            client.send(12895, integer(1, report))
            assert case.reply(client, 12550) == {1: report, 2: 1}
            client.send(12895, integer(1, report))
            assert case.reply(client, 12550) == {1: report, 2: 0}
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, report) == TURNED_IN
                assert wallet_balance(db, role, SILVER_COIN, default_silver) == initial_silver + quest.silver

"""Verify an authored public route through the ordinary TCP listener."""

import struct
from contextlib import closing
from functools import partial

import pytest
import test_global_game as fixture
import test_global_practice as practice
from loopback_client import integer, position

from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.navigation import PoleGrid

SOURCE, DESTINATION = 9401, 9402
SPAWN, DEPARTURE, ARRIVAL = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25), (1.25, 2.5, 0.25)
FEITIAN = 12687


def grounded_scene(scene_id, *, routes=(), exit_to=None, **options):
    """Provide one flat row of ground and optional authored routes."""
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1)
    cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
    return Scene(
        scene_id,
        SPAWN,
        ground=PoleGrid(header + cell * 3),
        require_ground_contact=True,
        feitian_routes=routes,
        exit_to=exit_to,
        **options,
    )


def route(scene=DESTINATION, point=ARRIVAL):
    """Build the public route from a supported departure point."""
    return {"destination_scene": scene, "source": list(DEPARTURE), "radius": 0.2, "destination": list(point)}


@pytest.mark.parametrize(
    "problem", ("duplicate", "missing", "private", "unsupported_height", "reserved_visit", "visit_origin")
)
def test_feitian_profile_requires_distinct_checked_public_endpoints(tmp_path, problem):
    """Fail to load routes whose target is ambiguous, absent, restricted or above ground."""
    source = 43 if problem == "visit_origin" else SOURCE
    destination = 43 if problem == "reserved_visit" else DESTINATION
    routes = (route(destination, point=(1.25, 8, 0.25)),) if problem == "unsupported_height" else (route(destination),)
    if problem == "duplicate":
        routes *= 2
    test = fixture.GlobalGameTest()
    test.database = tmp_path / "invalid-ferry.sqlite3"
    target = grounded_scene(destination, exit_to=source if problem == "private" else None)
    targets = () if problem == "missing" else (target,)
    with pytest.raises(ValueError, match="Feitian"):
        with test.serve(grounded_scene(source, routes=routes), extra_scenes=targets):
            pytest.fail("The invalid route was accepted")


@pytest.mark.parametrize("phoenix_hub", (False, True))
def test_feitian_checks_request_ground_and_persists_arrival(tmp_path, phoenix_hub):
    """Reject invalid requests and publish the next scene only after saving it."""
    test = fixture.GlobalGameTest()
    test.database = tmp_path / "public-ferry.sqlite3"
    destination = 6 if phoenix_hub else DESTINATION
    origin = grounded_scene(SOURCE, routes=(route(destination),))
    event = {"phoenix_readiness": True, "party_instance_size": 3, "phoenix_min_level": 15} if phoenix_hub else {}
    target = grounded_scene(destination, routes=(route(SOURCE),), **event)
    extra = (target, grounded_scene(43, exit_to=destination)) if phoenix_hub else (target,)
    factory = partial(GlobalGameServer, scene_players=phoenix_hub)
    wanted = integer(1, destination)
    with (
        test.serve(origin, extra_scenes=extra, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ),
        test.connect(game, test.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        test.take(client, 10003)
        role = test.create(client, "RouteWalker")
        test.read_scene(client, role, class_id=SOURCE)
        practice.GlobalPracticeTest.replies(test, client)
        client.send(FEITIAN, wanted)
        assert not practice.GlobalPracticeTest.replies(test, client)
        client.send(10276, integer(1, 1))
        practice.GlobalPracticeTest.replies(test, client)
        client.send(FEITIAN, wanted)
        assert not practice.GlobalPracticeTest.replies(test, client)
        client.send(13032, position(DEPARTURE))
        practice.GlobalPracticeTest.replies(test, client)
        for invalid in (b"", integer(1, 2**64 - 1), wanted + integer(2, 1), integer(1, SOURCE)):
            client.send(FEITIAN, invalid)
            assert not practice.GlobalPracticeTest.replies(test, client)
        before = game.role("local", role)
        assert tuple(before[axis] for axis in "xyz") == DEPARTURE
        assert before["hp"] > 0
        with closing(web.connect()) as database, database:
            database.execute(f"""
            CREATE TRIGGER reject_ferry BEFORE UPDATE OF scene_class ON global_roles
            WHEN NEW.scene_class = {destination} BEGIN SELECT RAISE(IGNORE); END
            """)
        client.send(FEITIAN, wanted)
        assert not practice.GlobalPracticeTest.replies(test, client)
        assert game.role("local", role) == before
        with closing(web.connect()) as database, database:
            database.execute("DROP TRIGGER reject_ferry")
        client.send(FEITIAN, wanted)
        assert test.read_scene(client, role, class_id=destination, include_config=False) == ARRIVAL
        practice.GlobalPracticeTest.replies(test, client)
        client.send(FEITIAN, integer(1, SOURCE))
        assert not practice.GlobalPracticeTest.replies(test, client)
        assert game.role("local", role)["scene_class"] == destination
        if phoenix_hub:
            assert game.group_admission
            client.send(FEITIAN, integer(1, 43))
            client.send(FEITIAN, integer(1, SOURCE) + integer(2, 43))
            client.send(10426, integer(1, 43) + integer(2, 1))
            client.send(10137, integer(1, 43) + integer(2, 1))
            assert not practice.GlobalPracticeTest.replies(test, client)
            assert game.role("local", role)["scene_class"] == destination
            assert not game.phoenix_readiness.attempts

    with (
        test.serve(origin, extra_scenes=extra, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ),
        test.connect(game, test.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        test.take(client, 10003)
        client.send(11271, integer(1, role))
        test.take(client, 12354)
        assert test.read_scene(client, role, class_id=destination) == ARRIVAL
        client.send(10276, integer(1, 1))
        practice.GlobalPracticeTest.replies(test, client)
        client.send(13032, position(DEPARTURE))
        practice.GlobalPracticeTest.replies(test, client)
        client.send(FEITIAN, integer(1, SOURCE))
        assert test.read_scene(client, role, class_id=SOURCE, include_config=False) == ARRIVAL

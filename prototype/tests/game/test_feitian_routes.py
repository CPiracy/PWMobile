"""Verify an authored public route through the ordinary TCP listener."""

import struct
from contextlib import closing

import pytest
import test_global_game as fixture
import test_global_practice as practice
from loopback_client import integer, position

from pwm.game.global_game import Scene
from pwm.game.navigation import PoleGrid

SOURCE, DESTINATION = 9401, 9402
SPAWN, DEPARTURE, ARRIVAL = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25), (1.25, 2.5, 0.25)
FEITIAN = 12687


def grounded_scene(scene_id, *, routes=(), exit_to=None):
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
    )


def route(scene=DESTINATION, point=ARRIVAL):
    """Build the public route from a supported departure point."""
    return {"destination_scene": scene, "source": list(DEPARTURE), "radius": 0.2, "destination": list(point)}


@pytest.mark.parametrize("problem", ("duplicate", "missing", "private", "unsupported_height"))
def test_feitian_profile_requires_distinct_checked_public_endpoints(tmp_path, problem):
    """Fail to load routes whose target is ambiguous, absent, restricted or above ground."""
    routes = (route(point=(1.25, 8, 0.25)),) if problem == "unsupported_height" else (route(),)
    if problem == "duplicate":
        routes *= 2
    test = fixture.GlobalGameTest()
    test.database = tmp_path / "invalid-ferry.sqlite3"
    target = grounded_scene(DESTINATION, exit_to=SOURCE if problem == "private" else None)
    targets = () if problem == "missing" else (target,)
    with pytest.raises(ValueError, match="Feitian"):
        with test.serve(grounded_scene(SOURCE, routes=routes), extra_scenes=targets):
            pytest.fail("The invalid route was accepted")


def test_feitian_checks_request_ground_and_persists_arrival(tmp_path):
    """Reject invalid requests and publish the next scene only after saving it."""
    test = fixture.GlobalGameTest()
    test.database = tmp_path / "public-ferry.sqlite3"
    origin = grounded_scene(SOURCE, routes=(route(),))
    target = grounded_scene(DESTINATION, routes=(route(SOURCE),))
    wanted = integer(1, DESTINATION)
    with (
        test.serve(origin, extra_scenes=(target,), starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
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
            database.execute("""
                CREATE TRIGGER reject_ferry BEFORE UPDATE OF scene_class ON global_roles
                WHEN NEW.scene_class = 9402 BEGIN SELECT RAISE(IGNORE); END
            """)
        client.send(FEITIAN, wanted)
        assert not practice.GlobalPracticeTest.replies(test, client)
        assert game.role("local", role) == before
        with closing(web.connect()) as database, database:
            database.execute("DROP TRIGGER reject_ferry")
        client.send(FEITIAN, wanted)
        assert test.read_scene(client, role, class_id=DESTINATION, include_config=False) == ARRIVAL
        practice.GlobalPracticeTest.replies(test, client)
        client.send(FEITIAN, integer(1, SOURCE))
        assert not practice.GlobalPracticeTest.replies(test, client)
        assert game.role("local", role)["scene_class"] == DESTINATION

    with (
        test.serve(origin, extra_scenes=(target,), starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
        test.connect(game, test.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        test.take(client, 10003)
        client.send(11271, integer(1, role))
        test.take(client, 12354)
        assert test.read_scene(client, role, class_id=DESTINATION) == ARRIVAL
        client.send(10276, integer(1, 1))
        practice.GlobalPracticeTest.replies(test, client)
        client.send(13032, position(DEPARTURE))
        practice.GlobalPracticeTest.replies(test, client)
        client.send(FEITIAN, integer(1, SOURCE))
        assert test.read_scene(client, role, class_id=SOURCE, include_config=False) == ARRIVAL

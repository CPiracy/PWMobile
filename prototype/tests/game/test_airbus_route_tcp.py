"""Verify that a public AirBus route continues across boundaries and reconnects."""

import struct
from contextlib import closing, contextmanager
from dataclasses import replace
from functools import partial

import test_global_game as fixture
import test_global_practice as practice_fixture
from loopback_client import assert_game_config, integer, position
from protocol.fixture_fields import scalar_fields
from test_public_walk_quests import scene_profile

from pwm.game.global_game import GlobalGameServer, SceneNpc

LINE = 4
TERMINAL = 2**64 - 1
ACK = integer(1, 1)


def report(client, index, coordinates, *, line=LINE):
    """Send an AirBus boarding, boundary or arrival report.

    Args:
        client: Connected TCP client.
        index: Unsigned wire value of the next route index.
        coordinates: Position reported by the rider.
        line: Unsigned wire value of the AirBus line.
    """
    client.send(12343, integer(1, line) + position(coordinates, 2) + integer(5, index))


def wire_coordinates(fields, start):
    """Decode consecutive position fields from a server packet.

    Args:
        fields: Decoded scalar packet fields.
        start: Tag for the x coordinate.

    Returns:
        The x, y and z coordinates in wire precision.
    """
    return struct.unpack("<3f", b"".join(fields[tag] for tag in range(start, start + 3)))


class AirBusRouteTCPTest(fixture.LoopbackCase):
    """Exercise a timed two-boundary journey through the Global listener."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def assert_entry(self, client, role, scene, coordinates, *, index, seamless):
        """Check the client scene assignment and its matching player snapshot.

        Args:
            client: Connected TCP rider.
            role: Rider ID.
            scene: Expected public scene.
            coordinates: Airborne or grounded position sent to the rider.
            index: Active route index, or None for a grounded player.
            seamless: Whether the server flags the assignment as seamless.
        """
        entry = self.take(client, 10954)
        self.assertEqual((entry[1], entry[2], entry[5]), (scene.class_id, scene.instance, role))
        self.assertEqual(entry.get(10, 0), int(seamless))
        self.assertEqual(wire_coordinates(entry, 6), coordinates)
        player = self.take(client, 12507)
        self.assertEqual((player[2], player[3], player[4]), (scene.instance, scene.class_id, role))
        route_fields = (LINE, index) if index is not None else (None, None)
        self.assertEqual((player.get(71), player.get(72)), route_fields)
        self.assertEqual(wire_coordinates(dict(scalar_fields(player[1])), 3), coordinates)

    @contextmanager
    def single_boundary_route(self, *, arriving_report=False):
        """Board and commit a one-boundary trip without landing.

        Args:
            arriving_report: Include a speaking mission that is granted only after arrival.

        Yields:
            The listener launcher, configurable route, web server, rider socket and rider ID.
        """
        origin = replace(scene_profile(False), npcs=())
        destination = replace(origin, class_id=42, instance=17)
        quests = fixture.LAB_QUEST
        if arriving_report:
            endpoint = (2.25, 4.0, 0.25)
            destination = replace(destination, npcs=(SceneNpc(60019, 601, endpoint, 1, 0),))
            quests = [
                fixture.LAB_QUEST,
                {
                    "scene_class": destination.class_id,
                    "mission_id": 702,
                    "npc": {"data_id": 601, "position": list(endpoint), "radius": 0.25},
                    "prerequisite_id": 701,
                    "airbus_prerequisite": LINE,
                    "action": {"speak": True},
                    "silver": 7,
                },
            ]
        route = {
            "line_id": LINE,
            "scene_class": origin.class_id,
            "position": list(origin.spawn),
            "radius": 0.25,
            "create_mission": None,
            "remove_mission": None,
            "unlock_missions": [701],
            "arrival": {"position": [2.25, 4.0, 0.25], "radius": 0.25, "last_index": 5, "min_travel_ms": 2000},
            "transfers": [
                {
                    "scene_class": destination.class_id,
                    "position": [0.75, 4.0, 0.25],
                    "checkpoint_position": [1.25, 8.0, 0.25],
                    "resume_position": [0.75, 8.0, 0.25],
                    "radius": 0.25,
                    "next_index": 3,
                    "min_travel_ms": 1000,
                }
            ],
        }
        serve = partial(
            self.serve,
            origin,
            extra_scenes=(destination,),
            quest=quests,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, airbus=[route]),
        )
        now = 100.0
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: now
            self.take(client, 10003)
            role = self.create(client, "RoutePassenger")
            self.read_scene(client, role, class_id=origin.class_id)
            with closing(web.connect()) as database:
                database.execute(
                    "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 701, 3)", (role,)
                )
            client.send(10276, ACK)
            self.replies(client)
            report(client, 0, (0, 0, 0))
            self.assertEqual(self.take(client, 11348)[3], LINE)
            now = 101.0
            client.send(13018, integer(1, destination.class_id))
            report(client, 3, (1.25, 8.0, 0.25))
            self.assert_entry(client, role, destination, (0.75, 8.0, 0.25), index=3, seamless=True)
            client.send(10276, ACK)
            self.replies(client)
            yield serve, route, web, client, role

    def durable_travel(self, web, role):
        """Read the rider's location, active leg and arrival receipts.

        Args:
            web: Local world sharing the listener's SQLite database.
            role: Rider ID.

        Returns:
            A tuple of the location, active leg or None, and terminal receipts.
        """
        with closing(web.connect()) as database, database:
            location = database.execute(
                "SELECT scene_class, scene_instance, x, y, z FROM global_roles WHERE character_id = ?", (role,)
            ).fetchone()
            active = database.execute("SELECT leg FROM global_airbus_rides WHERE character_id = ?", (role,)).fetchone()
            receipts = database.execute(
                "SELECT line_id, scene_class FROM global_airbus_arrivals WHERE character_id = ?", (role,)
            ).fetchall()
        return tuple(location), active[0] if active else None, [tuple(receipt) for receipt in receipts]

    def assert_grounded_login(self, client, role, scene, coordinates):
        """Reenter at a safe location with no AirBus fields in the snapshot.

        Args:
            client: Newly admitted TCP connection.
            role: Existing rider ID.
            scene: Expected public scene.
            coordinates: Safe player location.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        assert_game_config(self, client)
        self.assert_entry(client, role, scene, coordinates, index=None, seamless=False)
        client.send(10276, ACK)
        self.replies(client)

    def test_terminal_receipt_failure_leaves_the_trip_retryable(self):
        """Roll back the landing, then save one receipt and restore a grounded player."""
        safe = (0.75, 4.0, 0.25)
        finish = (2.25, 4.0, 0.25)
        with self.single_boundary_route() as (serve, _, web, client, role):
            self.assertEqual(self.durable_travel(web, role), ((42, 17, *safe), 1, []))
            web.clock = lambda: 102.0
            report(client, 5, finish)
            with closing(web.connect()) as database:
                database.execute("""
                    CREATE TRIGGER skip_airbus_receipt BEFORE INSERT ON global_airbus_arrivals
                    BEGIN SELECT RAISE(IGNORE); END;
                """)
                try:
                    report(client, TERMINAL, finish, line=TERMINAL)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(self.durable_travel(web, role), ((42, 17, *safe), 1, []))
                finally:
                    database.execute("DROP TRIGGER skip_airbus_receipt")

            report(client, TERMINAL, finish, line=TERMINAL)
            stop = self.take(client, 11348)
            self.assertEqual((stop[1], stop[2], stop[3], stop[4]), (role, 0, TERMINAL, TERMINAL))
            self.assertEqual(wire_coordinates(stop, 5), finish)
            self.take(client, 10049)
            self.replies(client)
            landed = ((42, 17, *finish), None, [(LINE, 42)])
            self.assertEqual(self.durable_travel(web, role), landed)
            report(client, TERMINAL, finish, line=TERMINAL)
            self.assertEqual(self.replies(client), [])
            self.assertEqual(self.durable_travel(web, role), landed)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            self.assert_grounded_login(client, role, game.scenes[42], finish)
            report(client, TERMINAL, finish, line=TERMINAL)
            self.assertEqual(self.replies(client), [])
            self.assertEqual(self.durable_travel(web, role), landed)

    def test_only_the_committed_landing_opens_the_terminal_report(self):
        """Award the report after landing and pay its dialogue hand-in once."""
        finish = (2.25, 4.0, 0.25)
        with self.single_boundary_route(arriving_report=True) as (serve, _, web, client, role):
            client.send(11257, integer(1, 702))
            self.assertEqual(self.take(client, 10482), {2: 0})
            with closing(web.connect()) as database:
                self.assertIsNone(
                    database.execute("SELECT stage FROM global_missions WHERE mission_id = 702").fetchone()
                )

            web.clock = lambda: 102.0
            report(client, 5, finish)
            with closing(web.connect()) as database:
                database.execute("""
                    CREATE TRIGGER skip_airbus_report BEFORE INSERT ON global_missions
                    WHEN NEW.mission_id = 702
                    BEGIN SELECT RAISE(IGNORE); END;
                """)
                try:
                    report(client, TERMINAL, finish, line=TERMINAL)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(self.durable_travel(web, role), ((42, 17, 0.75, 4.0, 0.25), 1, []))
                    self.assertIsNone(
                        database.execute("SELECT stage FROM global_missions WHERE mission_id = 702").fetchone()
                    )
                finally:
                    database.execute("DROP TRIGGER skip_airbus_report")

            report(client, TERMINAL, finish, line=TERMINAL)
            self.take(client, 11348)
            self.take(client, 10049)
            self.assertIn(1, self.take(client, 10482))
            self.replies(client)
            with closing(web.connect()) as database:
                self.assertEqual(
                    database.execute("SELECT stage FROM global_missions WHERE mission_id = 702").fetchone()[0], 1
                )

            client.send(10254, integer(1, 702) + integer(3, 3) + integer(4, 60019))
            self.assertEqual(self.take(client, 11827), {1: 702, 2: 0, 3: 2})
            client.send(12895, integer(1, 702))
            self.assertEqual(self.take(client, 12550), {1: 702, 2: 1})
            self.replies(client)
            client.send(12895, integer(1, 702))
            self.assertEqual(self.take(client, 12550), {1: 702, 2: 0})
            self.assertEqual(self.durable_travel(web, role), ((42, 17, *finish), None, [(LINE, 42)]))

        with serve() as (web, game):
            visitor = game.create_role("second", "WalkingVisitor", {2: 0, 3: 1}, [42, 131])["id"]
            scene = game.scenes[42]
            self.assertIsNotNone(
                game.save_position("second", visitor, finish, scene=scene, ground_profile=scene.ground_profile)
            )
            with closing(web.connect()) as database:
                database.execute(
                    "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 701, 3)", (visitor,)
                )
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.assert_grounded_login(client, visitor, scene, finish)
                client.send(11257, integer(1, 702))
                self.assertEqual(self.take(client, 10482), {2: 0})
                self.assertEqual(self.durable_travel(web, visitor), ((42, 17, *finish), None, []))

    def test_changed_or_removed_route_discards_the_incompatible_checkpoint(self):
        """Reenter at the safe point when the airborne itinerary no longer applies."""
        safe = (0.75, 4.0, 0.25)
        for removed in (False, True):
            with self.subTest(removed=removed):
                self.database = self.directory / f"changed-route-{removed}.sqlite3"
                with self.single_boundary_route() as (serve, route, web, _, role):
                    self.assertEqual(self.durable_travel(web, role), ((42, 17, *safe), 1, []))

                route["transfers"][0]["resume_position"] = [0.75, 9.0, 0.25]
                restart = partial(serve, game_factory=GlobalGameServer) if removed else serve
                with restart() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.assert_grounded_login(client, role, game.scenes[42], safe)
                    self.assertEqual(self.durable_travel(web, role), ((42, 17, *safe), None, []))

    def test_route_resumes_after_restart_and_finishes_after_a_retried_boundary(self):
        """Resume the persisted segment and commit the remaining boundary and landing once."""
        origin = replace(scene_profile(False), npcs=())
        middle = replace(origin, class_id=42, instance=17)
        destination = replace(origin, class_id=43, instance=18)
        first_safe, first_air = (0.75, 4.0, 0.25), (0.75, 8.0, 0.25)
        second_safe, second_air = (1.75, 4.0, 0.25), (1.75, 8.0, 0.25)
        first_report, second_report = (1.25, 8.0, 0.25), (2.25, 8.0, 0.25)
        finish = (2.25, 4.0, 0.25)
        route = {
            "line_id": LINE,
            "scene_class": origin.class_id,
            "position": list(origin.spawn),
            "radius": 0.25,
            "create_mission": None,
            "remove_mission": None,
            "unlock_missions": [701],
            "arrival": {"position": list(finish), "radius": 0.25, "last_index": 8, "min_travel_ms": 3000},
            "transfers": [
                {
                    "scene_class": middle.class_id,
                    "position": list(first_safe),
                    "checkpoint_position": list(first_report),
                    "resume_position": list(first_air),
                    "radius": 0.25,
                    "next_index": 3,
                    "min_travel_ms": 1000,
                },
                {
                    "scene_class": destination.class_id,
                    "position": list(second_safe),
                    "checkpoint_position": list(second_report),
                    "resume_position": list(second_air),
                    "radius": 0.25,
                    "next_index": 6,
                    "min_travel_ms": 2000,
                },
            ],
        }
        serve = partial(
            self.serve,
            origin,
            extra_scenes=(middle, destination),
            quest=fixture.LAB_QUEST,
            starting_stats=fixture.LAB_STARTING_STATS,
            game_factory=partial(GlobalGameServer, airbus=[route]),
        )
        now = 100.0
        forbidden = {10954, 12507, 11348}

        def verify_saved(scene, coordinates):
            """Read the durable role location directly from SQLite.

            Args:
                scene: Expected scene and instance for the rider.
                coordinates: Expected safe coordinates.
            """
            with closing(web.connect()) as database:
                saved = database.execute(
                    "SELECT scene_class, scene_instance, x, y, z FROM global_roles WHERE character_id = ?", (role,)
                ).fetchone()
            self.assertEqual(tuple(saved), (scene.class_id, scene.instance, *coordinates))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: now
            self.take(client, 10003)
            role = self.create(client, "RoutePassenger")
            self.read_scene(client, role, class_id=origin.class_id)
            with closing(web.connect()) as database:
                database.execute(
                    "INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, 701, 3)", (role,)
                )
            client.send(10276, ACK)
            self.replies(client)
            report(client, 0, (0, 0, 0))
            self.assertEqual(self.take(client, 11348)[3], LINE)

            now = 101.0
            client.send(13018, integer(1, destination.class_id))
            report(client, 3, first_report)
            self.assertTrue(forbidden.isdisjoint(dict(self.replies(client))))
            client.send(13018, integer(1, middle.class_id))
            report(client, 3, first_report)
            self.assert_entry(client, role, middle, first_air, index=3, seamless=True)
            verify_saved(middle, first_safe)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: now
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            assert_game_config(self, client)
            self.assert_entry(client, role, middle, first_air, index=3, seamless=False)
            verify_saved(middle, first_safe)
            client.send(10276, ACK)
            self.replies(client)

            now = 102.0
            client.send(13018, integer(1, destination.class_id))
            report(client, 6, first_report)
            report(client, 7, second_air)
            self.assertTrue(forbidden.isdisjoint(dict(self.replies(client))))
            verify_saved(middle, first_safe)

            with closing(web.connect()) as database:
                database.execute(f"""
                    CREATE TRIGGER reject_airbus_second_boundary AFTER UPDATE OF scene_class ON global_roles
                    WHEN NEW.scene_class = {destination.class_id}
                    BEGIN SELECT RAISE(ABORT, 'reject second boundary'); END;
                """)
                try:
                    report(client, 6, second_air)
                    self.assertTrue(forbidden.isdisjoint(dict(self.replies(client))))
                    verify_saved(middle, first_safe)
                finally:
                    database.execute("DROP TRIGGER reject_airbus_second_boundary")

            report(client, 6, second_air)
            self.assert_entry(client, role, destination, second_air, index=6, seamless=True)
            verify_saved(destination, second_safe)
            client.send(10276, ACK)
            self.replies(client)

            now = 103.0
            report(client, 8, finish)
            report(client, TERMINAL, finish, line=TERMINAL)
            stop = self.take(client, 11348)
            self.assertEqual((stop[1], stop[2], stop[3], stop[4]), (role, 0, TERMINAL, TERMINAL))
            self.assertEqual(wire_coordinates(stop, 5), finish)
            self.take(client, 10049)
            verify_saved(destination, finish)
            self.replies(client)

            report(client, TERMINAL, finish, line=TERMINAL)
            self.assertEqual(self.replies(client), [])
            verify_saved(destination, finish)

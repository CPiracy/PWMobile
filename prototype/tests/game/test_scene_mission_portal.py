"""Exercise an authored mission portal over the ordinary Global TCP listener."""

import json
import struct
import unittest
from contextlib import ExitStack, closing
from functools import partial
from time import monotonic
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import blob, integer, scalar_fields

from pwm.game import local_party
from pwm.game.global_game import COPY_SCENE_PROGRESS, GlobalGameServer, Scene, SceneNpc, load_scene
from pwm.game.global_jump import departure_supported
from pwm.game.global_missions import MissionArea
from pwm.game.global_phoenix import DESTINATION, SOURCE
from pwm.game.navigation import PoleGrid


class SceneMissionPortalTest(unittest.TestCase):
    """Verify normal request dispatch, persistence, and scope of a scene portal."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_first_portal_on_profiled_ground_needs_no_initial_move(self):
        """Use a portal at spawn before the first movement saves an instance."""
        start, end = [0.25, 2.5, 0.25], [0.75, 2.5, 0.25]
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
        scene = Scene(
            9011,
            tuple(start),
            instance=7,
            ground=ground,
            require_ground_contact=True,
            mission_portal={"portal_id": 17, "mission_id": 7622, "source": start, "radius": 0.2, "destination": end},
        )
        quest = {
            "scene_class": 9011,
            "mission_id": 7622,
            "npc": {"data_id": 602, "position": start, "radius": 0.2},
            "action": {"position": end, "radius": 0.2, "requires_interaction": True},
            "turn_in_on_interaction": True,
            "silver": 11,
        }
        with (
            self.serve(scene, quest=quest) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "PortalAtSpawn")
            self.read_scene(client, role, class_id=scene.class_id)
            self.replies(client)
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(11257, integer(1, 7622))
            self.assertIn(10482, dict(self.replies(client)))
            client.send(11800, integer(1, 17))
            self.assertIn(12856, dict(self.replies(client)))
            saved = game.role("local", role)
            self.assertEqual((saved["scene_instance"], saved["x"]), (7, end[0]))

    def test_mission_portal_gates_transfer_and_restores_destination(self):
        """A valid request keeps the active mission and saves the new position."""
        scene_class, mission_id, portal_id = 9011, 7622, 17
        start, far, destination = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25), (1.25, 2.5, 0.25)
        request = integer(1, portal_id)
        mission = integer(1, mission_id)
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        (self.directory / "fixture.poles").write_bytes(
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3
        )
        profile_path = self.directory / "scene.json"
        ground_scene = {
            "class_id": scene_class,
            "spawn": start,
            "ground_poles": "fixture.poles",
            "require_ground_contact": True,
        }
        route = {
            "portal_id": portal_id,
            "mission_id": mission_id,
            "source": start,
            "radius": 0.2,
            "destination": destination,
        }
        quest = {
            "scene_class": scene_class,
            "mission_id": mission_id,
            "npc": {"data_id": 602, "position": list(start), "radius": 0.2},
            "action": {"position": list(destination), "radius": 0.2, "requires_interaction": True},
            "turn_in_on_interaction": True,
            "silver": 11,
        }

        def verify_no_transfer(client, database, cases):
            """Check that the rejected frames leave both the stream and SQLite unchanged."""
            before = tuple(database.iterdump())
            for label, payload in cases:
                with self.subTest(rejected=label):
                    client.send(11800, payload)
                    self.assertEqual(self.replies(client), [])
                    self.assertEqual(tuple(database.iterdump()), before)

        for configured in (False, True):
            with self.subTest(configured=configured):
                settings = ground_scene | ({"mission_portal": route} if configured else {})
                profile_path.write_text(json.dumps(settings), encoding="utf-8")
                scene = load_scene(profile_path)
                with (
                    self.serve(scene, quest=quest) as (web, game),
                    self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                    closing(web.connect()) as database,
                ):
                    self.take(client, 10003)
                    verify_no_transfer(client, database, (("no selected role", request),))
                    role_id = self.create(client, f"Portal{configured}")
                    self.assertEqual(self.read_scene(client, role_id, class_id=scene_class), start)
                    self.replies(client)
                    verify_no_transfer(client, database, (("scene unconfirmed", request),))
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    verify_no_transfer(client, database, (("mission absent", request),))
                    client.send(11257, mission)
                    self.assertIn(10482, [message for message, _ in self.replies(client)])
                    if not configured:
                        verify_no_transfer(client, database, (("no profile", request),))
                        continue

                    database.execute("UPDATE global_missions SET stage = 2 WHERE character_id = ?", (role_id,))
                    verify_no_transfer(client, database, (("objective already complete", request),))
                    database.execute("UPDATE global_missions SET stage = 1 WHERE character_id = ?", (role_id,))
                    verify_no_transfer(
                        client,
                        database,
                        (
                            ("unknown portal", integer(1, portal_id + 1)),
                            ("missing field", b""),
                            ("truncated varint", b"\x08"),
                            ("duplicate portal", request + request),
                            ("extra field", request + integer(2, 0)),
                            ("wrong wire type", blob(1, b"\x11")),
                        ),
                    )
                    client.send(13032, fixture.position(far))
                    self.assertEqual(self.replies(client), [])
                    verify_no_transfer(client, database, (("outside source", request),))
                    client.send(13032, fixture.position(start))
                    self.assertEqual(self.replies(client), [])

                    database.execute(
                        "CREATE TRIGGER reject_portal_write BEFORE UPDATE OF x ON global_roles "
                        "BEGIN SELECT RAISE(ABORT, 'fixture rejected position'); END"
                    )
                    verify_no_transfer(client, database, (("failed position write", request),))
                    database.execute("DROP TRIGGER reject_portal_write")
                    client.send(11800, request)
                    forced = integer(1, role_id) + fixture.position(destination, 2) + integer(5, 0) + integer(6, -1)
                    self.assertEqual(self.replies(client), [(12856, forced), (11804, integer(1, 2))])
                    saved = database.execute(
                        "SELECT scene_class, scene_instance, x, y, z FROM global_roles WHERE character_id = ?",
                        (role_id,),
                    ).fetchone()
                    self.assertEqual(tuple(saved), (scene_class, 1, *destination))
                    self.assertEqual(
                        database.execute(
                            "SELECT stage FROM global_missions WHERE character_id = ? AND mission_id = ?",
                            (role_id, mission_id),
                        ).fetchone()[0],
                        1,
                    )
                    self.assertIsNone(
                        database.execute(
                            "SELECT balance FROM global_wallet WHERE character_id = ?",
                            (role_id,),
                        ).fetchone()
                    )
                    verify_no_transfer(client, database, (("repeat at destination", request),))

                with (
                    self.serve(scene, quest=quest) as (web, game),
                    self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
                ):
                    self.take(client, 10003)
                    client.send(11271, integer(1, role_id))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role_id})
                    self.assertEqual(self.read_scene(client, role_id, class_id=scene_class), destination)

    def test_mission_portal_requires_shared_victory_and_copy_membership(self):
        """The second participant can use the door after another role wins the fight."""
        self.verify_shared_portals(after_victory=True)

    def test_intermediate_doors_require_one_defeat_in_an_active_copy(self):
        """Two doors unlock for members only while one of the two targets is down."""
        self.verify_shared_portals(after_victory=False)

    def test_intermediate_door_closes_at_the_deadline(self):
        """Refuse the same phase at the deadline even with a matching defeat count."""
        self.verify_shared_portals(after_victory=False, expire=True)

    def verify_shared_portals(self, *, after_victory, expire=False):
        """Check two routes at the same entrance across a server restart."""
        scene_id, exit_id, mission_id, portal_id = 9011, 9012, 7622, 17
        target, skill, reward = 8007010, 8007011, 8007012
        start, arrival = (0.25, 2.5, 0.25), (1.25, 2.5, 0.25)
        request = integer(1, portal_id)
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.5, 0.5, 10.0, 3, 1) + cell * 3)
        actors = (target,) if after_victory else (target, target + 1)
        personal, area_skill = target + 5, 73101
        gate = {"requires_clear": True} if after_victory else {"active_defeats": 1}
        route = {
            "portal_id": portal_id,
            "mission_id": mission_id,
            "source": list(start),
            "radius": 0.2,
            "destination": list(arrival),
            **gate,
        }
        other = (0.75, 2.5, 0.25)
        alternate = route | {"portal_id": portal_id + 1, "destination": list(other)}
        with self.assertRaises(ValueError):
            Scene(
                scene_id,
                start,
                ground=ground,
                copy_progress=True,
                copy_deadline=1100,
                exit_to=exit_id,
                mission_portal=[route, route],
            )
        copy = Scene(
            scene_id,
            start,
            ground=ground,
            require_ground_contact=True,
            exit_to=exit_id,
            copy_progress=True,
            copy_deadline=1100,
            mission_portal=[route, alternate],
            copy_reward={"role_ids": [1, 2], "item_id": reward, "quantity": 1},
            npcs=tuple(SceneNpc(actor, actor + 10, other, 1, 2) for actor in (*actors, personal)),
        )
        quest = {
            "scene_class": scene_id,
            "mission_id": mission_id,
            "npc": {"data_id": 602, "position": list(start), "radius": 0.2},
            "action": {"position": list(arrival), "radius": 0.2, "requires_interaction": True},
            "turn_in_on_interaction": True,
        }
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [
                {"scene_class": scene_id, "server_id": actor, "hp": 1, "shared_respawn_ms": 60_000} for actor in actors
            ],
            "skill_bar": [
                {
                    "profession": 1,
                    "known_skills": [area_skill],
                    "editable_slots": [1],
                    "attack_skills": {
                        str(area_skill): {"damage": 1, "radius": 3, "cooldown_ms": 1000, "area_radius": 1}
                    },
                }
            ],
        }
        combat["targets"].append({"scene_class": scene_id, "server_id": personal, "hp": 1})
        accounts = fixture.ACCOUNTS | {"visitor": "copy-portal-outsider-synthetic-test-key"}
        serve = partial(
            self.serve,
            copy,
            extra_scenes=(Scene(exit_id, start),),
            game_factory=partial(GlobalGameServer, scene_players=True),
            quest=quest,
            combat=combat,
            starting_stats=fixture.LAB_STARTING_STATS,
            accounts=accounts,
            bag={"slots": 1, "items": {str(reward): {"max_stack": 1, "bound": False}}},
        )

        def verify_door(client, role_id, expected, door=request):
            client.send(11800, door)
            packets = [(message, payload) for message, payload in self.replies(client) if message in (12856, 11804)]
            if expected != start:
                coordinates = fixture.position(expected, 2)
                forced = integer(1, role_id) + coordinates + integer(5, 0) + integer(6, -1)
                self.assertEqual(packets, [(12856, forced), (11804, integer(1, 2))])
            else:
                self.assertEqual(packets, [])
            with closing(web.connect()) as database:
                saved = database.execute(
                    """
                    SELECT scene_class, scene_instance, x, y, z FROM global_roles WHERE character_id = ?
                """,
                    (role_id,),
                ).fetchone()
                self.assertEqual(tuple(saved), (scene_id, copy.instance, *expected))

        with serve() as (web, game), ExitStack() as stack:
            web.clock = lambda: 1000
            clients = []
            for role_id, key in enumerate(accounts.values(), start=1):
                client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                clients.append(client)
                self.take(client, 10003)
                self.assertEqual(self.create(client, f"CopyPortal{role_id}"), role_id)
                self.assertEqual(self.read_scene(client, role_id, class_id=scene_id), start)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(11257, integer(1, mission_id))
                accepted = dict(self.replies(client))[10482]
                self.assertEqual(dict(scalar_fields(accepted))[2], 1)
            victor, member, visitor = clients
            attack = integer(1, skill) + integer(2, target)
            verify_door(member, 2, start)
            visitor.send(12890, integer(1, area_skill) + integer(2, personal))
            self.assertIn(10672, dict(self.replies(visitor)))
            self.assertEqual(game.group_copy_result("local", 1)["cleared"], 0)
            visitor.send(12890, attack)
            self.replies(visitor)
            verify_door(member, 2, start)
            self.assertEqual(game.group_copy_result("local", 1)["cleared"], 0)
            victor.send(12890, attack)
            for message, body in iter(victor.receive, None):
                if not after_victory and message == COPY_SCENE_PROGRESS:
                    self.assertEqual(dict(scalar_fields(body)), {1: 1, 2: 2, 3: scene_id, 4: 1100, 5: 0})
                    break
                if message == 11977:
                    self.assertTrue(after_victory)
                    remaining_ms = (copy.copy_deadline - web.clock()) * 1000
                    self.assertEqual(dict(scalar_fields(body)), {1: 1, 2: scene_id, 11: remaining_ms})
                    break
                if message == 1:
                    victor.send(2)
            else:
                self.fail("Disconnected before receiving the shared victory result")
            verify_door(visitor, 3, start)
            verify_door(visitor, 3, start, integer(1, portal_id + 1))
            verify_door(member, 2, start, integer(1, portal_id + 2))
            verify_door(member, 2, arrival)
            if expire:
                web.clock = lambda: copy.copy_deadline
                verify_door(victor, 1, start)
                return

        with serve() as (web, game):
            web.clock = lambda: 1000
            with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, 2))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: 2})
                self.assertEqual(self.read_scene(client, 2, class_id=scene_id), arrival)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, 1))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: 1})
                self.assertEqual(self.read_scene(client, 1, class_id=scene_id), start)
                client.send(10276, integer(1, 1))
                self.replies(client)
                verify_door(client, 1, other, integer(1, portal_id + 1))

    def test_shared_victory_portal_needs_an_explicit_roster_but_no_reward(self):
        """Use the authored readiness roster when the copy has no item reward."""
        start, arrival = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25)
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
        route = {
            "portal_id": 17,
            "mission_id": 7622,
            "source": list(start),
            "radius": 0.2,
            "destination": list(arrival),
            "requires_clear": True,
        }
        target = 8007010
        fields = dict(
            ground=ground, exit_to=SOURCE, mission_portal=route, npcs=(SceneNpc(target, target + 10, start, 1, 2),)
        )
        with self.assertRaises(ValueError):
            Scene(DESTINATION, start, **fields)
        with self.assertRaises(ValueError):
            Scene(
                DESTINATION,
                start,
                **(fields | {"mission_portal": route | {"requires_clear": 1}}),
                copy_progress=True,
                copy_deadline=1100,
            )
        for changes in (
            {"active_defeats": 0},
            {"requires_clear": False, "active_defeats": -1},
            {"requires_clear": False, "active_defeats": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                Scene(
                    DESTINATION,
                    start,
                    **(fields | {"mission_portal": route | changes}),
                    copy_progress=True,
                    copy_deadline=1100,
                )
        copy = Scene(DESTINATION, start, **fields, copy_progress=True, copy_deadline=1100)
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 8007011, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": DESTINATION, "server_id": target, "hp": 1, "shared_respawn_ms": 60_000}],
        }
        quest = {
            "scene_class": DESTINATION,
            "mission_id": route["mission_id"],
            "npc": {"data_id": 602, "position": list(start), "radius": 0.2},
            "action": {"position": list(arrival), "radius": 0.2},
        }
        options = dict(
            extra_scenes=(copy,), combat=combat, quest=quest, game_factory=partial(GlobalGameServer, scene_players=True)
        )
        with self.assertRaisesRegex(ValueError, "roster"):
            with self.serve(Scene(SOURCE, start, phoenix_readiness=True), **options):
                self.fail("The shared victory portal accepted an unspecified roster")
        source = Scene(SOURCE, start, phoenix_readiness=True, phoenix_admission_roles=(1, 2, 3))
        with self.serve(source, **options) as (_, game):
            self.assertEqual(game.scenes[DESTINATION].mission_portal.destination, arrival)
        gate = route | {"requires_clear": False, "active_defeats": 1}
        invalid = Scene(
            DESTINATION, start, **(fields | {"mission_portal": gate}), copy_progress=True, copy_deadline=1100
        )
        with self.assertRaisesRegex(ValueError, "remaining target"):
            with self.serve(source, **(options | {"extra_scenes": (invalid,)})):
                self.fail("An intermediate door cannot require victory over every target")

        live = Scene(SOURCE, start, phoenix_readiness=True, party_instance_size=3)
        ordinary = route | {"requires_clear": False, "portal_id": 18}
        both = Scene(
            DESTINATION,
            start,
            **(fields | {"mission_portal": [route, ordinary]}),
            copy_progress=True,
            copy_deadline=1100,
        )
        self.check_live_portal(live, both, quest, options | {"extra_scenes": (both,)})

    def check_live_portal(self, source, room, quest, options):
        """Check room membership again when a participant uses a victory portal."""
        accounts = fixture.ACCOUNTS | {"third": "portal-team-third-synthetic-key-001"}
        entries = tuple(zip(accounts, range(1, 4), strict=True))
        with self.serve(source, accounts=accounts, starting_stats=fixture.LAB_STARTING_STATS, **options) as (web, game):
            web.clock = lambda: 1000
            for account, role in entries:
                self.assertEqual(
                    game.create_role(account, f"Traveler{role}", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"],
                    role,
                )
            with web.transaction(write=True) as db:
                party = local_party.create(db, 1)
                for role in (2, 3):
                    local_party.join(db, role, party)
            self.assertTrue(game.persist_phoenix_admission(entries, room, ready_deadline=1050))
            with ExitStack() as stack:
                clients = []
                for role, key in enumerate(accounts.values(), 1):
                    client = stack.enter_context(self.connect(game, self.ticket(web, key)[1]))
                    clients.append(client)
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.assertEqual(self.read_scene(client, role, class_id=room.class_id), room.spawn)
                    client.send(10276, integer(1, 1))
                    self.replies(client)
                    client.send(11257, integer(1, quest["mission_id"]))
                    self.assertIn(10482, dict(self.replies(client)))
                leader, member, former = clients
                shared, ordinary = room.mission_portals
                portal = integer(1, shared.portal_id)
                member.send(11800, portal)
                self.assertNotIn(12856, dict(self.replies(member)))
                leader.send(12890, integer(1, 8007011) + integer(2, 8007010))
                self.replies(leader)
                with web.transaction(write=True) as db:
                    membership = local_party.party_for(db, 3)
                    local_party.leave(db, 3, party, membership["membership_id"])
                    local_party.join(db, 3, party)
                for route in (shared, ordinary):
                    former.send(11800, integer(1, route.portal_id))
                    self.assertNotIn(12856, dict(self.replies(former)), route.portal_id)
                member.send(11800, portal)
                self.assertIn(12856, dict(self.replies(member)))
                leader.send(11800, integer(1, ordinary.portal_id))
                self.assertIn(12856, dict(self.replies(leader)))
                for account, role in entries:
                    record = game.role(account, role)
                    expected = room.spawn if role == 3 else shared.destination
                    self.assertEqual(tuple(record[axis] for axis in "xyz"), expected)

    def test_ledge_departure_needs_unique_grounded_contact(self):
        """Reject reports that cannot identify the saved role's ledge surface."""
        upper, ledge = (0.25, 6.0, 0.25), (0.25, 5.75, 0.25)
        center = MissionArea(upper, 1.25)
        cases = (
            ("recognized ledge", ((600,),), ledge, (0.265625, 6.0, 0.25), center, True),
            ("different floor", ((600,), (625,)), ledge, (0.75, 6.25, 0.25), center, False),
            ("ambiguous floor", ((550, 600),), ledge, upper, center, False),
            ("unrecognized height", ((600,),), ledge, (0.25, 6.125, 0.25), center, False),
            ("unsupported origin", ((600,),), (0.25, 5.375, 0.25), upper, center, False),
            ("gap between endpoints", ((600,), (), (600,)), ledge, (1.25, 6.0, 0.25), center, False),
            ("outside departure", ((600,),), ledge, upper, MissionArea(ledge, 0.125), False),
        )
        for label, heights, origin, report, departure, allowed in cases:
            with self.subTest(case=label):
                grid = struct.pack("<4sI4fii", b"POLE", 2, 0.5, len(heights) * 0.5, 0.5, 0.0, len(heights), 1)
                for cell in heights:
                    grid += struct.pack("<IBB", 0, len(cell), 0)
                    grid += b"".join(struct.pack("<HH", top, top - 25) for top in cell)
                self.assertEqual(departure_supported(PoleGrid(grid), departure, origin, report), allowed)

        conditional_origin = (
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 0.0, 2, 1)
            + struct.pack("<IBBHHHH", 0, 1, 1, 600, 575, 620, 605)
            + struct.pack("<IBBHH", 0, 1, 0, 600, 575)
        )
        self.assertFalse(departure_supported(PoleGrid(conditional_origin), center, ledge, (0.75, 6.0, 0.25)))

    def test_portal_jump_and_reward_use_one_connection(self):
        """Start from a saved ledge, land, and grant the reward without relogging."""
        scene_class, first, second, portal, reward = 9431, 7431, 7432, 43, 28431
        lower, upper = (2.25, 2.5, 0.25), (0.25, 6.0, 0.25)
        ledge = (upper[0], 5.75, upper[2])
        spawn = (2.125, 2.5, 0.25)
        poles = self.directory / "portal-jump.poles"
        poles.write_bytes(
            struct.pack("<4sI4fii", b"POLE", 2, 0.5, 2.5, 0.5, 0.0, 5, 1)
            + struct.pack("<IBBHH", 0, 1, 0, 600, 550)
            + struct.pack("<IBB", 0, 0, 0) * 3
            + struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        )
        profile = self.directory / "portal-jump.json"
        profile.write_text(
            json.dumps(
                {
                    "class_id": scene_class,
                    "spawn": spawn,
                    "ground_poles": poles.name,
                    "require_ground_contact": True,
                    "practice_jump": True,
                    "mission_portal": {
                        "portal_id": portal,
                        "mission_id": first,
                        "source": lower,
                        "radius": 0.1,
                        "destination": upper,
                    },
                    "jump_landing": {
                        "mission_id": first,
                        "departure": upper,
                        "departure_radius": 0.375,
                        "landing": lower,
                        "landing_radius": 0.1,
                    },
                }
            ),
            encoding="utf-8",
        )
        scene = load_scene(profile)
        self.assertFalse(scene.accepts_move(upper, lower))
        quests = [
            {
                "scene_class": scene_class,
                "mission_id": first,
                "npc": {"data_id": 18431, "position": list(spawn), "radius": 0.1},
                "action": {"position": list(upper), "radius": 0.1, "requires_interaction": True},
                "turn_in_on_interaction": True,
                "auto_accept_next": second,
            },
            {
                "scene_class": scene_class,
                "mission_id": second,
                "npc": None,
                "turn_in_npc": {"data_id": 18432, "position": list(lower), "radius": 0.1},
                "prerequisite_id": first,
                "action": {"complete_on_accept": True},
                "items": [{"item_id": reward, "quantity": 1}],
            },
        ]
        bag = {"slots": 2, "items": {str(reward): {"max_stack": 12, "bound": True}}}
        phases = ((1, 1), (1, 2), (2, 1), (3, 1), (3, 2), (3, 3), (3, 4), (3, 5), (0, 0))
        takeoff = (upper[0] + 0.015625, upper[1], upper[2])
        points = (
            takeoff,
            takeoff,
            (0.75, 5.75, 0.25),
            (1.0, 5.25, 0.25),
            (1.25, 4.75, 0.25),
            (1.5, 4.25, 0.25),
            (2.25, 3.75, 0.25),
            lower,
            lower,
        )
        elapsed = (0, 0, 0.25, 0.375, 0.5, 0.625, 0.75, 0.78125, 0.90625)
        now = monotonic()

        def saved_state(database, role):
            """Read the persisted position, mission stages, and bag contents."""
            position = database.execute(
                "SELECT scene_class, scene_instance, x, y, z FROM global_roles WHERE character_id = ?",
                (role,),
            ).fetchone()
            missions = database.execute(
                "SELECT mission_id, stage FROM global_missions "
                "WHERE character_id = ? AND mission_id IN (?, ?) ORDER BY mission_id",
                (role, first, second),
            )
            items = database.execute(
                "SELECT item_id, quantity FROM global_bag WHERE character_id = ? ORDER BY item_id",
                (role,),
            )
            return tuple(position), [tuple(row) for row in missions], [tuple(row) for row in items]

        stages = [(first, 3), (second, 2)]
        expected = ((scene_class, 1, *lower), [(first, 3), (second, 3)], [(reward, 1)])
        serve = partial(
            self.serve, scene, quest=quests, bag=bag, game_factory=partial(GlobalGameServer, scene_players=True)
        )
        with (
            patch("pwm.game.global_game.monotonic", lambda: now),
            serve() as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as database,
        ):
            self.take(client, 10003)
            role = self.create(client, "PortalJumpReward")
            self.assertEqual(self.read_scene(client, role, class_id=scene_class), spawn)
            client.send(10276, integer(1, 1))
            initial_serial = self.take(client, 11804)[1]
            self.replies(client)

            client.send(11257, integer(1, first))
            self.assertIn(10482, [message for message, _ in self.replies(client)])
            client.send(13032, fixture.position(lower) + integer(4, 1) + integer(6, initial_serial))
            self.assertEqual(self.replies(client), [])
            self.assertEqual(saved_state(database, role), ((scene_class, 1, *lower), [(first, 1)], []))
            client.send(11800, integer(1, portal))
            forced = integer(1, role) + fixture.position(upper, 2) + integer(5, 0) + integer(6, -1)
            self.assertEqual(self.take_body(client, 12856), forced)
            serial = self.take(client, 11804)[1]
            self.assertNotEqual(serial, initial_serial)
            self.replies(client)
            self.assertEqual(saved_state(database, role), ((scene_class, 1, *upper), [(first, 1)], []))

            client.send(12040, integer(1, first) + integer(2, 0) + integer(3, 2))
            self.assertIn((12550, integer(1, first) + integer(2, 1)), self.replies(client))
            self.assertEqual(saved_state(database, role), ((scene_class, 1, *upper), stages, []))

            client.send(13032, fixture.position(ledge) + integer(4, 1) + integer(6, serial))
            self.assertNotIn(10049, [message for message, _ in self.replies(client)])
            self.assertEqual(saved_state(database, role), ((scene_class, 1, *ledge), stages, []))

            for index, ((times, section), xyz, seconds) in enumerate(zip(phases, points, elapsed, strict=True)):
                now += 0.125
                if index < 2:
                    motion = (0, 0, 0, index / 3)
                elif index == 7:
                    motion = (0, 0, 0, 0.03125)
                else:
                    motion = (0.25, 0, 0, 0.125)
                client.send(
                    12027,
                    integer(1, times)
                    + fixture.position(xyz, 2)
                    + fixture.position((27 + seconds,), 5)
                    + integer(6, section)
                    + fixture.position(motion, 7),
                )
                ack = dict(self.replies(client)).get(11101)
                self.assertIsNotNone(ack, (times, section))
                ack = dict(scalar_fields(ack))
                self.assertEqual((ack[1], ack[2], ack[7]), (role, times, section))
                if index >= 7:
                    self.assertEqual(
                        tuple(ack[tag] for tag in (3, 4, 5)), tuple(struct.pack("<f", axis) for axis in lower)
                    )
            self.assertEqual(saved_state(database, role), ((scene_class, 1, *ledge), stages, []))
            client.send(13032, fixture.position(lower) + integer(4, 1) + integer(6, serial))
            self.assertNotIn(10049, [message for message, _ in self.replies(client)])
            self.assertEqual(saved_state(database, role), ((scene_class, 1, *lower), stages, []))

            turn_in = integer(1, second)
            client.send(12895, turn_in)
            self.assertEqual(self.take(client, 12550), {1: second, 2: 1})
            self.replies(client)
            self.assertEqual(saved_state(database, role), expected)
            client.send(12895, turn_in)
            self.assertEqual(self.take(client, 12550), {1: second, 2: 0})
            self.replies(client)
            self.assertEqual(saved_state(database, role), expected)

        with (
            serve() as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            closing(web.connect()) as database,
        ):
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.assertEqual(self.read_scene(client, role, class_id=scene_class), lower)
            self.assertEqual(saved_state(database, role), expected)

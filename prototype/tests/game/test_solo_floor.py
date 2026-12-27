"""Check per-role floor progression on the local TCP listener."""

import json
import unittest
from contextlib import closing
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice
from protocol.examples import example_body
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc, load_scene
from pwm.game.global_inventory import add_items, load_bag
from pwm.game.global_solo_floor import Door, SoloFloor


def test_abyssal_reveals_only_an_earned_floor_prefix():
    """A later target cannot increase the record before the earlier fight."""
    from pwm.game.global_abyssal import cleared_floors, snapshot
    from pwm.protocol.catalog import command_type

    track = ((71, 114), (72, 115), (73, 116))
    assert cleared_floors(track, {72: 0}) == 0
    assert cleared_floors(track, {71: 0, 72: 1, 73: 0}) == 1
    assert cleared_floors(track, dict.fromkeys((71, 72, 73), 0)) == 3
    reply = command_type(10606).FromString(snapshot(114, active=True, floor=2, cleared=1, events=(114, 115)))
    assert (reply.f2, reply.f3) == (2, 1)
    assert [(row.f1, row.f2) for row in reply.f4] == [(1, 114), (2, 115)]


class SoloFloorTest(unittest.TestCase):
    """Two clients share a map layout but never share completion."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def floor_server(self, *, first_door_deadline=None):
        """Configure two different destinations with identical spawn coordinates."""
        point = fixture.SPAWN
        doors = [
            {"scene_class": scene, "object_id": obj, "data_id": obj + 100, "position": list(point)}
            for scene, obj in ((3552, 901), (3557, 902))
        ]
        first = Scene(
            3551,
            point,
            exit_to=6,
            instance=37,
            copy_deadline=1100,
            solo_floor={"layer": 1, "region": 1, "boss_id": 7001, "doors": doors},
            npcs=(SceneNpc(7001, 702, point, 1, 2),),
        )
        after = [
            Scene(
                key,
                point,
                instance=key,
                exit_to=6,
                solo_floor={"layer": 2, "region": region},
                copy_deadline=first_door_deadline if key == 3552 else None,
            )
            for key, region in ((3552, 2), (3557, 7))
        ]
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 7002, "min_level": 1, "damage": 1, "radius": 3, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 3551, "server_id": 7001, "hp": 1}],
        }
        return self.serve(
            first,
            extra_scenes=(Scene(6, point), *after),
            combat=combat,
            game_factory=partial(GlobalGameServer, scene_players=True),
            starting_stats=fixture.LAB_STARTING_STATS,
        )

    def acknowledge(self, client, layer, region):
        """Check activation after the client acknowledges the assigned scene."""
        client.send(10276, integer(1, 1))
        packets = dict(self.replies(client))
        self.assertNotIn(12507, packets)
        fight = dict(scalar_fields(packets[10044]))[2]
        self.assertEqual(dict(scalar_fields(fight)), {1: layer, 3: region})
        return packets

    def test_season_uses_ranking_table_keys_for_the_current_level(self):
        floor = SoloFloor(1, 3, season_id=10)
        for level, rank in ((119, 2), (199, 2), (200, 3), (699, 7), (700, 8), (799, 8)):
            with self.subTest(level=level):
                self.assertEqual(dict(scalar_fields(floor.season_snapshot(level)))[5], rank)

    def test_city_announces_only_a_unique_active_season_to_eligible_roles(self):
        """Supply both empty records for a fresh Challenge without moving on the rank request."""
        for index, (level, now, regions, visible) in enumerate(
            (
                (119, 1099, (3,), True),
                (118, 1099, (3,), False),
                (119, 1100, (3,), False),
                (119, 1099, (2, 3), False),
            )
        ):
            self.database = self.directory / f"season-{index}.sqlite3"
            floors = [
                Scene(
                    3550 + region,
                    fixture.SPAWN,
                    exit_to=6,
                    instance=37,
                    copy_deadline=1100,
                    solo_floor={"layer": 1, "region": region, "season_id": 10},
                )
                for region in regions
            ]
            with (
                self.subTest(level=level, now=now, regions=regions),
                self.serve(Scene(6, fixture.SPAWN), extra_scenes=floors, starting_stats=fixture.LAB_STARTING_STATS) as (
                    web,
                    game,
                ),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = lambda: now
                self.take(client, 10003)
                role = self.create(client, "Season")
                self.read_scene(client, role, class_id=6)
                with closing(web.connect()) as db, db:
                    db.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (level, role))
                client.send(10276, integer(1, 1))
                updates = [body for message, body in self.replies(client) if message == 10044]
                if not visible:
                    self.assertEqual(updates, [])
                    continue
                self.assertEqual(updates, [example_body(10044, "fresh_season")])
                self.assertEqual(
                    dict(scalar_fields(updates[0])),
                    {
                        1: 18,
                        2: integer(1, 0),
                        3: integer(1, 0),
                        4: 10,
                        5: 2,
                        6: 0,
                    },
                )
                client.send(12933, example_body(12933, "rankings"))
                self.assertNotIn(10954, dict(self.replies(client)))
                client.send(12933, example_body(12933, "challenge"))
                entry = dict(scalar_fields(dict(self.replies(client))[10954]))
                self.assertEqual((entry[1], entry[2], entry[5]), (3553, 37, role))

    def test_season_cutover_selects_the_same_floor_for_announcement_and_challenge(self):
        """Ignore future rooms and switch assignments exactly at the first closing time."""
        floors = [
            Scene(
                3550 + region,
                fixture.SPAWN,
                exit_to=6,
                instance=37,
                copy_deadline=start + 100,
                solo_floor={"layer": 1, "region": region, "season_id": season, "season_start": start},
            )
            for region, season, start in ((3, 10, 1000), (5, 11, 1100))
        ]
        for now, expected in ((999, None), (1000, (10, 3553)), (1099, (10, 3553)), (1100, (11, 3555)), (1200, None)):
            self.database = self.directory / f"cutover-{now}.sqlite3"
            with (
                self.subTest(now=now),
                self.serve(Scene(6, fixture.SPAWN), extra_scenes=floors, starting_stats=fixture.LAB_STARTING_STATS) as (
                    web,
                    game,
                ),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = lambda: now
                self.take(client, 10003)
                role = self.create(client, "SeasonSwitch")
                self.read_scene(client, role, class_id=6)
                with closing(web.connect()) as db, db:
                    db.execute("UPDATE global_role_stats SET level = 119 WHERE character_id = ?", (role,))
                client.send(10276, integer(1, 1))
                updates = dict(self.replies(client))
                client.send(12933, example_body(12933, "challenge"))
                replies = dict(self.replies(client))
                if expected is None:
                    self.assertNotIn(10044, updates)
                    self.assertNotIn(10954, replies)
                else:
                    self.assertEqual(
                        (dict(scalar_fields(updates[10044]))[4], dict(scalar_fields(replies[10954]))[1]), expected
                    )

    def test_invalid_season_windows_are_rejected_at_configuration_time(self):
        for start, season in ((0, 10), (True, 10), (1000, None), (1100, 10), (1101, 10)):
            with self.subTest(start=start, season=season), self.assertRaises(ValueError):
                Scene(
                    3553,
                    fixture.SPAWN,
                    exit_to=6,
                    copy_deadline=1100,
                    solo_floor={"layer": 1, "region": 3, "season_id": season, "season_start": start},
                )

    def test_abyssal_start_requires_an_explicit_timed_private_assignment(self):
        """Keep unrelated rooms and shared progress out of the first-floor route."""
        profile = dict(class_id=3503, spawn=fixture.SPAWN, exit_to=6, abyssal_start=True, copy_deadline=1100)
        for override in (
            {"class_id": 3500},
            {"class_id": 3507},
            {"abyssal_start": 1},
            {"copy_deadline": None},
            {"copy_progress": True},
            {"exit_to": 3503},
            {"solo_floor": {"layer": 1, "region": 3}},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                Scene(**(profile | override))

    def test_abyssal_start_scene_requires_an_enabled_room_with_a_return_route(self):
        """Reject incorrect room references before opening the game listener."""
        for value in (True, 3501.0, "3501", 3500, 3507):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Scene(6, fixture.SPAWN, abyssal_start_scene=value)
        city = Scene(6, fixture.SPAWN, abyssal_start_scene=3501)
        other_city = Scene(11, fixture.SPAWN)
        disabled = Scene(3501, fixture.SPAWN, exit_to=6)
        wrong_return = Scene(3501, fixture.SPAWN, exit_to=11, abyssal_start=True, copy_deadline=1100)
        for rooms in ((), (disabled,), (wrong_return,)):
            with self.subTest(rooms=rooms), self.assertRaisesRegex(ValueError, "Abyssal start scene"):
                with self.serve(city, extra_scenes=(other_city, *rooms)):
                    self.fail("Invalid Abyssal configuration started the server")

    def test_abyssal_entry_uses_only_the_assigned_first_floor(self):
        """Check city, level, floor, rollback, instance, return and deadline together."""
        city = Scene(6, fixture.SPAWN)
        zone = Scene(3503, fixture.SPAWN, instance=72, exit_to=6, abyssal_start=True, copy_deadline=1100)
        alternate = Scene(3506, fixture.SPAWN, exit_to=6, abyssal_start=True, copy_deadline=1001)
        now = 1000
        with (
            self.serve(city, extra_scenes=(zone, alternate), starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: now
            self.take(client, 10003)
            role = self.create(client, "Voyager")
            self.read_scene(client, role, class_id=6)

            def acknowledge():
                client.send(10276, integer(1, 1))
                self.replies(client)

            def enter(body):
                client.send(12052, body)
                return dict(self.replies(client)).get(10954)

            acknowledge()
            first = example_body(12052, "first_layer")
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 99")
            self.assertIsNone(enter(first))
            now = 1001
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 98")
            self.assertIsNone(enter(first))
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 99")
            for invalid in (b"", first * 2, integer(1, 0), integer(1, 2), integer(1, 3503), integer(2, 1)):
                self.assertIsNone(enter(invalid))
            with closing(web.connect()) as db, db:
                db.execute("""CREATE TRIGGER reject_abyss BEFORE UPDATE OF scene_class ON global_roles
                              WHEN NEW.scene_class = 3503 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
            self.assertIsNone(enter(first))
            self.assertEqual(game.role("local", role)["scene_class"], 6)
            with closing(web.connect()) as db, db:
                db.execute("DROP TRIGGER reject_abyss")
            entry = dict(scalar_fields(enter(first)))
            self.assertEqual((entry[1], entry[2], entry[5]), (3503, 72, role))
            acknowledge()
            self.assertIsNone(enter(first))
            client.send(10449, example_body(10449, "leave"))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 6)
            acknowledge()
            now = 1100
            self.assertIsNone(enter(first))
            self.assertEqual(game.role("local", role)["scene_class"], 6)

    def test_abyssal_explore_announces_and_atomically_spends_the_configured_key(self):
        """Check the client config, denied admission, rollback and a single successful charge."""
        key = 2111
        city = Scene(6, fixture.SPAWN)
        zone = Scene(
            3503,
            fixture.SPAWN,
            instance=72,
            exit_to=6,
            abyssal_start=True,
            copy_deadline=1100,
            abyssal_ticket_item=key,
        )
        bag = {"slots": 2, "items": {str(key): {"max_stack": 10, "bound": True}}}
        with (
            self.serve(city, extra_scenes=(zone,), starting_stats=fixture.LAB_STARTING_STATS, bag=bag) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: 1000
            self.take(client, 10003)
            role = self.create(client, "Explore")
            self.read_scene(client, role, class_id=6, config={587: 0, 1911: 1, 1912: key})
            client.send(10276, integer(1, 1))
            self.replies(client)
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 99 WHERE character_id = ?", (role,))
            request = example_body(12052, "first_layer")
            client.send(12052, request)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as db, db:
                add_items(db, role, game.bag, key, 2)
                db.execute("""CREATE TRIGGER reject_explore BEFORE UPDATE OF scene_class ON global_roles
                              WHEN NEW.scene_class = 3503 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
            client.send(12052, request)
            replies = dict(self.replies(client))
            self.assertNotIn(10954, replies)
            self.assertNotIn(10408, replies)
            self.assertEqual(game.role("local", role)["scene_class"], 6)
            with closing(web.connect()) as db, db:
                self.assertEqual(load_bag(db, role)[0].quantity, 2)
                db.execute("DROP TRIGGER reject_explore")
            client.send(12052, request)
            replies = dict(self.replies(client))
            entry = dict(scalar_fields(replies[10954]))
            self.assertEqual((entry[1], entry[2], entry[5]), (3503, 72, role))
            self.assertIn(10408, replies)
            client.send(12052, request)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as db:
                self.assertEqual(load_bag(db, role)[0].quantity, 1)

    def test_selected_abyssal_floor_restores_its_event_and_accepts_a_free_repeat(self):
        """Keep the chosen room through admission, restart and free re-entry."""
        profile = self.directory / "city.json"
        profile.write_text(
            json.dumps({"class_id": 6, "spawn": fixture.SPAWN, "abyssal_start_scene": 3501}), encoding="utf-8"
        )
        city = load_scene(profile)
        floor = Scene(
            3501,
            (48, 12, 64),
            instance=72,
            exit_to=6,
            abyssal_start=True,
            copy_deadline=1100,
            abyssal_ticket_item=2111,
            abyssal_event_id=2,
        )
        alternate = Scene(
            3502,
            fixture.SPAWN,
            instance=67,
            exit_to=6,
            abyssal_start=True,
            copy_deadline=1200,
            abyssal_ticket_item=2111,
            abyssal_event_id=1707,
        )
        serve = partial(
            self.serve,
            city,
            extra_scenes=(alternate, floor),
            starting_stats=fixture.LAB_STARTING_STATS,
            bag={"slots": 2, "items": {"2111": {"max_stack": 10, "bound": True}}},
        )

        def acknowledge(client, active=False, explored=False):
            """Verify the active floor and the independent list of explored floors."""
            client.send(10276, integer(1, 1))
            fields = dict(scalar_fields(dict(self.replies(client))[10606]))
            self.assertEqual((fields[1], fields[2], fields[3]), (0, int(active), 0))
            if explored:
                self.assertEqual(dict(scalar_fields(fields[4])), {1: 1, 2: 2})
            else:
                self.assertNotIn(4, fields)

        role = None
        for expected, retry_leave in ((city, False), (floor, True), (city, False), (floor, False)):
            with (
                patch("pwm.game.global_game.record") as events,
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = lambda: 1000
                self.take(client, 10003)
                fresh = role is None
                if fresh:
                    role = self.create(client, "Explorer")
                else:
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                position = self.read_scene(
                    client, role, 1 if fresh else 99, class_id=expected.class_id, config={587: 0, 1911: 1, 1912: 2111}
                )
                acknowledge(client, active=expected is floor, explored=not fresh)
                if expected is floor:
                    self.assertEqual(game.role("local", role)["scene_instance"], 72)
                    self.assertEqual(position, floor.spawn)
                    if retry_leave:
                        with closing(web.connect()) as db, db:
                            db.execute("DROP TRIGGER reject_phase_leave")
                        client.send(10449, b"")
                        entry = dict(scalar_fields(dict(self.replies(client))[10954]))
                        self.assertEqual((entry[1], entry[2]), (6, 1))
                        acknowledge(client, explored=True)
                    else:
                        client.send(10449, b"")
                        self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 6)
                        web.clock = lambda: 1100
                        acknowledge(client)
                        client.send(12052, integer(1, 1))
                        self.assertNotIn(10954, dict(self.replies(client)))
                        self.assertEqual(game.role("local", role)["scene_class"], 6)
                    continue
                if not fresh:
                    with self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as other:
                        self.take(other, 10003)
                        other_role = self.create(other, "AnotherExplorer")
                        self.read_scene(other, other_role, class_id=6, config={587: 0, 1911: 1, 1912: 2111})
                        acknowledge(other)
                        with closing(web.connect()) as db, db:
                            db.execute("UPDATE global_role_stats SET level=99 WHERE character_id=?", (other_role,))
                        other.send(12052, integer(1, 1))
                        self.assertNotIn(10954, dict(self.replies(other)))
                if fresh:
                    with closing(web.connect()) as db, db:
                        db.execute("UPDATE global_role_stats SET level=99 WHERE character_id=?", (role,))
                        add_items(db, role, game.bag, 2111, 1)
                        db.execute("""CREATE TRIGGER reject_phase_entry BEFORE UPDATE OF scene_class ON global_roles
                                      WHEN NEW.scene_class = 3501 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
                    client.send(12052, integer(1, 1))
                    failure = dict(self.replies(client))
                    self.assertTrue({10408, 10606, 10954}.isdisjoint(failure))
                    self.assertFalse(any(c.args[0] == "game_floor_admitted" for c in events.call_args_list))
                    with closing(web.connect()) as db, db:
                        self.assertEqual(load_bag(db, role)[0].quantity, 1)
                        db.execute("DROP TRIGGER reject_phase_entry")
                client.send(12052, integer(1, 1))
                packets = dict(self.replies(client))
                entry = dict(scalar_fields(packets[10954]))
                self.assertEqual((entry[1], entry[2]), (3501, 72))
                self.assertEqual(10408 in packets, fresh)
                admitted = [c.kwargs for c in events.call_args_list if c.args[0] == "game_floor_admitted"]
                self.assertEqual(len(admitted), 1)
                self.assertEqual(admitted[0]["request"], 12052)
                self.assertEqual(admitted[0]["event_id"], 2)
                self.assertEqual(admitted[0]["instance"], entry[2])
                self.assertEqual(admitted[0]["destination"], entry[1])
                self.assertEqual(admitted[0]["source"], 6)
                self.assertEqual(admitted[0]["spent_key"], fresh)
                self.assertIsNone(admitted[0]["surfaces"])
                self.assertNotIn(10606, packets)
                acknowledge(client, active=True, explored=True)
                with closing(web.connect()) as db:
                    self.assertFalse(load_bag(db, role))
                if fresh:
                    with closing(web.connect()) as db, db:
                        db.execute("""CREATE TRIGGER reject_phase_leave BEFORE UPDATE OF scene_class ON global_roles
                                      WHEN OLD.scene_class = 3501 AND NEW.scene_class = 6
                                      BEGIN SELECT RAISE(ABORT, 'busy'); END""")
                    client.send(10449, b"")
                    self.assertTrue({10408, 10606, 10954}.isdisjoint(dict(self.replies(client))))
                    saved = game.role("local", role)
                    self.assertEqual((saved["scene_class"], saved["scene_instance"]), (3501, 72))
                    self.assertEqual(tuple(saved[axis] for axis in "xyz"), floor.spawn)
                    with closing(web.connect()) as db:
                        self.assertFalse(load_bag(db, role))

    def test_enter_from_city_checks_level_deadline_and_personal_assignment(self):
        """Start at the authored first floor and reopen only while the event is active."""
        city = Scene(6, fixture.SPAWN)
        water = Scene(
            3553, fixture.SPAWN, instance=37, exit_to=6, copy_deadline=1100, solo_floor={"layer": 1, "region": 3}
        )
        now = 1000
        with (
            self.serve(
                city,
                extra_scenes=(water,),
                starting_stats=fixture.LAB_STARTING_STATS,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: now
            self.take(client, 10003)
            role = self.create(client, "Brook")
            self.read_scene(client, role, class_id=6)
            client.send(10276, integer(1, 1))
            self.replies(client)

            def request(payload):
                """Return only the scene assigned by this event request."""
                client.send(12933, payload)
                return dict(self.replies(client)).get(10954)

            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 118")
            start = integer(1, 0)
            self.assertIsNone(request(start))
            with closing(web.connect()) as db, db:
                db.execute("UPDATE global_role_stats SET level = 119")
            for invalid in (b"", start + start, start + integer(2, 1), integer(1, 1) + integer(2, 0)):
                self.assertIsNone(request(invalid))
            with closing(web.connect()) as db, db:
                db.execute("""CREATE TRIGGER reject_start BEFORE UPDATE OF scene_class ON global_roles
                              WHEN NEW.scene_class = 3553 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
            self.assertIsNone(request(start))
            self.assertEqual(game.role("local", role)["scene_class"], 6)
            with closing(web.connect()) as db, db:
                db.execute("DROP TRIGGER reject_start")
            scene = dict(scalar_fields(request(start)))
            self.assertEqual((scene[1], scene[2], scene[5]), (3553, 37, role))
            self.acknowledge(client, 1, 3)
            self.assertIsNone(request(start))
            client.send(10449, b"")
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 6)
            client.send(10276, integer(1, 1))
            self.replies(client)
            now = 1100
            self.assertIsNone(request(start))
            self.assertEqual(game.role("local", role)["scene_class"], 6)

    def test_event_routes_each_configured_region_and_refuses_ambiguous_starts(self):
        """Check every first-floor mapping without letting dictionary order choose the region."""
        city = Scene(6, fixture.SPAWN)
        floors = [
            Scene(
                3550 + region,
                fixture.SPAWN,
                instance=37,
                exit_to=6,
                copy_deadline=1100,
                solo_floor={"layer": 1, "region": region},
            )
            for region in range(1, 8)
        ]
        expired = Scene(3552, fixture.SPAWN, exit_to=6, copy_deadline=1000, solo_floor={"layer": 1, "region": 2})
        cases = [((floor,), floor) for floor in floors] + [(tuple(floors), None), ((expired, floors[0]), floors[0])]
        for index, (choices, expected) in enumerate(cases):
            self.database = self.directory / f"region-{index}.sqlite3"
            with (
                self.subTest(choices=[floor.class_id for floor in choices]),
                self.serve(
                    city,
                    extra_scenes=choices,
                    starting_stats=fixture.LAB_STARTING_STATS,
                    game_factory=partial(GlobalGameServer, scene_players=True),
                ) as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = lambda: 1000
                self.take(client, 10003)
                role = self.create(client, "Lake")
                self.read_scene(client, role, class_id=6)
                client.send(10276, integer(1, 1))
                self.replies(client)
                with closing(web.connect()) as db, db:
                    db.execute("UPDATE global_role_stats SET level = 119")
                client.send(12933, example_body(12933, "challenge"))
                packets = dict(self.replies(client))
                if expected is None:
                    self.assertNotIn(10954, packets)
                    self.assertEqual(game.role("local", role)["scene_class"], 6)
                else:
                    self.assertEqual(dict(scalar_fields(packets[10954]))[1], expected.class_id)
                    self.acknowledge(client, 1, expected.solo_floor.region)

    def test_choice_is_personal_and_restored_after_restart(self):
        """Gate both routes, reject malformed selections and persist only the chosen one."""
        choose = integer(1, 1)
        attack = integer(1, 7002) + integer(2, 7001)
        with (
            self.floor_server() as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as a,
            self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as b,
        ):
            web.clock = lambda: 1000
            for client, name in ((a, "Teal"), (b, "Amber")):
                self.take(client, 10003)
                role = self.create(client, name)
                self.read_scene(client, role, class_id=3551)
                view = self.acknowledge(client, 1, 1)
                self.assertNotIn(10358, view)
                self.assertEqual(view[10044], example_body(10044, "first_floor"))
            a.send(12933, example_body(12933, "first_door"))
            self.assertNotIn(10954, dict(self.replies(a)))
            a.send(12890, attack)
            packets = self.replies(a)
            doors = dict(packets)[10358]
            self.assertEqual(doors, example_body(10358, "two_destinations"))
            actors = [dict(scalar_fields(dict(scalar_fields(body))[1])) for msg, body in packets if msg == 10870]
            self.assertEqual([(actor[1], actor[2]) for actor in actors], [(901, 1001), (902, 1002)])
            self.assertEqual([(i, dict(scalar_fields(body))[1]) for i, body in scalar_fields(doors)], [(1, 2), (2, 7)])
            b.send(12933, choose + integer(2, 0))
            self.assertNotIn(10954, dict(self.replies(b)))
            b.send(12890, attack)
            self.assertIn(10358, dict(self.replies(b)))
            for invalid in (choose, choose + integer(2, 2), choose + integer(2, 0) * 2, integer(1, 2) + integer(2, 0)):
                a.send(12933, invalid)
                self.assertNotIn(10954, dict(self.replies(a)))
            with closing(web.connect()) as db:
                db.execute("""CREATE TRIGGER reject_floor BEFORE UPDATE OF scene_class ON global_roles
                              WHEN NEW.scene_class = 3552 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
                a.send(12933, example_body(12933, "first_door"))
                self.assertNotIn(10954, dict(self.replies(a)))
                self.assertEqual(game.role("local", 1)["scene_class"], 3551)
                db.execute("DROP TRIGGER reject_floor")
            a.send(12933, example_body(12933, "first_door_reordered"))
            self.assertEqual(dict(scalar_fields(dict(self.replies(a))[10954]))[1], 3552)
            self.assertNotIn(10358, self.acknowledge(a, 2, 2))
        with self.floor_server() as (web, game):
            web.clock = lambda: 1101
            for key, role, scene, region in ((fixture.TEST_KEY, 1, 3552, 2), (fixture.OTHER_KEY, 2, 3551, 1)):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.take(client, 12354)
                    self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], scene)
                    view = self.acknowledge(client, 2 if role == 1 else 1, region)
                    if role == 2:
                        self.assertEqual(view[10358], doors)
                        client.send(12933, example_body(12933, "second_door_packed"))
                        self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 3557)
                        self.acknowledge(client, 2, 7)
                    client.send(10449)
                    self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 6)

    def test_expired_destination_leaves_the_other_door_available(self):
        """Keep a cleared floor when the selected destination closes before the click."""
        with (
            self.floor_server(first_door_deadline=1050) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: 1049
            self.take(client, 10003)
            role = self.create(client, "Crosswind")
            self.read_scene(client, role, class_id=3551)
            self.acknowledge(client, 1, 1)
            client.send(12890, integer(1, 7002) + integer(2, 7001))
            self.assertIn(10358, dict(self.replies(client)))
            web.clock = lambda: 1050
            client.send(12933, example_body(12933, "first_door_reordered"))
            self.assertNotIn(10954, dict(self.replies(client)))
            saved = game.role("local", role)
            self.assertEqual((saved["scene_class"], saved["scene_instance"]), (3551, 37))
            client.send(12933, example_body(12933, "second_door_packed_reordered"))
            entry = dict(scalar_fields(dict(self.replies(client))[10954]))
            self.assertEqual((entry[1], entry[2], entry[5]), (3557, 3557, role))
            self.acknowledge(client, 2, 7)
            client.send(10449)
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 6)

    def test_victory_before_deadline_retains_only_an_open_destination(self):
        """Keep the earned choice when the fight and first destination expire together."""
        with (
            self.floor_server(first_door_deadline=1100) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: 1099
            self.take(client, 10003)
            role = self.create(client, "LateChoice")
            self.read_scene(client, role, class_id=3551)
            self.acknowledge(client, 1, 1)
            client.send(12890, integer(1, 7002) + integer(2, 7001))
            self.assertIn(10358, dict(self.replies(client)))
            web.clock = lambda: 1100
            client.send(12933, example_body(12933, "first_door"))
            self.assertNotIn(10954, dict(self.replies(client)))
            saved = game.role("local", role)
            self.assertEqual((saved["scene_class"], saved["scene_instance"]), (3551, 37))
            choice = example_body(12933, "second_door_packed_reordered")
            client.send(12933, choice)
            entry = dict(scalar_fields(dict(self.replies(client))[10954]))
            self.assertEqual((entry[1], entry[2], entry[5]), (3557, 3557, role))
            self.acknowledge(client, 2, 7)
            client.send(12933, choice)
            self.assertNotIn(10954, dict(self.replies(client)))
            client.send(10449)
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10954]))[1], 6)

    def test_expired_floor_does_not_open_for_a_late_defeat(self):
        """Refuse the hit at the deadline before damage is saved."""
        with self.floor_server() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: 1099
            self.take(client, 10003)
            role = self.create(client, "Tempo")
            self.read_scene(client, role, class_id=3551)
            self.acknowledge(client, 1, 1)
            web.clock = lambda: 1100
            client.send(12890, integer(1, 7002) + integer(2, 7001))
            self.assertNotIn(10358, dict(self.replies(client)))
            client.send(12933, integer(1, 1) + integer(2, 1))
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM global_combat_targets").fetchone()[0], 0)

    def test_door_fields_can_arrive_in_either_order_but_only_one_index_is_allowed(self):
        """Keep routing stable across equivalent encodings of the same request."""
        doors = (Door(3552, 901, fixture.SPAWN, 1001), Door(3557, 902, fixture.SPAWN, 1002))
        floor = SoloFloor(1, 1, 7001, doors)
        for case, index in (
            ("first_door", 0),
            ("second_door_packed", 1),
            ("first_door_reordered", 0),
            ("second_door_packed_reordered", 1),
        ):
            with self.subTest(case=case):
                self.assertEqual(floor.choose(example_body(12933, case)), doors[index])
        for payload in (
            example_body(12933, "multiple_door_choices"),
            bytes.fromhex("08 01 12 00"),
            bytes.fromhex("08 01 12 01 80"),
            bytes.fromhex("08 01 10 01 12 01 01"),
            bytes.fromhex("08 01 08 01 10 00"),
            bytes.fromhex("08 01 15 00 00 00 00"),
        ):
            with self.subTest(payload=payload.hex()):
                self.assertIsNone(floor.choose(payload))

    def test_invalid_floor_never_advertises_incomplete_routes(self):
        """Reject ambiguous objects and routes past the final layer at startup."""
        point = fixture.SPAWN
        doors = [
            {"scene_class": scene, "object_id": obj, "data_id": obj + 100, "position": list(point)}
            for scene, obj in ((3552, 901), (3557, 902))
        ]
        floor = {"layer": 1, "region": 1, "boss_id": 7001, "doors": doors}
        for change in (
            {"layer": 50},
            {"layer": True},
            {"region": 8},
            {"doors": [doors[0]]},
            {"doors": [doors[0], doors[0]]},
            {"boss_id": False},
            {"doors": [{}, {}]},
            {"doors": [doors[0], doors[1] | {"position": [1, 2]}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Scene(3551, point, exit_to=6, copy_deadline=1100, solo_floor=floor | change)

    def test_typed_routes_obey_the_same_limits(self):
        """Reject invalid profiles built in memory as well as from JSON."""
        doors = tuple(Door(3552, obj, fixture.SPAWN, 880) for obj in (801, 802, 803))
        with self.assertRaises(ValueError):
            SoloFloor(2, 1, 7001, doors)
        with self.assertRaises(ValueError):
            SoloFloor(50, 1, 7001, doors[:2])

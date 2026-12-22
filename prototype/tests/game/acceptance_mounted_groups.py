"""Exercise the mounted group's normal readiness, room isolation and personal returns."""

import struct
from contextlib import ExitStack
from functools import partial

import test_tcp_instance_signal as party_fixture
from acceptance_profile import load_profile, serve_profile
from acceptance_starts import acceptance_connection
from protocol.fixture_fields import integer, scalar_fields
from sqlalchemy import select
from test_global_game import position

from pwm.db import roles, visits
from pwm.game import local_party
from pwm.game.global_phoenix import ANSWER, DESTINATION, OPEN, OPEN_PAYLOAD, SOURCE, VIEW
from pwm.game.navigation import wire_height


def test_mounted_group_admissions_and_returns(tmp_path):
    """Use the real mounted profile with six synthetic characters and independent visits."""
    profile = load_profile()
    files, _, primary, options = profile
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    source, room = scenes[SOURCE], scenes[DESTINATION]
    assert source.phoenix_readiness and source.party_instance_size == 3
    assert source.phoenix_min_level == 15 and not source.phoenix_admission_roles
    assert room.exit_to == source.class_id and source.require_ground_contact and room.require_ground_contact
    accounts = {f"mounted-{role}": f"synthetic-mounted-group-account-{role}-key" for role in range(1, 7)}
    entries = dict(enumerate(accounts, 1))
    groups = ((1, 2, 3), (4, 5, 6))
    case = party_fixture.TcpInstanceSignalTest()
    path = tmp_path / "mounted-groups.sqlite3"
    serve = partial(serve_profile, profile, path, accounts)

    def nearby_points(scene):
        """Build six distinct representable points and check their short paths from spawn."""
        x, y, z = scene.spawn
        points = {}
        for role, (dx, dz) in enumerate(
            ((-0.125, -0.125), (-0.125, 0), (-0.125, 0.125), (0.125, -0.125), (0.125, 0), (0.125, 0.125)), 1
        ):
            point = tuple(map(wire_height, (x + dx, y, z + dz)))
            assert scene.accepts_entry_position(point, scene.ground_profile)
            assert scene.accepts_move(tuple(scene.spawn), point)
            assert scene.accepts_move(point, tuple(scene.spawn))
            points[role] = point
        assert len(set(points.values())) == 6
        return points

    origins, interiors = nearby_points(source), nearby_points(room)

    def assignment(client, expected_class, expected_instance, point):
        """Read an assignment and acknowledge it before another request."""
        fields = case.wait_fields(client, 10954)
        assert (fields[1], fields[2]) == (expected_class, expected_instance)
        assert tuple(struct.unpack("<f", fields[i])[0] for i in (6, 7, 8)) == tuple(map(wire_height, point))
        client.send(10276, integer(1, 1))
        case.replies(client)

    def connect(stack, web, game, role, expected_class, expected_instance, point):
        """Select exactly one local role with a new ticket."""
        account = entries[role]
        client = stack.enter_context(acceptance_connection(case, game, case.ticket(web, accounts[account])[1]))
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        assert case.wait_fields(client, 12354) == {1: 0, 2: role}
        assignment(client, expected_class, expected_instance, point)
        return client

    def check_position(game, role, scene_class, instance, point):
        saved = game.role(entries[role], role)
        assert (saved["scene_class"], saved["scene_instance"], tuple(saved[k] for k in "xyz")) == (
            scene_class,
            instance,
            tuple(point),
        )
        assert saved["level"] == 15

    def move(client, game, role, scene_class, instance, point):
        """Walk using the real TCP route and reject any position correction."""
        client.send(13032, position(point))
        assert 10049 not in dict(case.replies(client))
        check_position(game, role, scene_class, instance, point)

    def check_isolation(game, clients, expected_rooms):
        """Refresh actual scene visibility and compare each room's participants."""
        peers = game.team_peers()
        for role, expected_room in expected_rooms.items():
            handler, player = peers[role]
            assert player.room == expected_room
            handler.sync_scene_players()
            assert set(handler.visible_scene_players) == {
                peer for peer, room_key in expected_rooms.items() if peer != role and room_key == expected_room
            }
            case.replies(clients[role])

    room_ids, party_ids = {}, {}
    with serve() as (web, game), ExitStack() as stack:
        clients = {}
        for role, account in entries.items():
            assert game.create_role(account, f"MountedGroup{role}", {2: 0, 3: 1}, [])["id"] == role
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=15)
                assert roles.update_role_position(db, account, role, source.spawn, source, source.ground_profile)
            clients[role] = connect(stack, web, game, role, SOURCE, source.instance, source.spawn)
            move(clients[role], game, role, SOURCE, source.instance, origins[role])
        for team_index, group in enumerate(groups):
            leader = group[0]
            with web.transaction(write=True) as db:
                party = local_party.create(db, leader)
                for member in group[1:]:
                    local_party.join(db, member, party)
                party_ids.update(dict.fromkeys(group, party))
            for index, role in enumerate(group):
                clients[role].send(OPEN if index == 0 else ANSWER, OPEN_PAYLOAD)
                if index < 2:
                    packets = dict(case.replies(clients[role]))
                    assert VIEW in packets and 10954 not in packets
                    fields = list(scalar_fields(packets[VIEW]))
                    assert tuple(value for field, value in fields if field == 1) == group
                    assert [value for field, value in fields if field == 2] == [1] * (index + 1) + [0] * (2 - index)
            expected_instance = room.instance + team_index
            for role in group:
                assignment(clients[role], DESTINATION, expected_instance, room.spawn)
                room_ids[role] = expected_instance
                move(clients[role], game, role, DESTINATION, expected_instance, interiors[role])
        assert len(set(room_ids.values())) == len(set(party_ids.values())) == 2
        check_isolation(game, clients, {role: (DESTINATION, instance) for role, instance in room_ids.items()})
        with web.transaction() as db:
            for role, instance in room_ids.items():
                visit = visits.current(db, role)
                assert (visit["destination"], visit["instance"], visit["origin"], visit["origin_instance"]) == (
                    DESTINATION,
                    instance,
                    SOURCE,
                    source.instance,
                )
                assert tuple(visit[k] for k in "xyz") == origins[role]
                assert visit["party_id"] == visits.owner(db, visit)["party_id"] == party_ids[role]

    with serve() as (web, game), ExitStack() as stack:
        clients = {
            role: connect(stack, web, game, role, DESTINATION, room_ids[role], interiors[role]) for role in entries
        }
        check_isolation(game, clients, {role: (DESTINATION, instance) for role, instance in room_ids.items()})
        for role in entries:
            check_position(game, role, DESTINATION, room_ids[role], interiors[role])
        for role in groups[0]:
            clients[role].send(10449)
            assignment(clients[role], SOURCE, source.instance, origins[role])
            check_position(game, role, SOURCE, source.instance, origins[role])
        for role in groups[1]:
            check_position(game, role, DESTINATION, room_ids[role], interiors[role])
        check_isolation(
            game,
            clients,
            {
                role: (SOURCE, source.instance) if role in groups[0] else (DESTINATION, room_ids[role])
                for role in entries
            },
        )
        with web.transaction() as db:
            assert all(visits.current(db, role) is None for role in groups[0])
            assert all(visits.current(db, role)["instance"] == room_ids[role] for role in groups[1])
            assert db.scalars(select(visits.RoomOwner.instance)).all() == [room_ids[groups[1][0]]]

    with serve() as (web, game), ExitStack() as stack:
        clients = {}
        for role in groups[0]:
            clients[role] = connect(stack, web, game, role, SOURCE, source.instance, origins[role])
        for role in groups[1]:
            clients[role] = connect(stack, web, game, role, DESTINATION, room_ids[role], interiors[role])
            clients[role].send(10449)
            assignment(clients[role], SOURCE, source.instance, origins[role])
        for role in entries:
            check_position(game, role, SOURCE, source.instance, origins[role])
        check_isolation(game, clients, dict.fromkeys(entries, (SOURCE, source.instance)))
        with web.transaction() as db:
            assert all(visits.current(db, role) is None for role in entries)
            assert db.scalars(select(visits.RoomOwner.instance)).all() == []
            assert db.scalars(select(visits.InstanceCounter.last_id)).one() == max(room_ids.values())

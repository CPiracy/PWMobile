"""Exercise homestead visit objectives through an acknowledged native scene."""

import test_authored_home as home_tests
import test_global_game as fixture
from loopback_client import assert_game_config, integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.db import homestead, missions
from pwm.game import global_homestead, local_campaign
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer, Scene
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.global_wire import LOGIN_RESULT

HOME = Scene(87, (60, 300.0, 56), exit_to=CITY)
CONTACT = {"position": list(SPAWN), "radius": 0.3, "data_id": flat_scene().npcs[0].data_id}
VISITS = {
    "mission_id": 7793,
    "prerequisite_id": None,
    "scene_class": CITY,
    "npc": CONTACT,
    "repeat_daily": True,
    "offer_window": {"starts_at": 1797728400, "ends_at": 1799542800},
    "action": {"home_objective": {"operation": "visit_guest", "count": 3}},
}


def test_home_visits_count_approved_distinct_hosts_after_acknowledgement(tmp_path):
    """Credit three distinct admitted homes and pay only at the public contact."""
    case = home_tests.AuthoredHomeTest()
    case.database = tmp_path / "home-visits.sqlite3"
    moment = [1797728399.0]

    def factory(world, *args, **kwargs):
        """Use a controlled day boundary with one persistent TCP world."""
        world.clock = lambda: moment[0]
        return GlobalGameServer(world, *args, home_scene=HOME, home_min_level=1, **kwargs)

    with (
        case.serve(flat_scene(), quest=[VISITS], starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (
            web,
            game,
        ),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        visitor = case.create(client, "WinterGuest")
        assert_game_config(case, client, {587: 0, 824: 1, 825: 1})
        own_home = case.assigned_home(client, visitor)
        case.expect_scene(client, visitor, flat_scene())
        visit_hosts = []
        for i in range(4):
            owner = game.create_role("local", f"HomeHost{i}", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with game.world.transaction(write=True) as db:
                homestead.assign(db, owner)
                house = local_campaign.load(db, owner, 0)
                house.data["plot"] = {"guests": [] if i == 3 else [visitor]}
                local_campaign.save(db, owner, house)
                visit_hosts.append((owner, homestead.personal_home(db, owner)))
        send(client, ENTER_SCENE_OK, 1)

        def state():
            """Read the persistent mission stage and visit count."""
            with game.world.transaction() as db:
                return (
                    missions.mission_stage(db, visitor, 7793),
                    missions.active_objective_count(db, visitor, 7793),
                )

        def enter(owner, guid, *, before=None):
            """Enter a granted home and acknowledge transfer before returning."""
            client.send(global_homestead.ENTER_HOME, integer(1, guid))
            case.expect_scene(client, visitor, HOME, instance=owner)
            if before is not None:
                assert state() == before
            send(client, ENTER_SCENE_OK, 1)
            packets_through_heartbeat(client)
            client.send(10832, b"")
            case.expect_scene(client, visitor, flat_scene(), instance=1)
            send(client, ENTER_SCENE_OK, 1)
            packets_through_heartbeat(client)

        enter(*visit_hosts[0])
        assert state() == (None, None)
        assert request_result(client, MISSION_ACCEPT, 7793, MISSION_ACCEPT_RESULT)[2] == 0
        moment[0] += 1
        assert request_result(client, MISSION_ACCEPT, 7793, MISSION_ACCEPT_RESULT)[2] == 1
        enter(visitor, own_home)
        assert state() == (missions.ACCEPTED, 0)
        client.send(global_homestead.ENTER_HOME, integer(1, visit_hosts[3][1]))
        assert all(number != 10954 for number, body in packets_through_heartbeat(client))
        enter(*visit_hosts[0], before=(missions.ACCEPTED, 0))
        enter(*visit_hosts[0], before=(missions.ACCEPTED, 1))
        assert state() == (missions.ACCEPTED, 1)
        assert request_result(client, MISSION_COMMIT, 7793, MISSION_COMMIT_RESULT)[2] == 0
        enter(*visit_hosts[1])
        enter(*visit_hosts[2])
        assert state() == (missions.COMPLETED, None)
        assert request_result(client, MISSION_COMMIT, 7793, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, 7793, MISSION_COMMIT_RESULT)[2] == 0
        assert request_result(client, MISSION_ACCEPT, 7793, MISSION_ACCEPT_RESULT)[2] == 0
        moment[0] += 86400
        assert request_result(client, MISSION_ACCEPT, 7793, MISSION_ACCEPT_RESULT)[2] == 1
        enter(*visit_hosts[0])
        assert state() == (missions.ACCEPTED, 1)
        moment[0] = 1799542800.0
        enter(*visit_hosts[1])
        enter(*visit_hosts[2])
        assert request_result(client, MISSION_COMMIT, 7793, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_ACCEPT, 7793, MISSION_ACCEPT_RESULT)[2] == 0

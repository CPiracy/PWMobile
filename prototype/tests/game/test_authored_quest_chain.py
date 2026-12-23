"""Run original learning routes on a synthetic flat map."""

from functools import partial
from math import dist
from pathlib import Path
from shutil import copyfile
from struct import pack
from unittest.mock import Mock

import pytest
import test_global_game as fixture
from acceptance_navigation import route_to
from acceptance_starts import check_reach_after_walk, wait_for
from loopback_client import integer, pending_packets, position
from protocol.fixture_fields import scalar_fields

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db import missions as mission_store
from pwm.game.global_game import MOVE, UPDATE_POSITION
from pwm.game.global_missions import MISSION_COMMIT_RESULT, MISSION_STATE, MISSION_STATE_REQUEST, mission_target_state


def load_chain(tmp_path, profile="authored_quest_chain.toml", terrain=None):
    """Load the checked artificial map and mission chain through normal world settings.

    Args:
        tmp_path: Directory for independent profile files and the test world.
        profile: Name of the authored TOML fixture to load.
        terrain: Optional synthetic navigation bytes replacing the default flat grid.

    Returns:
        The validated scene and resolved mission configuration.
    """
    source = tmp_path / "chain.toml"
    copyfile(Path(__file__).with_name("fixtures") / profile, source)
    if terrain is None:
        cell = pack("<IBBHH", 0, 1, 0, 250, 200)
        terrain = pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10, 6, 1) + cell * 6
    (tmp_path / "terrain.bin").write_bytes(terrain)
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    _, args = parse_options(
        [],
        database=tmp_path / "chain.db",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=False,
        scenario=resolve_scenario(ConfigFiles.load([source])),
    )
    scene, options = game_options(args)
    return scene, options["quest"]


def test_authored_chain_persists_across_restart(tmp_path):
    """Complete immediate, walking and interaction objectives across server lifetimes.

    Args:
        tmp_path: Isolated work directory retaining the database between launches.
    """
    scene, quest = load_chain(tmp_path)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "chain.db"

    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role = game.create_role("local", "LearningRoute", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == tuple(scene.spawn)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 7101) == mission_store.COMPLETED
                assert mission_store.mission_stage(db, role, 7102) is None
            client.send(12895, integer(1, 7101))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7101, 2: 1}
            client.send(1)
            wait_for(client, 2)
            path = route_to(scene, scene.spawn, game.missions[7102].action, require_step=True)
            assert path and scene.reaches_objective(path[-1], game.missions[7102].action)
            for point in path:
                client.send(13032, position(point))
            assert wait_for(client, MISSION_STATE) == {1: 7102, 2: 0, 3: 2}

    scene, quest = load_chain(tmp_path)
    with case.serve(scene, quest=quest, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with web.transaction() as db:
            assert mission_store.mission_stage(db, role, 7101) == mission_store.TURNED_IN
            assert mission_store.mission_stage(db, role, 7102) == mission_store.COMPLETED
            assert mission_store.mission_stage(db, role, 7103) is None
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            start = case.read_scene(client, role)
            assert scene.reaches_objective(start, game.missions[7102].action)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(12895, integer(1, 7102))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 1}
            client.send(1)
            wait_for(client, 2)
            mission = game.missions[7103]
            path = route_to(scene, start, mission.action)
            assert path and scene.reaches_objective(path[-1], mission.action)
            for point in path:
                client.send(13032, position(point))
            client.send(1)
            wait_for(client, 2)
            check_reach_after_walk(client, mission, web, role)
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7103, 2: 1}
            with web.transaction() as db:
                assert [mission_store.mission_stage(db, role, key) for key in range(7101, 7104)] == [
                    mission_store.TURNED_IN
                ] * 3


@pytest.mark.parametrize(("profession", "predecessor", "alternate"), [(1, 7111, 7112), (2, 7112, 7111)])
def test_authored_branches_share_one_persistent_countdown(tmp_path, profession, predecessor, alternate):
    """Complete either starter, keep its timer deadline and unlock the same final objective.

    Args:
        tmp_path: Isolated work directory retaining the database between launches.
        profession: Profession selecting the starting branch.
        predecessor: Mission ID for the selected branch.
        alternate: Mission ID for the unselected branch.
    """
    scene, quest = load_chain(tmp_path, "authored_quest_branch.toml")
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "chain.db"
    clock = Mock(return_value=1000)

    def game_factory(world, *args, **kwargs):
        """Use one controlled clock before starting each game listener.

        Args:
            world: Local world sharing the test database.
            *args: Positional arguments for the game listener.
            **kwargs: Keyword arguments for the game listener.

        Returns:
            The initialized game listener using controlled time.
        """
        world.clock = clock
        return fixture.GlobalGameServer(world, *args, **kwargs)

    serve = partial(case.serve, game_factory=game_factory, starting_stats=fixture.LAB_STARTING_STATS)

    with serve(scene, quest=quest) as (web, game):
        role = game.create_role("local", "LearningBranch", {2: 0, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == tuple(scene.spawn)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, predecessor) == mission_store.COMPLETED
                assert mission_store.mission_stage(db, role, alternate) is None
            client.send(12895, integer(1, predecessor))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: predecessor, 2: 1}
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 7113) == mission_store.ACCEPTED
                assert mission_store.mission_stage(db, role, 7114) is None

    clock.return_value = 1004
    scene, quest = load_chain(tmp_path, "authored_quest_branch.toml")
    with serve(scene, quest=quest) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == tuple(scene.spawn)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(12895, integer(1, 7113))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7113, 2: 0}
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 7113) == mission_store.ACCEPTED
                assert mission_store.mission_stage(db, role, 7114) is None
            clock.return_value = 1005
            client.send(12895, integer(1, 7113))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7113, 2: 1}
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, predecessor) == mission_store.TURNED_IN
                assert mission_store.mission_stage(db, role, 7113) == mission_store.TURNED_IN
                assert mission_store.mission_stage(db, role, 7114) == mission_store.COMPLETED
            client.send(12895, integer(1, 7113))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7113, 2: 0}
            client.send(12895, integer(1, 7114))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7114, 2: 1}
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 7114) == mission_store.TURNED_IN
                assert mission_store.mission_stage(db, role, alternate) is None


def attempt_without_completion(client, request):
    """Send an interaction and verify that it cannot produce a completed mission.

    Args:
        client: Connected synthetic role.
        request: Interaction for the authored mission.
    """
    client.send(MISSION_STATE_REQUEST, request)
    client.send(1)
    for opcode, payload in pending_packets(client, "interaction heartbeat"):
        if opcode == 2:
            break
        if opcode == MISSION_COMMIT_RESULT:
            assert dict(scalar_fields(payload)).get(2) != 1
        elif opcode == MISSION_STATE:
            assert dict(scalar_fields(payload)).get(3) != mission_store.COMPLETED


@pytest.mark.parametrize("gap", [False, True], ids=["flat", "gap"])
def test_authored_autopath_from_outside_radius(tmp_path, gap):
    """Check a real walking sequence and exactly one interaction reward across server lifetimes.

    Args:
        tmp_path: Isolated work directory retaining the database between launches.
        gap: Whether an unsupported cell separates the start from the objective.
    """
    floor = pack("<IBBHH", 0, 1, 0, 250, 200)
    middle = pack("<IBB", 0, 0, 0) if gap else floor
    terrain = pack("<4sI4fii", b"POLE", 2, 0.25, 1.5, 0.25, 10, 6, 1) + floor + middle + floor * 4
    scene, quest = load_chain(tmp_path, "authored_autopath.toml", terrain)
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "chain.db"
    clock = Mock(return_value=1000)
    serve = partial(case.serve, starting_stats=fixture.LAB_STARTING_STATS)

    with serve(scene, quest=quest) as (web, game):
        web.clock = clock
        role = game.create_role("local", "LearningWalk", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        mission = game.missions[7121]
        request = mission_target_state(mission.mission_id, mission_store.COMPLETED)
        reward_before = game.role("local", role)["experience"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            start = case.read_scene(client, role)
            assert start == tuple(scene.spawn)
            assert scene.accepts_saved_position(start, scene.ground_profile)
            assert dist(start, mission.action.position) == pytest.approx(0.99)
            assert mission.action.radius == 0.5
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            attempt_without_completion(client, request)
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, mission.mission_id) == mission_store.ACCEPTED
            assert game.role("local", role)["experience"] == reward_before

            if gap:
                with pytest.raises(AssertionError, match="No checked route"):
                    route_to(scene, start, mission.action)
                assert not scene.accepts_move(start, mission.action.position)
                client.send(MOVE, position(mission.action.position))
                assert case.take(client, UPDATE_POSITION)[1] == role
                client.send(1)
                wait_for(client, 2)
                endpoint = start
            else:
                path = route_to(scene, start, mission.action)
                assert len(path) > 1
                assert all(scene.accepts_move(a, b) for a, b in zip((start, *path[:-1]), path, strict=True))
                endpoint = path[-1]
                assert scene.reaches_objective(endpoint, mission.action, inclusive=False)
                for point in path:
                    client.send(MOVE, position(point))
                client.send(1)
                wait_for(client, 2)
                with web.transaction() as db:
                    assert mission_store.mission_stage(db, role, mission.mission_id) == mission_store.ACCEPTED
                assert game.role("local", role)["experience"] == reward_before
                check_reach_after_walk(client, mission, web, role)
                assert wait_for(client, MISSION_COMMIT_RESULT) == {1: mission.mission_id, 2: 1}
                assert game.role("local", role)["experience"] == reward_before + mission.experience

            attempt_without_completion(client, request)
            expected_stage = mission_store.ACCEPTED if gap else mission_store.TURNED_IN
            expected_reward = reward_before if gap else reward_before + mission.experience
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, mission.mission_id) == expected_stage
            saved = game.role("local", role)
            assert saved["experience"] == expected_reward
            assert tuple(saved[axis] for axis in "xyz") == pytest.approx(endpoint, abs=1e-6)

    scene, quest = load_chain(tmp_path, "authored_autopath.toml", terrain)
    with serve(scene, quest=quest) as (web, game):
        web.clock = clock
        with web.transaction() as db:
            assert mission_store.mission_stage(db, role, mission.mission_id) == expected_stage
        saved = game.role("local", role)
        assert saved["experience"] == expected_reward
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            assert case.read_scene(client, role) == pytest.approx(endpoint, abs=1e-6)


def test_automatic_walk_requires_separate_area_and_report_after_restart(tmp_path):
    """Persist checked movement separately from the report and its reward.

    Args:
        tmp_path: Isolated database reused after restarting the server.
    """
    scene, quests = load_chain(tmp_path)
    quests = quests[:2]
    walk = quests[1]
    walk.update(action={"position": [2.25, 2.5, 0.25], "radius": 0.2}, experience=5)
    del walk["auto_accept_next"]
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "chain.db"
    roles = []
    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        for account, key, name in (
            ("local", fixture.TEST_KEY, "WalkReporter"),
            ("second", fixture.OTHER_KEY, "WalkObserver"),
        ):
            role = game.create_role(account, name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            roles.append(role)
            with case.connect(game, case.ticket(web, key)[1]) as client:
                case.take(client, 10003)
                client.send(11271, integer(1, role))
                case.take(client, 12354)
                case.read_scene(client, role)
                client.send(10276, integer(1, 1))
                client.send(1)
                wait_for(client, 2)
                client.send(12895, integer(1, 7101))
                assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7101, 2: 1}
                client.send(MOVE, position((1.25, 2.5, 0.25)))
                client.send(12895, integer(1, 7102))
                assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 0}
                attempt_without_completion(client, mission_target_state(7102, mission_store.COMPLETED))
                with web.transaction() as db:
                    assert mission_store.mission_stage(db, role, 7102) == mission_store.ACCEPTED
                assert game.role(account, role)["experience"] == 0
                if account == "local":
                    client.send(MOVE, position((2.25, 2.5, 0.25)))
                    assert wait_for(client, MISSION_STATE) == {1: 7102, 2: 0, 3: 2}
                    client.send(12895, integer(1, 7102))
                    assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 0}

    first, second = roles
    with case.serve(scene, quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        with web.transaction() as db:
            assert mission_store.mission_stage(db, first, 7102) == mission_store.COMPLETED
            assert mission_store.mission_stage(db, second, 7102) == mission_store.ACCEPTED
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, first))
            case.take(client, 12354)
            assert case.read_scene(client, first) == (2.25, 2.5, 0.25)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(MOVE, position((1.25, 2.5, 0.25)))
            client.send(12895, integer(1, 7102))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 1}
            client.send(12895, integer(1, 7102))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7102, 2: 0}
        assert game.role("local", first)["experience"] == 5
        assert game.role("second", second)["experience"] == 0
        with web.transaction() as db:
            assert mission_store.mission_stage(db, first, 7102) == mission_store.TURNED_IN
            assert mission_store.mission_stage(db, second, 7102) == mission_store.ACCEPTED

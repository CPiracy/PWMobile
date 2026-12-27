"""Run authored private passages against an operator-selected local acceptance profile."""

import os

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from acceptance_navigation import route_to
from acceptance_profile import load_profile, serve_profile
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_movement_route import assign, prepare_source

from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import ACCEPTED, TURNED_IN
from pwm.game.global_shop import SILVER_COIN, wallet_balance


@pytest.fixture(scope="module")
def travel_profile():
    """Load the selected mounted profile once for isolated private passage tests."""
    selected = os.environ.get("PWM_TRAVEL_PASSAGE_PROFILE")
    if selected is None:
        pytest.skip("composed travel profile was not selected")
    with pytest.MonkeyPatch.context() as config:
        config.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


def mission_stage(world, role, key):
    """Read the real stage from the role's transaction.

    Args:
        world: Local database owner for the active world.
        role: Role ID under test.
        key: Mission ID to inspect.

    Returns:
        The persisted mission stage, or None before acceptance.
    """
    with world.transaction() as database:
        return mission_store.mission_stage(database, role, key)


@pytest.mark.parametrize(
    ("key", "destination"), [(3216, 325), (3220, 326), (3278, 340), (3382, 391), (3437, 399), (3438, 400), (4344, 478)]
)
def test_composed_passage_requires_its_confirmed_private_assignment(tmp_path, travel_profile, key, destination):
    """Turn in only after checked entry or completion and return from the correct copy.

    The composed flight variant of 3278 must remain active on early exit.

    Args:
        tmp_path: Isolated SQLite directory.
        travel_profile: Composed launch options using local terrain.
        key: Mission ID under test.
        destination: Expected private scene class.
    """
    case = walk_fixture.ArrivalWalkTest()
    with serve_profile(travel_profile, tmp_path / "passage.sqlite3", fixture.ACCOUNTS) as (world, game):
        quest = game.missions[key]
        source, copy = game.scenes[quest.scene_class], game.scenes[destination]
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "PassageTraveler", profession=1)
            assign(case, client, role, game.start_scenes.get(1, game.scene).class_id)
        prepare_source(game, world, role, quest, quest.access.min_level)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.reply(client, 12354)
            assign(case, client, role, source.class_id)
            client.send(11257, integer(1, key))
            assert case.reply(client, 10482)[2] == 1
            client.send(12895, integer(1, key))
            assert case.reply(client, 12550) == {1: key, 2: 0}
            assert mission_stage(world, role, key) == ACCEPTED
            client.send(11385, integer(1, key))
            assign(case, client, role, copy.class_id, instance=role)
            if quest.arrival_return_area is not None:
                assert mission_stage(world, role, key) == ACCEPTED
                client.send(LEAVE_COPY_SCENE)
                assign(case, client, role, source.class_id)
                assert mission_stage(world, role, key) == ACCEPTED
                client.send(11385, integer(1, key))
                assign(case, client, role, copy.class_id, instance=role)
                for point in route_to(copy, copy.spawn, quest.arrival_return_area, dry_only=True):
                    client.send(13032, position(point))
                    case.barrier(client)
                assert mission_stage(world, role, key) == ACCEPTED
            flight = key == 3278 and quest.movement_checkpoint is not None
            if flight:
                assert quest.movement_checkpoint.mode == "fly"
                before = game.role("local", role)
                with world.transaction() as database:
                    silver = wallet_balance(database, role, SILVER_COIN, 0)
            client.send(LEAVE_COPY_SCENE)
            assign(case, client, role, source.class_id)
            expected = ACCEPTED if flight else TURNED_IN
            assert mission_stage(world, role, key) == expected
            client.send(12895, integer(1, key))
            assert case.reply(client, 12550) == {1: key, 2: 0}
            if flight:
                assert mission_stage(world, role, key) == ACCEPTED
                assert game.role("local", role)["experience"] == before["experience"]
                with world.transaction() as database:
                    assert wallet_balance(database, role, SILVER_COIN, 0) == silver

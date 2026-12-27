"""Exercise paired gesture evidence and recurring payouts with two native clients."""

import os
from contextlib import contextmanager

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from acceptance_late_progression import Clock
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_g2_activity_routes_tcp import accept, move, report
from test_gesture_trials_tcp import connect
from test_mission_movement_route import assign
from test_mission_scene_events import CONTACT, POINT, SCENE, SOURCE

from pwm.db import missions, partners, roles
from pwm.game.global_game import SINGLE_INTERACT, SINGLE_INTERACT_RESULT
from pwm.game.global_missions import MISSION_ABANDON, MISSION_ACCEPT, MISSION_COMMIT, parse_missions
from pwm.game.global_shop import SILVER_COIN, wallet_balance

LEFT, RIGHT = 7765, 7766
LEFT_POINT, RIGHT_POINT = (0.75, 6, 0.25), (1.25, 6, 0.25)


def simultaneous_gestures():
    """Give each partner an independent position, accepted quest and gesture."""
    quests = []
    for key, partner, action, point in ((LEFT, RIGHT, 6, LEFT_POINT), (RIGHT, LEFT, 5, RIGHT_POINT)):
        quests.append(
            {
                "mission_id": key,
                "scene_class": SOURCE,
                "prerequisite_id": None,
                "npc": CONTACT,
                "paired_mission_id": partner,
                "repeat_daily": True,
                "can_abandon": True,
                "silver": 11,
                "action": {"position": list(point), "radius": 0.24, "gestures": [action], "requires_interaction": True},
            }
        )
    return quests


def test_two_live_partners_complete_each_daily_gesture_only_after_both_actions():
    """Require the scoped partnership, correct simultaneous actions and separate claims."""
    case = trial_fixture.TimedEncounterConnectionTest()
    sender = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)
    case.setUp()
    try:
        with case.serve(SCENE, quest=simultaneous_gestures(), starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            web.clock = clock
            left = case.role(game, "GestureLeft")
            right = game.create_role("second", "GestureRight", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with connect(sender, game, web, left, SOURCE) as one:
                with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as two:
                    case.take(two, 10003)
                    two.send(11271, integer(1, right))
                    sender.reply(two, 12354)
                    sender.assignment(two, right, SOURCE)
                    one.send(MISSION_ACCEPT, integer(1, LEFT))
                    assert sender.reply(one, 10482) == {2: 0}
                    assert case.stage(game, left, LEFT) is None
                    with web.transaction(write=True) as db:
                        partners.propose(db, left, right, clock.value + 60)
                        offer = partners.incoming(db, left, right, clock.value)
                        partners.accept(db, offer.id, left, right, int(clock.value))
                    accept(sender, one, LEFT)
                    accept(sender, two, RIGHT)
                    move(sender, one, LEFT_POINT)
                    move(sender, two, RIGHT_POINT)

                    one.send(SINGLE_INTERACT, integer(1, 5))
                    one.send(MISSION_COMMIT, integer(1, LEFT))
                    assert sender.reply(one, 12550) == {1: LEFT, 2: 0}
                    one.send(SINGLE_INTERACT, integer(1, 6))
                    assert sender.reply(one, SINGLE_INTERACT_RESULT) == {1: 6, 2: left}
                    assert case.stage(game, left, LEFT) == missions.ACCEPTED

                    clock.value += 7
                    two.send(SINGLE_INTERACT, integer(1, 5))
                    assert sender.reply(two, SINGLE_INTERACT_RESULT) == {1: 5, 2: right}
                    assert case.stage(game, right, RIGHT) == missions.ACCEPTED

                    move(sender, one, POINT)
                    one.send(SINGLE_INTERACT, integer(1, 6))
                    sender.barrier(one)
                    assert case.stage(game, left, LEFT) == missions.ACCEPTED
                    move(sender, one, LEFT_POINT)
                    one.send(SINGLE_INTERACT, integer(1, 6))
                    sender.barrier(one)
                    assert case.stage(game, left, LEFT) == missions.COMPLETED
                    assert case.stage(game, right, RIGHT) == missions.COMPLETED
                    for client, role, key in ((one, left, LEFT), (two, right, RIGHT)):
                        move(sender, client, POINT)
                        report(sender, client, key)
                        client.send(MISSION_COMMIT, integer(1, key))
                        assert sender.reply(client, 12550) == {1: key, 2: 0}
                        client.send(MISSION_ACCEPT, integer(1, key))
                        assert sender.reply(client, 10482) == {2: 0}
                        with web.transaction() as db:
                            assert wallet_balance(db, role, SILVER_COIN, 0) == 11

                    clock.value += 86400
                    accept(sender, one, LEFT)
                    accept(sender, two, RIGHT)
                    assert case.stage(game, left, LEFT) == missions.ACCEPTED
                    assert case.stage(game, right, RIGHT) == missions.ACCEPTED
                    two.send(MISSION_ABANDON, integer(1, RIGHT))
                    assert sender.reply(two, 11347) == {1: RIGHT, 2: 1}
                    assert case.stage(game, right, RIGHT) is None
                    assert case.stage(game, left, LEFT) == missions.ACCEPTED
                    accept(sender, two, RIGHT)
                    clock.value += 86400
                    accept(sender, one, LEFT)
                    accept(sender, two, RIGHT)
                    assert case.stage(game, left, LEFT) == missions.ACCEPTED
                    assert case.stage(game, right, RIGHT) == missions.ACCEPTED
    finally:
        case.doCleanups()


@pytest.mark.parametrize("key", [0, 1])
def test_gesture_trial_requires_reciprocal_assignment(key):
    """Reject missing or self-assigned linked gestures at load."""
    rows = simultaneous_gestures()
    rows[key]["paired_mission_id"] = 7773 if key else rows[key]["mission_id"]
    with pytest.raises(ValueError, match="[Pp]aired gesture"):
        parse_missions(rows)


@contextmanager
def connect_partner(case, web, game, role, scene, *, ticket_key, instance=None):
    """Acknowledge this participant's native scene assignment."""
    with case.connect(game, case.ticket(web, ticket_key)[1]) as client:
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        case.reply(client, 12354)
        assign(case, client, role, scene, instance=instance)
        yield client


def gesture(case, client, role, action):
    """Send and observe a verified native gesture animation."""
    client.send(SINGLE_INTERACT, integer(1, action))
    assert case.reply(client, SINGLE_INTERACT_RESULT) == {1: action, 2: role}


@pytest.fixture(scope="module")
def couple_world():
    """Load the selected mounted profile once for isolated test worlds."""
    selected = os.environ.get("PWM_COUPLE_GESTURE_PROFILE")
    if selected is None:
        pytest.skip("composed couple gesture profile was not selected")
    with pytest.MonkeyPatch.context() as settings:
        settings.setenv("PWM_ACCEPTANCE_PROFILE", selected)
        return load_profile()


@pytest.mark.parametrize(
    ("keys", "actions"),
    [
        ((7765, 7766), (6, 5)),
        ((7767, 7768), (3, 1)),
        ((7769, 7770), (17, 2)),
    ],
)
def test_mounted_pair_keeps_assignments_but_drops_unfinished_gestures_after_restart(
    tmp_path, couple_world, keys, actions
):
    """Require a fresh two-role gesture after restarting every native daily pair."""
    database = tmp_path / "couple-gestures.sqlite3"
    case = walk_fixture.ArrivalWalkTest()
    clock = Clock(2_000_000_000)

    def create_role(game, account, name):
        """Set up each participant in the disposable test world."""
        return game.create_role(account, name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]

    with serve_profile(couple_world, database, fixture.ACCOUNTS) as (web, game):
        web.clock = clock
        scene = game.scenes[6]
        role_ids = create_role(game, "local", "LeftSpouse"), create_role(game, "second", "RightSpouse")
        left, right = role_ids
        with web.transaction(write=True) as storage:
            partners.propose(storage, left, right, clock.value + 60)
            offer = partners.incoming(storage, left, right, clock.value)
            partners.accept(storage, offer.id, left, right, int(clock.value))
            for account, role, key, action in zip(("local", "second"), role_ids, keys, actions, strict=True):
                mission = game.missions[key]
                assert mission.gestures == (action,)
                assert mission.turn_in_npc.data_id == 3499 + key - 7765
                assert scene.reaches_objective(mission.action.position, mission.action)
                token = web.account_for_session(account)
                roles.update_role_position(
                    storage, token.id, role, mission.action.position, scene, scene.ground_profile
                )
        with (
            connect_partner(case, web, game, left, 6, ticket_key=fixture.TEST_KEY) as one,
            connect_partner(case, web, game, right, 6, ticket_key=fixture.OTHER_KEY) as two,
        ):
            accept(case, one, keys[0])
            accept(case, two, keys[1])
            gesture(case, one, left, actions[0])

    with serve_profile(couple_world, database, fixture.ACCOUNTS) as (web, game):
        web.clock = clock
        with (
            connect_partner(case, web, game, left, 6, ticket_key=fixture.TEST_KEY) as one,
            connect_partner(case, web, game, right, 6, ticket_key=fixture.OTHER_KEY) as two,
        ):
            gesture(case, two, right, actions[1])
            two.send(MISSION_COMMIT, integer(1, keys[1]))
            assert case.reply(two, 12550) == {1: keys[1], 2: 0}
            gesture(case, one, left, actions[0])
            for client, role, key in zip((one, two), role_ids, keys, strict=True):
                report(case, client, key)
                client.send(MISSION_COMMIT, integer(1, key))
                assert case.reply(client, 12550) == {1: key, 2: 0}
                with web.transaction() as storage:
                    assert missions.mission_stage(storage, role, key) == missions.TURNED_IN

"""Require the active character to perform each configured scene action in order."""

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
import test_mission_trials as trial_fixture
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.db import missions
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_STATE_REQUEST, parse_mission

SOURCE = 9433
GIVER = 602
DIRECTIONS, SAD, HAPPY, CLAP, MEDITATE, DANCE = 2746, 2747, 2748, 2749, 2750, 2751
GESTURES = (6, 5, 3, 1, 15)
POINT = (0.25, 6, 0.25)
STATION = (1.25, 6, 0.25)
CONTACT = {"data_id": GIVER, "position": list(POINT), "radius": 0.24}
SCENE = Scene(
    SOURCE,
    POINT,
    ground=trial_fixture.GROUND,
    require_ground_contact=True,
    npcs=(SceneNpc(GIVER, GIVER, POINT, 1, 1),),
)


def assignment(mission, trigger, *, final=False):
    """Provide one checked action and its native predecessor."""
    return {
        "mission_id": mission,
        "scene_class": SOURCE,
        "npc": None,
        "prerequisite_id": mission - 1,
        "turn_in_on_interaction": not final,
        **({"turn_in_npc": CONTACT} if final else {"auto_accept_next": mission + 1}),
        "action": {
            "position": list(STATION),
            "radius": 0.24,
            "requires_interaction": True,
            "gestures": trigger,
        },
        "silver": 11,
    }


@pytest.mark.parametrize(("mission", "token"), tuple(zip(range(SAD, DANCE + 1), GESTURES, strict=True)))
def test_gesture_requires_explicit_native_id(mission, token):
    """Each authored gesture is a distinct native solo action."""
    quest = parse_mission(assignment(mission, [token], final=mission == DANCE), None)
    assert quest.gestures == (token,)
    assert quest.requires_interaction
    assert quest.turn_in_on_interaction is (mission != DANCE)


@pytest.mark.parametrize("trigger", ([], 6, [1, 1], [True, 6], [1, 0], ["1", 6], [1, 2**31]))
def test_rejects_malformed_gestures(trigger):
    """Ambiguous or nonpositive events cannot become an action target."""
    with pytest.raises(ValueError):
        parse_mission(assignment(SAD, trigger), None)


def test_native_gesture_requires_location_order_and_exact_arguments():
    """Accept the gestures once each and leave the last hand-in at its recipient."""
    sender = walk_fixture.ArrivalWalkTest()

    def trigger(client, token, *, reset=b"", extra=b""):
        client.send(12498, integer(1, token) + reset + extra)
        sender.barrier(client)

    rules = [
        {
            "mission_id": DIRECTIONS,
            "scene_class": SOURCE,
            "npc": CONTACT,
            "action": {"complete_on_accept": True},
            "auto_accept_next": SAD,
        },
        *(
            assignment(mission, [token], final=mission == DANCE)
            for mission, token in tuple(zip(range(SAD, DANCE + 1), GESTURES, strict=True))
        ),
    ]
    case = trial_fixture.TimedEncounterConnectionTest()
    case.setUp()
    try:
        with case.serve(SCENE, quest=rules, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            role = case.role(game, "Gestures")
            with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
                case.open(client, role, SOURCE, selecting=True)

                def stage(mission):
                    return case.stage(game, role, mission)

                trigger(client, 6)
                assert stage(SAD) is None
                client.send(MISSION_ACCEPT, integer(1, DIRECTIONS))
                sender.barrier(client)
                client.send(MISSION_COMMIT, integer(1, DIRECTIONS))
                sender.barrier(client)
                assert stage(SAD) == missions.ACCEPTED

                trigger(client, 6)
                assert stage(SAD) == missions.ACCEPTED
                client.send(13032, position(STATION))
                sender.barrier(client)
                assert game.role("local", role)["x"] == STATION[0]
                trigger(client, 5)
                trigger(client, 6, reset=integer(2, 1))
                trigger(client, 6, extra=integer(3, 1))
                client.send(MISSION_STATE_REQUEST, integer(1, SAD) + integer(2, 0) + integer(3, 2))
                sender.barrier(client)
                assert stage(SAD) == missions.ACCEPTED
                assert stage(HAPPY) is None

                for mission, token in zip(range(SAD, DANCE), GESTURES[:-1], strict=True):
                    trigger(client, token)
                    trigger(client, token)
                    assert stage(mission) == missions.TURNED_IN
                    assert stage(mission + 1) == missions.ACCEPTED
                trigger(client, 15, reset=integer(2, 0))
                assert stage(DANCE) == missions.COMPLETED
                client.send(MISSION_COMMIT, integer(1, DANCE))
                sender.barrier(client)
                assert stage(DANCE) == missions.COMPLETED
                client.send(13032, position(POINT))
                sender.barrier(client)
                client.send(MISSION_COMMIT, integer(1, DANCE))
                sender.barrier(client)
                assert stage(DANCE) == missions.TURNED_IN
    finally:
        case.doCleanups()

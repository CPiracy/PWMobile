"""Exercise the server's explicitly opted-in local two-way mission choice."""

import sqlite3
import unittest
from contextlib import closing

import pytest
import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from loopback_client import position
from protocol.fixture_fields import integer
from test_mission_pickups import CITY, RECIPIENT, SPAWN, flat_scene
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions as mission_store
from pwm.game.global_game import CENTRE_NOTICE
from pwm.game.global_missions import ACCEPTED, COMPLETED, TURNED_IN, parse_missions
from pwm.game.global_shop import SILVER_COIN, wallet_balance

PRIOR, CHOICE, LEFT, RIGHT = 2914, 2915, 2930, 2931
LEFT_MENU, RIGHT_MENU, JOIN = 2932, 2933, 2934


def profiles():
    """Model a dialogue that leads to exactly one chosen speaking mission."""
    contact = {"data_id": 603, "position": list(RECIPIENT), "radius": 0.2}
    return [
        {
            "scene_class": CITY,
            "mission_id": PRIOR,
            "npc": {"data_id": 602, "position": list(SPAWN), "radius": 0.2},
            "action": {"complete_on_accept": True},
        },
        {
            "scene_class": CITY,
            "mission_id": CHOICE,
            "npc": contact,
            "action": {"choose_branch": {"left_mission_id": LEFT, "right_mission_id": RIGHT}},
            "silver": 11,
        },
        *(
            {
                "scene_class": CITY,
                "mission_id": child,
                "npc": None,
                "turn_in_npc": contact,
                "action": {"speak": True},
                "prerequisite_id": CHOICE,
                "choice_prerequisite": CHOICE,
                "silver": 2,
            }
            for child in (LEFT, RIGHT)
        ),
    ]


@pytest.mark.parametrize("problem", ["duplicate", "missing", "no_gate", "wrong_predecessor", "ordinary_auto"])
def test_choice_profile_requires_two_exclusive_automatic_successors(problem):
    """Check that the configured pair cannot silently become an ordinary route."""
    quests = profiles()
    if problem == "duplicate":
        quests[1]["action"]["choose_branch"]["right_mission_id"] = LEFT
    elif problem == "missing":
        quests.pop()
    elif problem == "no_gate":
        quests[-1].pop("choice_prerequisite")
    elif problem == "wrong_predecessor":
        quests[-1]["choice_prerequisite"] = PRIOR
    elif problem == "ordinary_auto":
        quests[1]["auto_accept_next"] = RIGHT
    with pytest.raises(ValueError):
        parse_missions(quests)


def joined_profiles():
    """Create two exclusive dialogues leading to one shared report.

    Returns:
        A complete profile containing an initial split and two converging menus.
    """
    quests = profiles()
    contact = quests[1]["npc"]
    for previous, menu, other in ((LEFT, LEFT_MENU, RIGHT_MENU), (RIGHT, RIGHT_MENU, LEFT_MENU)):
        quests.append(
            dict(
                scene_class=CITY,
                mission_id=menu,
                npc=contact,
                prerequisite_id=previous,
                excluded_missions=[other],
                action={"choose_branch": dict(left_mission_id=JOIN, right_mission_id=JOIN, shared_successor=True)},
            )
        )
    quests.append(
        dict(
            scene_class=CITY,
            mission_id=JOIN,
            npc=None,
            turn_in_npc=contact,
            merge_choices=True,
            prerequisite_any_of=[LEFT_MENU, RIGHT_MENU],
            action={"speak": True},
            silver=17,
        )
    )
    return quests


@pytest.mark.parametrize(
    "problem", ["no_opt_in", "ordinary", "self", "no_mutex", "manual", "branch", "contact", "ambiguous", "flag"]
)
def test_choice_join_rejects_mixed_admissions(problem):
    """Require explicit, exclusive declarations at both ends of a join.

    Args:
        problem: Configuration conflict introduced into an otherwise valid route.
    """
    rows = joined_profiles()
    destination = rows[-1]
    if problem == "no_opt_in":
        del destination["merge_choices"]
    elif problem == "ordinary":
        destination["prerequisite_any_of"] = [LEFT_MENU, RIGHT]
    elif problem == "self":
        destination["prerequisite_any_of"] = [LEFT_MENU, JOIN]
    elif problem == "no_mutex":
        del rows[-2]["excluded_missions"]
    elif problem == "manual":
        destination["npc"] = destination["turn_in_npc"]
    elif problem == "branch":
        rows[-2]["action"]["choose_branch"].update(shared_successor=False, right_mission_id=LEFT)
    elif problem == "contact":
        destination["turn_in_npc"] = dict(destination["turn_in_npc"], data_id=999)
    elif problem == "ambiguous":
        destination["choice_prerequisite"] = LEFT_MENU
    elif problem == "flag":
        destination["merge_choices"] = 1
    with pytest.raises(ValueError):
        parse_missions(rows)


class MissionChoiceTest(unittest.TestCase):
    """Verify durable exclusive choices through the local TCP mission contract."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry
    reply = walk_fixture.ArrivalWalkTest.reply
    barrier = walk_fixture.ArrivalWalkTest.barrier
    assignment = walk_fixture.ArrivalWalkTest.assignment

    def state(self, game, role):
        """Read the real mission stages, immutable choice and currency."""
        with game.world.transaction() as database:
            return (
                [mission_store.mission_stage(database, role, key) for key in (CHOICE, LEFT, RIGHT)],
                mission_store.selected_successor(database, role, CHOICE),
                wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]),
            )

    def choose(self, client, index, state=COMPLETED):
        """Submit a local branch index and explicit target state."""
        client.send(12040, integer(1, CHOICE) + integer(2, index) + integer(3, state))

    def move(self, client, point):
        """Save movement before asking for the next operation."""
        client.send(13032, position(point))
        self.barrier(client)

    def test_dialog_buttons_allow_one_active_mission_and_cannot_rewrite_the_answer(self):
        """Use both CommonCommand buttons, including malformed inputs and cross-route retries."""
        with self.serve(flat_scene(), quest=profiles(), starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for button, opposite, selected in ((18, 19, LEFT), (19, 18, RIGHT)):
                with self.subTest(button=button), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, f"NativeChoice{button}")
                    self.assignment(client, role, CITY)
                    selector = integer(1, button)
                    target = integer(2, CHOICE)
                    answer = selector + target
                    client.send(11576, answer)
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([None, None, None], None, 0))
                    client.send(11257, integer(1, PRIOR))
                    self.reply(client, 10482)
                    client.send(12895, integer(1, PRIOR))
                    self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                    self.move(client, RECIPIENT)
                    client.send(11257, integer(1, CHOICE))
                    self.assert_mission_entry(self.reply(client, 10482)[1], CHOICE, ACCEPTED)
                    self.move(client, SPAWN)
                    client.send(11576, answer)
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([ACCEPTED, None, None], None, 0))
                    self.move(client, RECIPIENT)
                    for malformed in (
                        selector,
                        target,
                        answer + target,
                        selector + answer,
                        answer + integer(3, 0),
                        integer(1, 20) + target,
                        selector + integer(2, PRIOR),
                        selector + integer(2, CHOICE + 2**32),
                    ):
                        client.send(11576, malformed)
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([ACCEPTED, None, None], None, 0))
                    client.send(11576, answer)
                    self.assertEqual(self.reply(client, 11827), {1: CHOICE, 2: 0, 3: COMPLETED})
                    self.assert_mission_entry(self.reply(client, 10482)[1], selected, ACCEPTED)
                    self.assertEqual(self.reply(client, 12550), {1: CHOICE, 2: 1})
                    client.send(11576, integer(1, opposite) + target)
                    self.choose(client, int(selected == LEFT))
                    self.barrier(client)
                    stages = [
                        TURNED_IN,
                        ACCEPTED if selected == LEFT else None,
                        ACCEPTED if selected == RIGHT else None,
                    ]
                    self.assertEqual(self.state(game, role), (stages, selected, 11))

    def test_choice_notice_is_sent_only_for_the_successful_answer(self):
        """Publish the selected localized notice once after committing a response."""
        quests = profiles()
        quests[1]["action"]["choose_branch"]["notice_ids"] = [40016, 40025]
        with (
            self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            self.take(client, 10003)
            role = self.create(client, "NoticeChoice")
            self.assignment(client, role, CITY)
            client.send(11257, integer(1, PRIOR))
            self.reply(client, 10482)
            client.send(12895, integer(1, PRIOR))
            self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
            self.move(client, RECIPIENT)
            client.send(11257, integer(1, CHOICE))
            self.assert_mission_entry(self.reply(client, 10482)[1], CHOICE, ACCEPTED)
            self.choose(client, 1)
            self.assertEqual(self.reply(client, 12550), {1: CHOICE, 2: 1})
            self.assertEqual(self.reply(client, CENTRE_NOTICE), {1: b"#{40025}"})
            self.choose(client, 0)
            self.assertFalse(any(opcode == CENTRE_NOTICE for opcode, _ in packets_through_heartbeat(client)))
            self.assertEqual(self.state(game, role), ([TURNED_IN, None, ACCEPTED], RIGHT, 11))

    def test_choice_adds_a_contact_without_replacing_the_ordinary_mission_route(self):
        """Keep the old path playable and deliver a chosen successor at the menu contact."""
        quests = profiles()
        for child in quests[2:]:
            old_contact = quests[0]["npc"]
            child.update(npc=old_contact, turn_in_npc=old_contact, prerequisite_id=PRIOR, choice_alternative=True)

        def finish(client, mission, actor):
            """Report a speaking objective and claim its reward at the same actor."""
            client.send(10254, integer(1, mission) + integer(3, 3) + integer(4, actor))
            self.assertEqual(self.reply(client, 11827), {1: mission, 2: 0, 3: COMPLETED})
            client.send(12895, integer(1, mission))
            self.assertEqual(self.reply(client, 12550), {1: mission, 2: 1})

        with self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for using_choice in (False, True):
                with self.subTest(using_choice=using_choice):
                    with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                        self.take(client, 10003)
                        role = self.create(client, "MenuContact" if using_choice else "OldContact")
                        self.assignment(client, role, CITY)
                        client.send(11257, integer(1, PRIOR))
                        self.assert_mission_entry(self.reply(client, 10482)[1], PRIOR, ACCEPTED)
                        client.send(12895, integer(1, PRIOR))
                        self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                        if using_choice:
                            self.move(client, RECIPIENT)
                            client.send(11257, integer(1, CHOICE))
                            self.assert_mission_entry(self.reply(client, 10482)[1], CHOICE, ACCEPTED)
                            self.choose(client, 1)
                            self.reply(client, 11827)
                            self.assert_mission_entry(self.reply(client, 10482)[1], RIGHT, ACCEPTED)
                            self.assertEqual(self.reply(client, 12550), {1: CHOICE, 2: 1})
                            self.move(client, SPAWN)
                            client.send(11257, integer(1, LEFT))
                            self.assertEqual(self.reply(client, 10482), {2: 0})
                            client.send(10254, integer(1, RIGHT) + integer(3, 3) + integer(4, 6002))
                            self.barrier(client)
                            self.assertEqual(self.state(game, role), ([TURNED_IN, None, ACCEPTED], RIGHT, 11))
                            self.move(client, RECIPIENT)
                            finish(client, RIGHT, 6003)
                            self.assertEqual(self.state(game, role), ([TURNED_IN, None, TURNED_IN], RIGHT, 13))
                        else:
                            client.send(11257, integer(1, LEFT))
                            self.assert_mission_entry(self.reply(client, 10482)[1], LEFT, ACCEPTED)
                            finish(client, LEFT, 6002)
                            self.move(client, RECIPIENT)
                            client.send(11257, integer(1, CHOICE))
                            self.assertEqual(self.reply(client, 10482), {2: 0})
                            self.assertEqual(self.state(game, role), ([None, TURNED_IN, None], None, 2))

    def test_choice_effect_survives_a_shared_successor_and_reconnect(self):
        """Store the chosen option even when both answers open the same quest."""
        quests = profiles()[:-1]
        left, right = [1, 0, 0, 0, 0, 0], [0, -2, 0, 3, 0, 0]
        branches = quests[1]["action"]["choose_branch"]
        branches.update(right_mission_id=LEFT, shared_successor=True, left_deltas=left, right_deltas=right)
        roles = []
        for restart in (False, True):
            with self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
                for index, deltas in enumerate((left, right)):
                    with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                        self.take(client, 10003)
                        if restart:
                            role = roles[index]
                            client.send(11271, integer(1, role))
                            self.reply(client, 12354)
                            self.assignment(client, role, CITY)
                        else:
                            role = self.create(client, f"SharedChoice{index}")
                            roles.append(role)
                            self.assignment(client, role, CITY)
                            client.send(11257, integer(1, PRIOR))
                            self.reply(client, 10482)
                            client.send(12895, integer(1, PRIOR))
                            self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                            self.move(client, RECIPIENT)
                            client.send(11257, integer(1, CHOICE))
                            self.assert_mission_entry(self.reply(client, 10482)[1], CHOICE, ACCEPTED)
                            self.choose(client, 2)
                            self.barrier(client)
                            with game.world.transaction() as database:
                                self.assertIsNone(mission_store.selected_choice_outcome(database, role, CHOICE))
                            client.send(11576, integer(1, (18, 19)[index]) + integer(2, CHOICE))
                            self.reply(client, 11827)
                            self.assert_mission_entry(self.reply(client, 10482)[1], LEFT, ACCEPTED)
                            self.assertEqual(self.reply(client, 12550), {1: CHOICE, 2: 1})
                        self.choose(client, 1 - index)
                        self.barrier(client)
                        with game.world.transaction() as database:
                            self.assertEqual(
                                mission_store.selected_choice_outcome(database, role, CHOICE), (index, tuple(deltas))
                            )
                        self.assertEqual(self.state(game, role), ([TURNED_IN, ACCEPTED, None], LEFT, 11))

    def test_exclusive_menus_merge_into_one_persistent_reward(self):
        """Pay the shared successor once after either dialogue, even across a restart."""
        quests = joined_profiles()
        branches = ((LEFT, LEFT_MENU), (RIGHT, RIGHT_MENU))
        roles = []
        with self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for index, (report, menu) in enumerate(branches):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, f"Joined{index}")
                    roles.append(role)
                    self.assignment(client, role, CITY)
                    client.send(11257, integer(1, PRIOR))
                    self.reply(client, 10482)
                    client.send(12895, integer(1, PRIOR))
                    self.assertEqual(self.reply(client, 12550)[2], 1)
                    self.move(client, RECIPIENT)
                    client.send(11257, integer(1, CHOICE))
                    self.reply(client, 10482)
                    self.choose(client, index)
                    self.reply(client, 11827)
                    self.assert_mission_entry(self.reply(client, 10482)[1], report, ACCEPTED)
                    self.assertEqual(self.reply(client, 12550)[2], 1)
                    client.send(10254, integer(1, report) + integer(3, 3) + integer(4, 6003))
                    self.reply(client, 11827)
                    client.send(12895, integer(1, report))
                    self.assertEqual(self.reply(client, 12550)[2], 1)
                    client.send(11257, integer(1, JOIN))
                    self.assertEqual(self.reply(client, 10482)[2], 0)
                    client.send(11257, integer(1, menu))
                    self.assert_mission_entry(self.reply(client, 10482)[1], menu, ACCEPTED)
                    answer = integer(1, menu) + integer(2, 1 - index) + integer(3, COMPLETED)
                    client.send(12040, answer)
                    self.reply(client, 11827)
                    self.assert_mission_entry(self.reply(client, 10482)[1], JOIN, ACCEPTED)
                    self.assertEqual(self.reply(client, 12550)[2], 1)
                    self.assertEqual(self.state(game, role)[2], 13)

        with self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for index, role in enumerate(roles):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.reply(client, 12354)
                    self.assignment(client, role, CITY)
                    client.send(11257, integer(1, branches[1 - index][1]))
                    self.assertEqual(self.reply(client, 10482)[2], 0)
                    client.send(10254, integer(1, JOIN) + integer(3, 3) + integer(4, 6003))
                    self.reply(client, 11827)
                    for expected in (1, 0):
                        client.send(12895, integer(1, JOIN))
                        self.assertEqual(self.reply(client, 12550)[2], expected)
                    self.assertEqual(self.state(game, role)[2], 30)
                    with game.world.transaction() as database:
                        self.assertEqual(mission_store.selected_successor(database, role, branches[index][1]), JOIN)
                        self.assertIsNone(mission_store.mission_stage(database, role, branches[1 - index][1]))

    def test_existing_successor_survives_enabling_the_choice(self):
        """Keep ordinary predecessor progress and rewards across a profile switch."""
        quests = profiles()
        previous = [
            quests[0],
            *(dict(child, npc=child["turn_in_npc"], prerequisite_id=PRIOR) for child in quests[2:]),
        ]
        for child in previous[1:]:
            del child["choice_prerequisite"]

        def finish_dialogue(client, mission_id):
            """Use the reporting NPC to complete and turn in the existing mission."""
            client.send(10254, integer(1, mission_id) + integer(3, 3) + integer(4, 6003))
            self.assertEqual(self.reply(client, 11827), {1: mission_id, 2: 0, 3: COMPLETED})
            client.send(12895, integer(1, mission_id))
            self.assertEqual(self.reply(client, 12550), {1: mission_id, 2: 1})

        saved = []
        with self.serve(flat_scene(), quest=previous, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for index, heir in enumerate((LEFT, RIGHT)):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, f"LegacyChoice{index}")
                    self.assignment(client, role, CITY)
                    client.send(11257, integer(1, PRIOR))
                    self.assert_mission_entry(self.reply(client, 10482)[1], PRIOR, ACCEPTED)
                    client.send(12895, integer(1, PRIOR))
                    self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                    self.move(client, RECIPIENT)
                    client.send(11257, integer(1, heir))
                    self.assert_mission_entry(self.reply(client, 10482)[1], heir, ACCEPTED)
                    if heir == RIGHT:
                        finish_dialogue(client, heir)
                    saved.append((role, heir, self.state(game, role)))

        with self.serve(flat_scene(), quest=quests, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for role, heir, before in saved:
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.reply(client, 12354)
                    self.assignment(client, role, CITY)
                    self.assertEqual(self.state(game, role), before)
                    client.send(11257, integer(1, CHOICE))
                    self.assertEqual(self.reply(client, 10482), {2: 0})
                    for option in (0, 1):
                        self.choose(client, option)
                        self.barrier(client)
                    self.assertEqual(self.state(game, role), before)
                    if heir == LEFT:
                        finish_dialogue(client, heir)
                    client.send(12895, integer(1, heir))
                    self.assertEqual(self.reply(client, 12550), {1: heir, 2: 0})
                    balance = before[2] + (2 if heir == LEFT else 0)
                    stages = [None, TURNED_IN, None] if heir == LEFT else [None, None, TURNED_IN]
                    self.assertEqual(self.state(game, role), (stages, None, balance))
                    with game.world.transaction() as database:
                        self.assertIsNone(mission_store.selected_choice_outcome(database, role, CHOICE))

    def test_choice_and_rewards_are_atomic_and_immutable_across_restart(self):
        """Take different branches on distinct characters, retry and reconnect."""
        roles = []
        balances = []
        with self.serve(flat_scene(), quest=profiles(), starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for index in range(2):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, f"ChoiceRole{index}")
                    roles.append(role)
                    self.assignment(client, role, CITY)
                    _, _, balance = self.state(game, role)
                    balances.append(balance)
                    self.choose(client, index)
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([None, None, None], None, balance))
                    client.send(11257, integer(1, PRIOR))
                    self.reply(client, 10482)
                    client.send(12895, integer(1, PRIOR))
                    self.assertEqual(self.reply(client, 12550), {1: PRIOR, 2: 1})
                    self.move(client, RECIPIENT)
                    client.send(11257, integer(1, CHOICE))
                    self.assert_mission_entry(self.reply(client, 10482)[1], CHOICE, ACCEPTED)
                    client.send(12895, integer(1, CHOICE))
                    self.assertEqual(self.reply(client, 12550), {1: CHOICE, 2: 0})
                    self.choose(client, 2)
                    self.barrier(client)
                    self.choose(client, index, ACCEPTED)
                    self.barrier(client)
                    self.move(client, SPAWN)
                    self.choose(client, index)
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([ACCEPTED, None, None], None, balance))
                    self.move(client, RECIPIENT)
                    selected = (LEFT, RIGHT)[index]
                    other = (RIGHT, LEFT)[index]
                    with closing(sqlite3.connect(self.database)) as database, database:
                        database.execute(
                            f"CREATE TRIGGER reject_choice BEFORE INSERT ON global_missions WHEN NEW.mission_id = {selected} "
                            "BEGIN SELECT RAISE(ABORT, 'choice rejected'); END"
                        )
                    self.choose(client, index)
                    self.barrier(client)
                    self.assertEqual(self.state(game, role), ([ACCEPTED, None, None], None, balance))
                    with game.world.transaction() as database:
                        self.assertIsNone(mission_store.selected_choice_outcome(database, role, CHOICE))
                    with closing(sqlite3.connect(self.database)) as database, database:
                        database.execute("DROP TRIGGER reject_choice")
                    self.choose(client, index)
                    self.assertEqual(self.reply(client, 11827), {1: CHOICE, 2: 0, 3: COMPLETED})
                    self.assert_mission_entry(self.reply(client, 10482)[1], selected, ACCEPTED)
                    self.assertEqual(self.reply(client, 12550), {1: CHOICE, 2: 1})
                    stages = [TURNED_IN, None, None]
                    stages[index + 1] = ACCEPTED
                    self.assertEqual(self.state(game, role), (stages, selected, balance + 11))
                    self.choose(client, 1 - index)
                    self.barrier(client)
                    client.send(11257, integer(1, other))
                    self.assertEqual(self.reply(client, 10482), {2: 0})
                    self.assertEqual(self.state(game, role), (stages, selected, balance + 11))

        with self.serve(flat_scene(), quest=profiles(), starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            for index, role in enumerate(roles):
                with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.reply(client, 12354)
                    self.assignment(client, role, CITY)
                    selected = (LEFT, RIGHT)[index]
                    client.send(10254, integer(1, selected) + integer(3, 3) + integer(4, 6003))
                    self.assertEqual(self.reply(client, 11827), {1: selected, 2: 0, 3: COMPLETED})
                    client.send(12895, integer(1, selected))
                    self.assertEqual(self.reply(client, 12550), {1: selected, 2: 1})
                    stages = [TURNED_IN, None, None]
                    stages[index + 1] = TURNED_IN
                    self.assertEqual(self.state(game, role), (stages, selected, balances[index] + 13))

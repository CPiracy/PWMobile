"""Exercise distinct defeat groups using the public game connection."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

import test_global_game as fixture
import test_personal_open_defeats as personal
from protocol.fixture_fields import integer

from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    MISSION_ABANDON,
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_LIST,
    MISSION_PARAM,
    TURNED_IN,
    MissionParam,
    MissionSyncList,
)
from pwm.protocol.messages import message_type

MODELS = (personal.MONSTER, personal.MONSTER + 1)
SCENE = replace(
    personal.SCENE_PROFILE,
    npcs=(
        personal.SCENE_PROFILE.npcs[0],
        *(
            replace(actor, data_id=model)
            for actor, model in zip(personal.SCENE_PROFILE.npcs[1:], (MODELS[0], MODELS[0], MODELS[1]), strict=True)
        ),
    ),
)
QUEST = {
    **personal.QUESTS[0],
    "action": {
        "defeat_groups": [
            {"npc_data_id": MODELS[0], "count": 2},
            {"npc_data_id": MODELS[1], "count": 1},
        ]
    },
}
COMBAT = {
    **personal.COMBAT,
    "targets": [{**target, "requires_mission": QUEST["mission_id"]} for target in personal.COMBAT["targets"]],
}


class DefeatGroupTest(TestCase):
    """Derive each slot from its own accepted actor roster and persisted kills."""

    setUp = personal.PersonalDefeatTest.setUp
    serve = personal.PersonalDefeatTest.serve
    ticket = personal.PersonalDefeatTest.ticket
    connect = personal.PersonalDefeatTest.connect
    take = personal.PersonalDefeatTest.take
    take_body = personal.PersonalDefeatTest.take_body
    read_scene = personal.PersonalDefeatTest.read_scene
    replies = personal.PersonalDefeatTest.replies
    select = personal.PersonalDefeatTest.select
    state = personal.PersonalDefeatTest.state

    def test_defeats_in_any_order_survive_reload_and_do_not_finish_another_group(self):
        mission = QUEST["mission_id"]
        with (
            patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
            self.serve(SCENE, quest=[QUEST], combat=COMBAT, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
        ):
            role = game.create_role("local", "DistinctGroups", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            peer = game.create_role("local", "DistinctPeer", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(MISSION_ACCEPT, integer(1, mission))
                packet = message_type("AcceptMissionResult").FromString(self.take_body(client, MISSION_ACCEPT_RESULT))
                self.assertEqual(packet.mission.target_count, 2)
                self.replies(client)
                for actor, update in (
                    (personal.ACTORS[2], (1, 1)),
                    (personal.ACTORS[2], None),
                    (personal.ACTORS[0], (0, 1)),
                ):
                    clock.return_value += 1_000_000_000
                    client.send(12890, integer(1, 42001) + integer(2, actor))
                    parameters = [
                        MissionParam.FromString(payload)
                        for command, payload in self.replies(client)
                        if command == MISSION_PARAM
                    ]
                    self.assertEqual(
                        [(item.target_index, item.value) for item in parameters], [update] if update else []
                    )
                self.assertEqual(self.state(game, role)[mission], (ACCEPTED, 2))
                self.assertEqual(self.state(game, peer), {})
                client.send(MISSION_COMMIT, integer(1, mission))
                self.assertEqual(self.take(client, 12550)[2], 0)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                packets = self.select(client, role)
                snapshot = next(
                    MissionSyncList.FromString(payload) for command, payload in packets if command == MISSION_LIST
                )
                targets = next(row.targets for row in snapshot.missions if row.mission_id == mission)
                self.assertEqual(
                    [(row.state, row.parameters[0]) for row in targets[:2]], [(ACCEPTED, 1), (COMPLETED, 1)]
                )
                clock.return_value += 1_000_000_000
                client.send(12890, integer(1, 42001) + integer(2, personal.ACTORS[1]))
                count = next(
                    MissionParam.FromString(payload)
                    for command, payload in self.replies(client)
                    if command == MISSION_PARAM
                )
                self.assertEqual((count.target_index, count.value), (0, 2))
                self.replies(client)
                self.assertEqual(self.state(game, role)[mission], (COMPLETED, 3))
                for expected in (1, 0):
                    client.send(MISSION_COMMIT, integer(1, mission))
                    self.assertEqual(self.take(client, 12550)[2], expected)
                    self.replies(client)
                self.assertEqual(self.state(game, role)[mission], (TURNED_IN, 3))

    def test_rejects_a_roster_with_the_right_total_in_the_wrong_group(self):
        wrong = replace(SCENE, npcs=(*SCENE.npcs[:-1], replace(SCENE.npcs[-1], data_id=MODELS[0])))
        with self.assertRaisesRegex(ValueError, "exact personal open targets"):
            with self.serve(wrong, quest=[QUEST], combat=COMBAT):
                pass

    def test_abandon_resets_every_group_before_reacceptance(self):
        mission = QUEST["mission_id"]
        with self.serve(SCENE, quest=[QUEST], combat=COMBAT, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
            role = game.create_role("local", "DistinctReset", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(MISSION_ACCEPT, integer(1, mission))
                self.replies(client)
                client.send(12890, integer(1, 42001) + integer(2, personal.ACTORS[2]))
                self.assertIn(MISSION_PARAM, {command for command, _ in self.replies(client)})
                client.send(MISSION_ABANDON, integer(1, mission))
                self.replies(client)
                client.send(MISSION_ACCEPT, integer(1, mission))
                self.replies(client)
                self.assertEqual(self.state(game, role)[mission], (ACCEPTED, 0))
                with game.world.transaction() as database:
                    self.assertEqual(game.target_health(database, role, game.scenes[personal.SCENE]), {})

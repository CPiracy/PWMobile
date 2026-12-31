"""Verify the 916 to 257 follow-up on loopback with the 713 prerequisite prepared."""

from contextlib import closing
from heapq import heappop, heappush
import json
from math import dist
from pathlib import Path
import sys
import unittest


LAB = Path(__file__).resolve().parent
SCRATCH = LAB.parents[1]
INTEGRATION = LAB.parent / "experiments"
AMBER = SCRATCH / "pwm-1600-amber/lab"
TABLES = SCRATCH.parent / "work/mobile-caches/Global_com.pwrd.pwm_1.799.0_ASTC_3715/ResData/EN/Table"
sys.path.insert(0, str(INTEGRATION))

from global_game import load_scene
from global_item_data import backpack_from_tables
from global_missions import COMPLETED, TURNED_IN, mission_stage
from test_global_game import GlobalGameTest, LAB_STARTING_STATS, TEST_KEY, integer, position, scalar_fields


def get_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def ground_route(scene, destination):
    grid, start = scene.ground, tuple(scene.spawn)
    begin = grid.cell_at(start[0], start[2])
    end = grid.cell_at(destination[0], destination[2])
    xlo, xhi = min(begin[0], end[0]) - 20, max(begin[0], end[0]) + 20
    zlo, zhi = min(begin[1], end[1]) - 20, max(begin[1], end[1]) + 20
    queue, best, previous = [(dist(start, destination), 0, start)], {start: 0}, {}
    while queue:
        _, cost, here = heappop(queue)
        if cost != best[here]:
            continue
        if dist(here, destination) < 1.5:
            onward = []
            while here != start:
                onward.append(here)
                here = previous[here]
            return list(reversed(onward))
        x, z = grid.cell_at(here[0], here[2])
        for ix in range(max(xlo, x - 1), min(xhi, x + 1) + 1):
            for iz in range(max(zlo, z - 1), min(zhi, z + 1) + 1):
                xx, zz = (ix + 0.5) * grid.step, (iz + 0.5) * grid.step
                for yy in grid.surfaces_at(xx, zz):
                    there = (xx, yy, zz)
                    walk = cost + dist(here, there)
                    if walk >= best.get(there, float("inf")) or not scene.accepts_move(here, there):
                        continue
                    best[there], previous[there] = walk, here
                    heappush(queue, (walk + dist(there, destination), walk, there))
    raise ValueError("No valid walking route through the tested area to Horse Vendor")


class FollowUpQuestProbe(GlobalGameTest):
    def test_receive_reward_and_guard_objective_on_original_terrain(self):
        quest, follow_up = get_json(LAB / "chain-with-guard.json")[-2:]
        scene = load_scene(LAB / "scene-with-guard.json")
        bag = backpack_from_tables(TABLES, get_json(AMBER / "amber-bag.json"),
                                   mount_skins=get_json(AMBER / "mount-skins.json"))
        parent = {"scene_class": 11, "mission_id": 713, "npc": quest["npc"],
                  "action": {"complete_on_accept": True}}
        stats = {"4:0": LAB_STARTING_STATS["1:0"]}
        command = integer(1, 916)
        path = ground_route(scene, tuple(quest["turn_in_npc"]["position"]))
        with self.serve(scene, quest=[parent, quest, follow_up], bag=bag, starting_stats=stats) as (web, game):
            _, ticket = self.ticket(web, TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "HorseMerchantProbe", profession=4)
                self.read_scene(client, role, config={587: 0, 801: 1})
                client.send(10276, integer(1, 1))
                for _ in scene.npcs:
                    self.take(client, 10870)
                self.take(client, 11606)
                self.take(client, 10431)
                self.assertEqual(self.take(client, 12336), {1: 0, 2: 2**64 - 1})
                self.take(client, 12432)
                self.take(client, 12432)
                self.take(client, 11306)
                client.send(11257, command)
                self.assertEqual(self.take(client, 10482), {2: 0})
                with closing(web.connect()) as database, database:
                    database.execute("""
                        INSERT INTO global_missions (character_id, mission_id, stage) VALUES (?, ?, ?)
                    """, (role, 713, TURNED_IN))
                client.send(11257, command)
                self.assertEqual(self.take(client, 10482)[2], 1)
                self.assertEqual(self.take(client, 11827), {1: 916, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: 916, 2: 0, 3: 2})
                client.send(12895, command)
                self.assertEqual(self.take(client, 12550), {1: 916, 2: 0})
                for waypoint in path:
                    client.send(13032, position(waypoint))
                self.flush_commands(client)
                client.send(12895, command)
                self.assertEqual(self.take(client, 11468), {1: 28})
                reward = self.take(client, 10408)
                item_id, _, bound, count = [dict(scalar_fields(reward[3]))[tag] for tag in (1, 2, 3, 4)]
                self.assertEqual((reward[1], reward[2], item_id, bound, count), (0, 0, 20136, 1, 1))
                self.assert_mission_entry(self.take(client, 10482)[1], 257, 1)
                self.assertEqual(self.take(client, 11827), {1: 257, 2: 0, 3: 1})
                self.assertEqual(self.take(client, 11827), {1: 257, 2: 0, 3: 2})
                self.assertEqual(self.take(client, 12432), {1: role, 9: 28, 10: 40})
                self.assertEqual(self.take(client, 12550), {1: 916, 2: 1})
                client.send(12895, command)
                self.assertEqual(self.take(client, 12550), {1: 916, 2: 0})
                self.flush_commands(client)
                with closing(web.connect()) as database:
                    self.assertEqual(mission_stage(database, role, 916), TURNED_IN)
                    self.assertEqual(mission_stage(database, role, 257), COMPLETED)
                    stacks = database.execute("SELECT item_id,bound,quantity FROM global_bag").fetchall()
                    self.assertEqual(list(map(tuple, stacks)), [(20136, 1, 1)])
        guard_position = tuple(follow_up["turn_in_npc"]["position"])
        self.assertTrue(scene.accepts_saved_position(guard_position, scene.ground_profile))
        print(json.dumps({"mission": 916, "follow_up": 257, "follow_up_stage": COMPLETED, "prerequisite_prepared": 713, "waypoints": len(path),
                          "item": 20136, "bound": True, "count": 1, "experience": 28, "silver": 40}))


if __name__ == "__main__":
    unittest.main(defaultTest="FollowUpQuestProbe.test_receive_reward_and_guard_objective_on_original_terrain")

"""Play the mounted level-19 rank, Paperclip and ordinary milestones over TCP."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from math import dist
from pathlib import Path
from socket import IPPROTO_TCP, TCP_NODELAY
from unittest.mock import patch

import test_global_game as fixture
from acceptance_navigation import cache_route_searches, dry_step, route_to
from acceptance_profile import load_profile, serve_profile
from acceptance_starts import check_reach_after_walk
from loopback_client import integer, position
from protocol.fixture_fields import scalar_fields
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.config.mission_trade_cycle import entry_offer
from pwm.db import gem_sockets, mission_periods, missions, titles
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import SHOW_DAMAGE, USE_SKILL
from pwm.game.global_equipment import load_equipment
from pwm.game.global_game import ENTER_SCENE_OK, MOVE
from pwm.game.global_ground_items import DROP_ITEM_INFO, PICKUP_ITEM, PICKUP_RESULT
from pwm.game.global_inventory import load_bag
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_OPERATE_NPC,
    MISSION_SPECIAL_OPERATE,
    MissionArea,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT

ACCOUNT, ROLE_ID = "role4x0", 9
ACCOUNTS = {ACCOUNT: fixture.TEST_KEY}
CASE = fixture.GlobalGameTest()


def fields(packets, wanted):
    """Return scalar packet fields in the order received for one opcode."""
    return [dict(scalar_fields(body)) for opcode, body in packets if opcode == wanted]


@dataclass
class Clock:
    """Advance authored movement and respawn delays without waiting on the test host."""

    value: float

    def __call__(self):
        """Provide current seconds for normal server clock reads."""
        return self.value


@dataclass
class Career:
    """Control one earned role and observe its committed state through packet barriers."""

    game: object
    client: object
    clock: Clock
    role_id: int = ROLE_ID
    account: str = ACCOUNT

    def request(self, opcode, *values):
        """Send the regular protocol command and drain its synchronous replies."""
        self.client.send(opcode, b"".join(integer(key, value) for key, value in values))
        return packets_through_heartbeat(self.client)

    def role(self):
        """Read the baseline role's latest authoritative state."""
        return self.game.role(self.account, self.role_id)

    def scene(self):
        """Get the active public or personal map of the saved role."""
        return self.game.scenes[self.role()["scene_class"]]

    def stage(self, mission):
        """Read a single mission stage after the server's transaction commits."""
        with self.game.world.transaction() as connection:
            return missions.mission_stage(connection, self.role_id, mission)

    def holdings(self):
        """Read cumulative earned XP, silver and spirit without issuing any grants."""
        role = self.role()
        rules = self.game.automatic_progression.rules[role["profession"]]
        total = sum(rules[level][0] for level in range(1, role["level"])) + role["experience"]
        with self.game.world.transaction() as connection:
            silver = wallet_balance(connection, self.role_id, SILVER_COIN, self.game.wallet_defaults[SILVER_COIN])
        return total, silver, role["skill_soul"] or 0

    def acknowledge(self, replies, target):
        """Confirm an actual entry packet before beginning any movement."""
        (assignment,) = fields(replies, 10954)
        assert (assignment[1], assignment[5]) == (target, self.role_id)
        self.request(ENTER_SCENE_OK, (1, 1))
        assert self.scene().class_id == target

    def walk(self, area, *, require_step=False, pickup=False, dry_only=True):
        """Follow supported terrain and verify the persisted final position.

        Args:
            area: Requested grounded or underwater objective.
            require_step: Force an actual movement even when already in reach.
            pickup: Choose the checked pickup approach for an interaction.
            dry_only: Stay on dry terrain unless the route explicitly permits swimming.
        """
        scene, role = self.scene(), self.role()
        start = tuple(role[axis] for axis in "xyz")
        steps = route_to(scene, start, area, require_step=require_step, pickup=pickup, dry_only=dry_only)
        anchor, previous = start, start
        speed = scene.move_speed or 3.6
        short = []
        for endpoint in steps:
            moved = dry_step(scene, anchor, endpoint) if dry_only else scene.accepts_move(anchor, endpoint)
            if dist(anchor, endpoint) > speed or not moved:
                assert anchor != previous
                short.append(previous)
                anchor = previous
            previous = endpoint
        if previous != anchor:
            short.append(previous)
        for waypoint in short:
            self.clock.value += 1
            self.client.send(MOVE, position(waypoint))
            assert not fields(packets_through_heartbeat(self.client), 10049), waypoint
        saved = self.role()
        assert tuple(saved[axis] for axis in "xyz") == previous

    def transfer(self, target):
        """Walk to a Feitian marker and take the ordinary public transfer."""
        origin = self.scene().class_id
        (route,) = (route for route in self.scene().feitian_routes if route.destination_scene == target)
        self.walk(route.entrance)
        self.acknowledge(self.request(12687, (1, target)), target)
        print(json.dumps({"transfer": [origin, target]}), flush=True)

    def accept(self, mission_id, expected=True):
        """Assert the native acceptance result, including denied requests."""
        response = request_result(self.client, MISSION_ACCEPT, mission_id, MISSION_ACCEPT_RESULT)
        assert response[2] == int(expected), (mission_id, response)

    def commit(self, mission_id, expected=True):
        """Assert whether the actual reward transaction accepted this turn-in."""
        response = request_result(self.client, MISSION_COMMIT, mission_id, MISSION_COMMIT_RESULT)
        assert response == {1: mission_id, 2: int(expected)}, (mission_id, response)

    def victory(self, actor, target_id, health):
        """Defeat one authoritative target through basic attack requests."""
        attack = self.game.basic_attack_for(self.role())
        self.walk(MissionArea(actor.position, min(0.85, attack.effect.radius)))
        while health > 0:
            self.clock.value += attack.effect.cooldown_ms / 1000 + 0.1
            packets = self.request(USE_SKILL, (1, attack.skill_id), (2, target_id))
            (damage,) = (entry[3] for entry in fields(packets, SHOW_DAMAGE) if entry[1] == target_id)
            assert damage > 0
            health -= damage
        return packets

    def shared_target(self, target_id, *, respawn=False):
        """Get the current published life, optionally allowing its real respawn deadline."""
        scene = self.scene()
        for actor, wire, state in self.game.shared_target_snapshot(scene):
            if actor.server_id != target_id:
                continue
            if not state.hp and respawn:
                self.clock.value = max(self.clock.value, state.respawn_at_ms / 1000 + 0.05)
                self.game.service_actions()
                packets_through_heartbeat(self.client)
                return self.shared_target(target_id)
            assert state.hp and wire is not None, (target_id, state)
            return actor, wire, state.hp
        raise AssertionError(f"Unknown shared target {target_id} in scene {scene.class_id}")

    def finish_objective(self, quest):
        """Supply the mounted dialogue, pickup, combat or walking objective."""
        if self.stage(quest.mission_id) == missions.COMPLETED:
            return
        if quest.speak:
            report = quest.turn_in_npc
            self.walk(report.area)
            (actor,) = (
                actor.server_id
                for actor in self.scene().npcs
                if actor.data_id == report.data_id and actor.position[::2] == report.area.position[::2]
            )
            self.request(MISSION_OPERATE_NPC, (1, quest.mission_id), (3, 3), (4, actor))
        elif quest.item_operation:
            source = quest.item_operation
            (target_id,) = (actor.server_id for actor in self.scene().npcs if actor.data_id == source.source_id)
            packets = self.victory(*self.shared_target(target_id))
            (drop,) = (row[1] for row in fields(packets, DROP_ITEM_INFO) if row[3] == source.item_id)
            assert fields(self.request(PICKUP_ITEM, (1, drop)), PICKUP_RESULT) == [{1: drop, 2: 0}]
        elif quest.copy_scene:
            source = self.scene()
            room = self.game.scenes[quest.copy_scene.scene_class]
            self.acknowledge(self.request(MISSION_SPECIAL_OPERATE, (1, quest.mission_id)), room.class_id)
            for target in quest.copy_scene.defeat_targets:
                actor = next(actor for actor in room.npcs if actor.server_id == target)
                packets = self.victory(actor, target, self.game.combat_targets[room.class_id, target].hp)
            self.acknowledge(packets, source.class_id)
        else:
            self.walk(quest.action, require_step=True)
            check_reach_after_walk(self.client, quest, self.game.world, self.role_id)

    def finish(self, mission_id):
        """Accept, complete and collect one ordinary award through native commands."""
        quest = self.game.missions[mission_id]
        self.walk(quest.npc.area)
        if self.stage(mission_id) is None:
            self.accept(mission_id)
        if not quest.progression_objective:
            if self.stage(mission_id) == missions.ACCEPTED:
                self.commit(mission_id, False)
            self.finish_objective(quest)
        self.walk(quest.turn_in_npc.area)
        before = self.holdings()
        self.commit(mission_id)
        self.commit(mission_id, False)
        assert self.stage(mission_id) == missions.TURNED_IN
        actual = tuple(after - previous for previous, after in zip(before, self.holdings(), strict=True))
        assert actual == (quest.experience, quest.silver, quest.skill_soul), (mission_id, actual)
        print(json.dumps({"mission": mission_id, "level": self.role()["level"], "awards": actual}), flush=True)

    def train(self, goal):
        """Earn a checkpoint through actual target defeats and their configured XP ranges."""
        victories, gained = 0, 0
        while self.role()["level"] < goal:
            level = self.role()["level"]
            choices = [
                (server_id, target)
                for (scene_id, server_id), target in self.game.combat_targets.items()
                if scene_id == self.scene().class_id and target.experience_levels and target.experience_for(level)
            ]
            assert choices, (self.scene().class_id, level, goal)
            server_id, target = choices[victories % len(choices)]
            before = self.holdings()[0]
            packets = self.victory(*self.shared_target(server_id, respawn=True))
            assert fields(packets, 11468) == [{1: target.experience}]
            assert self.holdings()[0] - before == target.experience
            victories += 1
            gained += target.experience
        assert self.role()["level"] == goal
        print(
            json.dumps({"level": goal, "xp": self.holdings()[0], "victories": victories, "combat_xp": gained}),
            flush=True,
        )

    def paperclip(self, expected=True):
        """Use the real daily level gate and pay every accepted exchange exactly once."""
        office = self.game.trade_office
        moment, day = office._calendar_time()
        cycle = office.cycle
        chosen = entry_offer(cycle, self.role_id, cycle.activity.minimum_level, moment, None, day=day)
        variant = next(variant for variant in cycle.variants if variant.root_mission_id == chosen.root_mission_id)
        giver = variant.steps[0].giver
        self.walk(MissionArea(tuple(giver.position), giver.radius))
        before = self.holdings()
        self.accept(variant.root_mission_id, expected)
        self.accept(variant.root_mission_id, False)
        if expected:
            for step in variant.steps:
                self.commit(step.mission_id, False)
                recipient = step.recipient
                self.walk(MissionArea(tuple(recipient.position), recipient.radius))
                self.commit(step.mission_id)
                self.commit(step.mission_id, False)
            self.accept(variant.root_mission_id, False)
        delta = tuple(after - prior for prior, after in zip(before, self.holdings(), strict=True))
        assert delta == ((variant.total_experience, variant.total_silver, 0) if expected else (0, 0, 0))
        with self.game.world.transaction() as connection:
            state = mission_periods.latest(connection, self.role_id, cycle.statistics_id)
        assert (state is not None) == expected
        if state:
            assert state.root_mission_id == variant.root_mission_id and state.next_mission_id is None
        print(
            json.dumps({"paperclip": variant.root_mission_id, "level": self.role()["level"], "paid": delta}), flush=True
        )


@contextmanager
def selected(game, clock, role_id=ROLE_ID, *, account=ACCOUNT, ticket=fixture.TEST_KEY):
    """Log into the copied career by its ordinary account and role selection."""
    with CASE.connect(game, CASE.ticket(game.world, ticket)[1]) as client:
        client.socket.setsockopt(IPPROTO_TCP, TCP_NODELAY, 1)
        CASE.take(client, LOGIN_RESULT)
        career = Career(game, client, clock, role_id, account)
        career.acknowledge(career.request(11271, (1, role_id)), career.scene().class_id)
        yield career


def mount_training_gem(career):
    """Equip the workshop weapon and install its issued stone through native commands."""
    loadout = career.game.training_socket.loadouts[str(career.role()["profession"])]
    with career.game.world.transaction() as connection:
        bag = load_bag(connection, career.role_id).values()
        stone = next(item for item in bag if item.item_id == loadout.gem_id)
        weapon = load_equipment(connection, career.role_id).get(0)
        old_gem = gem_sockets.role_gem(connection, career.role_id)
        spare = (
            next(item for item in bag if item.item_id == loadout.item_id)
            if weapon is None or weapon.item_id != loadout.item_id
            else None
        )
    if spare is not None:
        assert fields(career.request(11816, (1, spare.guid)), 10408)
    if old_gem is not None:
        assert fields(career.request(10163, (1, 2), (2, 0), (3, 2**64 - 1)), 11732) == [{1: 2}]
    assert fields(career.request(10163, (1, 1), (2, 0), (3, stone.guid)), 11732) == [{1: 1}]
    with career.game.world.transaction() as connection:
        assert gem_sockets.role_gem(connection, career.role_id) == loadout.gem_id


def finish_socket_lesson(career):
    """Prove the level-15 floor and complete one native inlay before earning Attuned."""
    quest = career.game.missions[1964]
    career.train(14)
    career.walk(quest.npc.area)
    career.accept(1964, False)
    career.train(15)
    career.walk(quest.npc.area)
    career.accept(1964)
    career.commit(1964, False)
    mount_training_gem(career)
    career.finish(1964)
    report = career.game.missions[1953]
    career.walk(report.npc.area)
    career.accept(1953)
    career.commit(1953, False)


def finish_attuned(career, with_survey):
    """Reach level 19 with combat, fight for the new rank and collect its report."""
    for key in (2000, 2346, 2347, 2001, 2002, 2273, 2274, 473, 479, 2055):
        career.finish(key)
    assert career.role()["level"] == 9
    assert career.game.earned_cultivation_level(career.role_id) == 11
    higher = next(
        key
        for (scene_id, key), target in career.game.combat_targets.items()
        if scene_id == career.scene().class_id and target.experience_levels == (19, 24)
    )
    before = career.holdings()
    assert not fields(career.victory(*career.shared_target(higher)), 11468)
    assert career.holdings() == before
    for key in (2058, 2059):
        career.walk(career.game.missions[key].npc.area)
        career.accept(key, False)
    if with_survey:
        finish_socket_lesson(career)
    career.train(19)
    career.walk(career.game.missions[2059].npc.area)
    career.accept(2059, False)
    for key in (2058, 2059, 2245):
        career.finish(key)
    assert career.game.earned_cultivation_level(career.role_id) == 21
    if with_survey:
        career.finish(1953)
        career.walk(career.game.missions[480].npc.area)
        career.accept(480, False)
        career.train(20)
        career.finish(480)


def finish_milestones(career):
    """Earn and collect the level-35, -40 and -45 reports on their real routes."""
    for key in (4, 504, 580, 521, 559, 561, 562, 597, 598, 657, 659, 660, 661, 664, 456, 558, 586, 671, 678):
        career.finish(key)
    career.train(24)
    career.transfer(6)
    career.paperclip(False)
    career.transfer(11)
    career.train(25)
    career.transfer(6)
    career.paperclip()
    for key, level in ((581, 35), (692, 40), (1952, 45)):
        quest = career.game.missions[key]
        if career.scene().class_id != quest.scene_class:
            career.transfer(quest.scene_class)
        career.walk(quest.npc.area)
        career.accept(key)
        career.commit(key, False)
        if career.scene().class_id != 6:
            career.transfer(6)
        career.train(level)
        if career.scene().class_id != quest.scene_class:
            career.transfer(quest.scene_class)
        career.finish(key)
        assert career.role()["level"] == level


def test_mounted_late_progression_tcp(tmp_path):
    """Start at an earned level four, prove all later gates and restart the world."""
    profile = load_profile()
    with_survey = os.getenv("PWM_REQUIRE_VEIN") == "1"
    source = Path(os.environ["PWM_LEVEL_NINE_START_DB"]).resolve(strict=True)
    database = tmp_path / "levels.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(database)) as dst,
    ):
        src.backup(dst)

    clock = Clock(datetime(2026, 12, 26, 4, tzinfo=timezone.utc).timestamp())
    with (
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        cache_route_searches(),
    ):
        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role()["profession"], career.role()["level"], career.role()["experience"]) == (4, 4, 272)
            assert career.stage(1959) == missions.TURNED_IN
            for destination in (38, 91):
                career.transfer(destination)
                career.transfer(11)
            finish_attuned(career, with_survey)
            finish_milestones(career)
            ending = career.role(), career.holdings()

        with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock) as career:
            assert (career.role(), career.holdings()) == ending
            assert game.earned_cultivation_level(ROLE_ID) == 21
            for key in (2058, 2059, 2245, 581, 692, 1952):
                assert career.stage(key) == missions.TURNED_IN
            if with_survey:
                for key in (1964, 1953, 480):
                    assert career.stage(key) == missions.TURNED_IN
            with game.world.transaction() as connection:
                assert {104, 151} <= {key for key, _ in titles.load_titles(connection, ROLE_ID)}
                saved = mission_periods.latest(connection, ROLE_ID, game.trade_office.cycle.statistics_id)
                assert saved is not None and saved.next_mission_id is None
            print(json.dumps({"restarted": True, "level": career.role()["level"], "rank": 21}), flush=True)

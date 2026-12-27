"""Configuration for a native party-ready dungeon with its own admission point."""

from dataclasses import dataclass

from pwm.db import dungeon_trials
from pwm.db import missions as mission_store
from pwm.db.errors import IntegrityError
from pwm.game.global_missions import ACCEPTED, COMPLETED, MissionArea, parse_area, positive_item_integer
from pwm.game.global_party import TEAM_SIZE
from pwm.game.global_world_time import world_day


@dataclass(frozen=True)
class DungeonRoute:
    """Identify a concrete copy within an activity family."""

    activity_id: int
    minimum_level: int
    minimum_members: int
    seconds: int
    entrance: MissionArea

    @classmethod
    def parse(cls, config):
        """Read a timed dungeon route and an authenticated party size range."""
        keys = {"activity_id", "minimum_level", "minimum_members", "seconds"}
        if (
            not isinstance(config, dict)
            or config.keys() != keys | {"position", "radius"}
            or any(not positive_item_integer(config[key]) for key in keys)
            or not 2 <= config["minimum_members"] <= TEAM_SIZE
        ):
            raise ValueError("A group dungeon requires an activity, admission levels and a timed visit")
        return cls(**{key: config[key] for key in keys}, entrance=parse_area(config["position"], config["radius"]))


def qualifying_counts(database, role_id, quest, day):
    """Read the actual number of earned visits in each required family."""
    counts = dungeon_trials.counts(database, role_id, quest.mission_id, day)
    return tuple(min(goal.count, counts.get(goal.activity_id, 0)) for goal in quest.dungeon_thresholds)


def record_victory(server, database, scene, role_id, account_id):
    """Credit a registered instance once and settle the qualifying daily assignment."""
    activity = scene.group_dungeon.activity_id
    day = world_day(server.world.clock())
    for quest in server.dungeon_missions.get(activity, ()):
        if mission_store.mission_stage(database, role_id, quest.mission_id) != ACCEPTED:
            continue
        goals = {goal.activity_id: goal.count for goal in quest.dungeon_thresholds}
        counts = dungeon_trials.counts(database, role_id, quest.mission_id, day)
        if counts.get(activity, 0) >= goals[activity]:
            continue
        if not dungeon_trials.record_clear(database, role_id, quest.mission_id, scene.instance, activity, day):
            continue
        counts[activity] = counts.get(activity, 0) + 1
        if not all(counts.get(family, 0) >= threshold for family, threshold in goals.items()):
            continue
        if not quest.advance(database, role_id, ACCEPTED, COMPLETED):
            raise IntegrityError("Could not verify the completed dungeon thresholds")
        if server.change_mission(account_id, role_id, quest, commit=True, database=database) is None:
            raise IntegrityError("Could not settle the completed dungeon thresholds")

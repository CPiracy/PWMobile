"""Bind authored movement checkpoints to their owner's private arrival scene."""

from dataclasses import dataclass
from math import dist

from pwm.db import missions as mission_store
from pwm.db.missions import ACCEPTED, TURNED_IN
from pwm.game.global_flight import practice_air_position
from pwm.game.global_jump import surface
from pwm.game.global_missions import MissionProfile


@dataclass(frozen=True)
class MovementRoute:
    """Hold the one ordered chain associated with a private scene."""

    scene_class: int
    checkpoints: tuple[MissionProfile, ...]

    @property
    def entry(self):
        """Return the public mission that authorizes entry to this route."""
        return self.checkpoints[0]

    def pending(self, database, role_id):
        """Return the first unpaid checkpoint only when this role has accepted it.

        Args:
            database: Transaction containing current mission stages.
            role_id: Character whose course progress is queried.

        Returns:
            The eligible active checkpoint or None before admission or after completion.
        """
        stages = mission_store.access_stages(database, role_id, (quest.mission_id for quest in self.checkpoints))
        for quest in self.checkpoints:
            stage = stages.get(quest.mission_id)
            if stage != TURNED_IN:
                return quest if stage == ACCEPTED and quest.prerequisite_met(database, role_id) else None
        return None

    def contains_role(self, database, role, scene):
        """Check the character's exact assignment and private entry receipt.

        Args:
            database: Transaction containing role and arrival state.
            role: Stored character currently acting in the private scene.
            scene: Live private scene instance.

        Returns:
            Whether the role can use route movement in this instance.
        """
        return (
            bool(role["hp"])
            and role["scene_class"] == scene.class_id == self.scene_class
            and role["scene_instance"] == scene.instance == role["id"]
            and role["ground_profile"] == scene.ground_profile
            and mission_store.mission_arrival(database, role["id"], self.entry.mission_id) == scene.class_id
        )


def movement_routes(missions, scenes, *, scene_players):
    """Build one continuous route for each movement-only private room.

    Args:
        missions: Effective quest rules in prerequisite order.
        scenes: All registered scene templates.
        scene_players: Whether authenticated scene players are tracked.

    Returns:
        Route configurations indexed by their private scene.

    Raises:
        ValueError: A movement objective lacks a reachable chain or terrain support.
    """
    movement = {key: quest for key, quest in missions.items() if quest.movement_checkpoint is not None}
    routes, registered = {}, set()
    for entry in movement.values():
        if entry.arrival_scene is None:
            continue
        scene = scenes.get(entry.arrival_scene)
        if (
            not scene_players
            or scene is None
            or not scene.arrival_only
            or scene.exit_to != entry.scene_class
            or any(quest.arrival_scene == scene.class_id and quest is not entry for quest in missions.values())
            or any(
                quest.copy_scene is not None and quest.copy_scene.scene_class == scene.class_id
                for quest in missions.values()
            )
        ):
            raise ValueError(f"Movement route {entry.mission_id} requires an exclusive private scene and public exit")
        sequence, quest = [], entry
        while quest.mission_id in movement:
            checkpoint = quest.movement_checkpoint
            if (
                quest is not entry
                and (quest.scene_class != scene.class_id or quest.arrival_scene is not None)
                or checkpoint.mode != entry.movement_checkpoint.mode
            ):
                raise ValueError(f"Movement checkpoint {quest.mission_id} belongs to a different route")
            validate_checkpoint(scene, quest, sequence)
            sequence.append(quest)
            successor = missions.get(quest.auto_accept_next)
            if successor is None or successor.prerequisites != (quest.mission_id,):
                raise ValueError(f"Movement checkpoint {quest.mission_id} requires one automatic successor")
            quest = successor
        if not quest.speak or quest.scene_class != entry.scene_class:
            raise ValueError(f"Movement route {entry.mission_id} requires a public report at its exit")
        routes[scene.class_id] = MovementRoute(scene.class_id, tuple(sequence))
        registered.update(quest.mission_id for quest in sequence)
    if set(movement) != registered:
        raise ValueError("A movement checkpoint lacks its admitted private route")
    for scene in scenes.values():
        if (
            getattr(scene, "arrival_only", False)
            and (getattr(scene, "practice_jump", False) or getattr(scene, "practice_flight", None) is not None)
            and scene.class_id not in routes
        ):
            raise ValueError("Private jump or flight requires an admitted movement route")
    return routes


def validate_checkpoint(scene, quest, earlier):
    """Reject ambiguous targets or movement modes unsupported by the scene.

    Args:
        scene: Registered private scene template.
        quest: Mission whose checkpoint needs validation.
        earlier: Earlier missions in the same route.

    Raises:
        ValueError: The checkpoint overlaps or cannot be reached in the configured mode.
    """
    target = quest.movement_checkpoint
    landing = target.landing
    if landing.contains(scene.spawn) or any(
        dist(landing.position, previous.movement_checkpoint.landing.position)
        <= landing.radius + previous.movement_checkpoint.landing.radius
        for previous in earlier
    ):
        raise ValueError(f"Movement checkpoint {quest.mission_id} overlaps the spawn or an earlier target")
    if target.mode == "fly":
        profile = scene.practice_flight
        supported = (
            profile is not None
            and not scene.practice_jump
            and practice_air_position(scene.ground, landing.position, highest=profile.highest_surface)
        )
    else:
        supported = (
            scene.practice_jump
            and scene.practice_flight is None
            and scene.jump_landing is None
            and surface(scene.ground, landing.position) is not None
            and surface(scene.ground, target.departure.position) is not None
        )
    if not supported:
        raise ValueError(f"Movement checkpoint {quest.mission_id} requires compatible POLE terrain and movement")

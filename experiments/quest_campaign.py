"""Join public quest steps and isolated battles using the mounted mission graph."""

from graphlib import TopologicalSorter
from math import dist
from typing import Literal

from acceptance_navigation import cache_route_searches, route_to
from attach_quest_dialogues import contact_point
from pwm.config.base import Model
from pwm.config.mission_catalog import localized_rows, predecessor_links
from pwm.config.profile_fields import Id, ItemAmount, Point
from pwm.config.quests import DistinctMissionIds, MissionId
from pwm.game.global_missions import MissionArea, parse_mission, validate_arrival_scene
from pydantic import Field


class Step(Model):
    """Describe the exact public prerequisite and any non-paying client transitions."""

    id: MissionId
    after: DistinctMissionIds = Field(default_factory=list)
    via: DistinctMissionIds = Field(default_factory=list)
    min_level: Id = 1


class Battle(Step):
    """Assign one actor model to each independently priced counter."""

    room: Id
    opponents: list[Id] | Literal["cdn"]
    hp: Id
    items: list[ItemAmount] | None = None


class Journey(Step):
    """Visit a private destination and report at its existing public exit."""

    city: Id
    contact: Id
    destination: Id


class Message(Step):
    """Connect different contacts on the same public map."""

    city: Id
    contact: Id
    recipient: Id


class Landmark(Model):
    """Keep local ground coordinates in one place per named landmark."""

    city: Id
    position: Point


class Walk(Step):
    """Reach a point, interact with it or observe a sequence before reporting."""

    city: Id
    contact: Id
    stops: list[str] = Field(min_length=1, max_length=3)


class Arena(Model):
    """Bind a combat room to a local quest giver."""

    room: Id
    contact: Id


class Campaign(Model):
    """Declare one complete pack without replacing any previous quests."""

    mission_count: Id
    actor_base: Id
    slots_per_trial: Id
    arenas: list[Arena] = Field(min_length=1)
    visitors: bool = False
    landmarks: dict[str, Landmark] = Field(default_factory=dict)
    assignments: list[Battle | Journey | Message | Walk] = Field(min_length=1)


def mounted_opponents(root, assignments):
    """Resolve actor slots without treating the contact NPC as an enemy.

    Args:
        root: Mounted resource directory.
        assignments: Battle and public rows from the campaign.

    Returns:
        Ordered actor models for each battle.

    Raises:
        ValueError: A target slot is missing or names a noncombatant.
    """
    models = {row["id"]: row["opponents"] for row in assignments if "opponents" in row}
    automatic = {key for key, ids in models.items() if ids == "cdn"}
    if automatic:
        columns = tuple(f"TarNpcDataID{i}" for i in range(3))
        for key, data in localized_rows(root, "MisDictionary", automatic, columns, integers=True).items():
            values = [int(data[col]) for col in columns]
            while values and values[-1] <= 0:
                values.pop()
            if not values or min(values) <= 0:
                raise ValueError(f"Mission {key} lacks consecutive target slots")
            models[key] = values
    actors = {model for ids in models.values() for model in ids}
    facts = localized_rows(root, "NpcAttr", actors, ("ForceId", "CombatNPC"), integers=True)
    for key, ids in models.items():
        if any(int(facts[model]["ForceId"]) < 2 or int(facts[model]["CombatNPC"]) != 1 for model in ids):
            raise ValueError(f"Mission {key} requires hostile combat actors")
    return models


def ordered_steps(pack, graph, previous):
    """Validate every edge before planning any encounters.

    Args:
        pack: Reviewed local assignments.
        graph: Mounted client flags and next-mission columns.
        previous: Installed missions keyed by identifier.

    Returns:
        New assignments ordered after their prerequisites.

    Raises:
        ValueError: A row overlaps an old quest, skips an undeclared server
            objective, omits a prerequisite or introduces a cycle.
    """
    steps = {step.id: step for step in pack.assignments}
    if len(steps) != len(pack.assignments) or len(steps) != pack.mission_count or steps.keys() & previous.keys():
        raise ValueError("Campaign IDs must be unique, new and match the declared scope")
    incoming = predecessor_links(graph, {step.via[0] if step.via else step.id for step in steps.values()})
    for step in steps.values():
        if step.id not in graph or graph[step.id][0]:
            raise ValueError(f"Mission {step.id} requires a server objective")
        if not step.after:
            candidates = incoming[step.via[0] if step.via else step.id]
            if len(candidates) != 1:
                raise ValueError(f"Mission {step.id} needs one unambiguous or explicitly selected prerequisite")
            step.after = list(candidates)
        for parent in step.after:
            if parent not in steps and parent not in previous:
                raise ValueError(f"Mission {step.id} needs missing prerequisite {parent}")
            for child in (*step.via, step.id):
                if parent not in graph or child not in graph or child not in graph[parent][1].values():
                    raise ValueError(f"Missing catalog link {parent} to {child}")
                if child != step.id and not graph[child][0]:
                    raise ValueError(f"Mission {step.id} cannot skip server prerequisite {child}")
                parent = child
    order = TopologicalSorter({k: [p for p in row.after if p in steps] for k, row in steps.items()}).static_order()
    return [steps[key] for key in order]


def field_action(step, goal, scene, giver, start, radius, landmarks):
    """Check travel and translate a priced field objective to its native action.

    Args:
        step: Local itinerary in visit order.
        goal: Objective kind, interaction radius and duration.
        scene: Loaded public terrain.
        giver: Contact receiving the final report.
        start: Position after accepting the mission.
        radius: Contact radius.
        landmarks: Local destinations indexed by authored name.

    Returns:
        A reach, interaction or timed observation action.

    Raises:
        ValueError: The route cannot preserve the declared objective.
        AssertionError: A stop or the return trip is unreachable.
    """
    watch = goal.kind == "observe_sequence"
    if goal.counts or not (
        (watch and len(step.stops) >= 2 and goal.seconds)
        or (goal.kind in {"reach", "survey"} and len(step.stops) == 1 and goal.radius)
    ):
        raise ValueError(f"Mission {step.id} requires the declared number and kind of stops")
    points = []
    current = start
    for name in step.stops:
        landmark = landmarks.get(name)
        if landmark is None or landmark.city != step.city:
            raise ValueError(f"Mission {step.id} has no local landmark {name}")
        area = MissionArea(tuple(landmark.position), goal.radius or 0.9)
        if (
            dist(giver.position, area.position) <= radius + area.radius
            or any(dist(p["position"], area.position) <= p["radius"] + area.radius for p in points)
            or not scene.accepts_entry_position(area.position, scene.ground_profile)
        ):
            raise ValueError(f"Mission {step.id} requires distinct grounded stops away from its contact")
        current = route_to(scene, current, area, require_step=True, dry_only=True)[-1]
        points.append({"position": list(area.position), "radius": area.radius})
    contact_point(scene, current, giver, radius)
    if watch:
        return {"observe_sequence": [dict(point, seconds=goal.seconds / len(points)) for point in points]}
    if goal.kind == "survey":
        points[0]["requires_interaction"] = True
    return points[0]


def letter_arrival(key, city, scenes, previous, reports):
    """Validate a direct public route after a letter without a reporting NPC.

    Args:
        key: Server receipt required by the next step.
        city: Destination of the public route.
        scenes: Mounted map profiles.
        previous: Installed missions keyed by identifier.
        reports: Known places where the player could have finished a mission.

    Returns:
        The grounded starting point for the walk to the new contact.

    Raises:
        ValueError: The letter has no known departure or public crossing.
        AssertionError: No grounded route leads to the transfer.
    """
    letter = previous.get(key)
    if not letter or not letter.read_message or len(letter.prerequisites) != 1:
        raise ValueError(f"Mission {key} has no letter departure")
    (parent,) = letter.prerequisites
    origin = reports.get(parent)
    if not origin or origin[0] != letter.scene_class or previous[parent].auto_accept_next != key:
        raise ValueError(f"Letter {key} requires a verified handover")
    if origin[0] == city:
        return origin[1]
    source = scenes[origin[0]]
    for route in source.feitian_routes:
        if route.destination_scene == city:
            route_to(source, origin[1], route.entrance, dry_only=True)
            return route.destination
    raise ValueError(f"Missing public route after letter {key} to {city}")


def public_step(step, goal, reward, scenes, prior, radius, landmarks, previous):
    """Check the approach, interaction and return at mounted contacts.

    Args:
        step: Public assignment.
        goal: Priced objective from the balance plan.
        reward: Fixed experience and silver for this report.
        scenes: Mounted scenes by class.
        prior: Locations of the previous reports.
        previous: Installed missions that can identify an automatic letter.
        radius: Public interaction radius.
        landmarks: Named local positions from the campaign.

    Returns:
        One native quest row ready for the server parser.

    Raises:
        ValueError: A contact, objective or private return is incompatible.
        AssertionError: A required walk is not traversable on dry ground.
    """
    scene = scenes[step.city]
    actors = {a.server_id: a for a in scene.npcs if a.force == 1 and a.recovery_silver is None}
    giver = actors.get(step.contact)
    receiver = actors.get(step.recipient) if isinstance(step, Message) else giver
    if not scene.supports_public_return or giver is None or receiver is None:
        raise ValueError(f"Mission {step.id} requires peaceful public contacts")
    start = contact_point(scene, scene.spawn, giver, radius)
    for key in step.after:
        last = prior[key]
        if last is None:
            last = (step.city, letter_arrival(key, step.city, scenes, previous, prior))
        if last[0] != scene.class_id:
            raise ValueError(f"Mission {step.id} needs a local start after {key}")
        contact_point(scene, last[1], giver, radius)
    admission = {"prerequisite_id": step.after[0]} if len(step.after) == 1 else {"prerequisite_any_of": step.after}
    if step.min_level > 1:
        admission["access"] = {"min_level": step.min_level}
    row = {
        "mission_id": step.id,
        "scene_class": step.city,
        **admission,
        "npc": {"data_id": giver.data_id, "position": list(giver.position), "radius": radius},
        "turn_in_npc": {"data_id": receiver.data_id, "position": list(receiver.position), "radius": radius},
        **reward,
    }
    if isinstance(step, Walk):
        row["action"] = field_action(step, goal, scene, giver, start, radius, landmarks)
    elif isinstance(step, Journey) and goal.kind == "change_scene":
        row.update(action={"arrival_scene": step.destination}, turn_in_on_return=True)
        validate_arrival_scene(parse_mission(row, None), scenes)
    elif isinstance(step, Message) and goal.kind == "speak" and giver.data_id != receiver.data_id:
        end = contact_point(scene, start, receiver, radius)
        contact_point(scene, end, giver, radius)
        row["action"] = {"speak": True}
    else:
        raise ValueError(f"Mission {step.id} does not match the reviewed {goal.kind} objective")
    return row


def compile_campaign(policy, plan, graph, totals, scenes, previous, targets, radius):
    """Resolve priced steps into public rows and personal trial specifications.

    Args:
        policy: Local campaign TOML document.
        plan: Validated goals and their shared reward schedule.
        graph: Mounted client transitions.
        totals: Mounted progress counts by mission.
        scenes: Loaded terrain and actors by scene class.
        previous: Base missions to preserve.
        targets: Ordered model IDs from the mounted target slots.
        radius: Interaction radius shared with combat contacts.

    Returns:
        Global mission order, public rows and personal trial specifications.

    Raises:
        ValueError: A goal, counter, reward or route disagrees with its assignment.
    """
    pack = Campaign.model_validate(policy)
    goals = {key: goal for goal in plan.goals for key in goal.ids}
    if len(goals) != sum(len(goal.ids) for goal in plan.goals):
        raise ValueError("A campaign mission must have exactly one priced objective")
    reports = {
        key: (contact.scene_class, contact.area.position) if (contact := quest.turn_in_npc) and contact.area else None
        for key, quest in previous.items()
    }
    rooms = {arena.room: arena.contact for arena in pack.arenas}
    visitors = sorted({job for scene in scenes.values() for job in scene.start_professions}) if pack.visitors else []
    steps = ordered_steps(pack, graph, previous)
    public, battles = [], []
    with cache_route_searches():
        for step in steps:
            goal = goals[step.id]
            reward = plan.payouts[goal.pay].model_dump(exclude_none=True)
            if not isinstance(step, Battle):
                row = public_step(step, goal, reward, scenes, reports, radius, pack.landmarks, previous)
                reports[step.id] = (step.city, tuple(row["turn_in_npc"]["position"]))
                public.append(row)
                continue
            counts = goal.counts or [1]
            models = targets.get(step.id, []) if step.opponents == "cdn" else step.opponents
            if (
                goal.kind not in {"combat_encounter", "defeat", "defeat_all_groups"}
                or totals.get(step.id) != counts
                or len(models) != len(counts)
                or any(actor <= 0 for actor in models)
                or sum(counts) > pack.slots_per_trial
            ):
                raise ValueError(f"Mission {step.id} requires matching combat counters")
            opponents = [actor for actor, count in zip(models, counts, strict=True) for _ in range(count)]
            battles.append(
                {
                    "id": step.id,
                    "room": step.room,
                    "opponents": opponents,
                    "opponent_hp": step.hp,
                    "min_level": step.min_level,
                    "predecessors": step.after,
                    **reward,
                }
            )
            if visitors:
                battles[-1]["professions"] = visitors
            if step.items:
                battles[-1]["items"] = [item.model_dump() for item in step.items]
            city = scenes[scenes[step.room].exit_to]
            actor = next((a for a in city.npcs if a.server_id == rooms.get(step.room) and a.force == 1), None)
            if actor is None:
                raise ValueError(f"Mission {step.id} lacks a public arena contact")
            reports[step.id] = (city.class_id, actor.position)
    return (
        [step.id for step in steps],
        public,
        {
            "actor_base": pack.actor_base,
            "slots_per_trial": pack.slots_per_trial,
            "mission_count": len(battles),
            "arenas": [site.model_dump() for site in pack.arenas],
            "trials": battles,
        },
    )

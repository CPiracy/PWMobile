"""Attach authored personal encounters using the native quest and combat profiles."""

import argparse
import json
import os
import tomllib
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import asdict
from graphlib import TopologicalSorter
from math import dist, hypot
from pathlib import Path
from tempfile import NamedTemporaryFile

import tomlkit
from acceptance_navigation import cache_route_searches, dry_step, route_to
from attach_quest_dialogues import attach_quests, contact_point, load_profile
from compile_quest_balance import BalancePlan
from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads, progress_counts, read_mission_links
from pwm.game.global_game import SceneNpc, parse_cultivation
from pwm.game.global_missions import MissionArea, parse_mission, parse_missions
from pwm.game.navigation import wire_height
from quest_campaign import compile_campaign, mounted_opponents

COMBAT_OWNER = ("scenario", "profiles", "combat", "targets")
CONTACT_RADIUS = 0.8


def build_encounters(policy, scenes, prior_missions=None):
    """Produce quests, personal actors and combat rules for dry encounter sites.

    Args:
        policy: Reward, admission and placement rules for the encounters.
        scenes: Mounted scenes by class.
        prior_missions: Installed missions for an optional local prerequisite.

    Returns:
        Native quests, actors grouped by scene, combat rules and placement details.

    Raises:
        ValueError: A contact, prerequisite or encounter placement is unavailable.
    """
    missions, targets, bindings = [], [], []
    prior_missions = dict(prior_missions or {})
    actors = defaultdict(list)
    slots = policy["slots_per_mission"]
    positions = {scene.class_id: {actor.position for actor in scene.npcs} for scene in scenes.values()}
    occupied = {actor.server_id for scene in scenes.values() for actor in scene.npcs}
    radius = policy["spawn_radius"]
    spacing = policy["spawn_spacing"]
    width = int(radius / spacing)
    offsets = sorted(
        (
            (x * spacing, z * spacing)
            for x in range(-width, width + 1)
            for z in range(-width, width + 1)
            if hypot(x, z) * spacing <= radius
        ),
        key=lambda pair: (hypot(*pair), pair),
    )
    with cache_route_searches():
        for row in policy["encounters"]:
            mid = row["mission_id"]
            scene = scenes[row["scene_class"]]
            if not scene.supports_public_return or not scene.require_ground_contact or scene.move_speed is None:
                raise ValueError(f"Mission {mid} requires a public ground scene")
            giver = next(npc for npc in scene.npcs if npc.server_id == row["contact"])
            count = row["count"]
            if not 1 <= count <= slots:
                raise ValueError(f"Mission {mid} exceeds its allocation of personal opponents")
            start = contact_point(scene, scene.spawn, giver, CONTACT_RADIUS)
            parent_id = row.get("prerequisite_id")
            alternatives = row.get("prerequisite_any_of")
            if parent_id is not None and alternatives is not None:
                raise ValueError(f"Mission {mid} declares both prerequisite forms")
            parents = (parent_id,) if parent_id is not None else alternatives or ()
            for key in parents:
                parent = (prior_missions or {}).get(key)
                report = parent.turn_in_npc if parent is not None else None
                if report is None or report.scene_class != scene.class_id or report.area is None:
                    raise ValueError(f"Mission {mid} needs a mounted public prerequisite {key}")
                prior_path = route_to(scene, scene.spawn, report.area, dry_only=True)
                contact_point(scene, prior_path[-1] if prior_path else scene.spawn, giver, CONTACT_RADIUS)
            anchor = tuple(row["anchor"])
            area = MissionArea(anchor, 0.6)
            path = route_to(scene, start, area, require_step=True, dry_only=True)
            contact_point(scene, path[-1], giver, CONTACT_RADIUS)
            x, y, z = anchor
            data_id = row["opponent"]
            encounter = []
            for dx, dz in offsets:
                try:
                    point = scene.ground.resolve_entry((x + dx, y, z + dz))
                except ValueError:
                    continue
                if point in positions[scene.class_id] or not dry_step(scene, path[-1], point):
                    continue
                server_id = policy["actor_base"] + mid * slots + len(encounter)
                if server_id in occupied:
                    raise ValueError(f"Personal opponent ID collision for mission {mid}")
                occupied.add(server_id)
                positions[scene.class_id].add(point)
                encounter.append(SceneNpc(server_id, data_id, point, policy["opponent_level"], 2))
                if len(encounter) == count:
                    break
            if len(encounter) != count:
                raise ValueError(f"Mission {mid} cannot fit {count} distinct accessible opponents")
            actors[scene.class_id].extend(encounter)
            targets.extend(
                dict(
                    scene_class=scene.class_id,
                    server_id=actor.server_id,
                    hp=policy["opponent_hp"],
                    requires_mission=mid,
                    experience=0,
                )
                for actor in encounter
            )
            contact = {"data_id": giver.data_id, "position": list(giver.position), "radius": CONTACT_RADIUS}
            missions.append(
                {
                    "mission_id": mid,
                    "scene_class": scene.class_id,
                    "npc": contact,
                    "turn_in_npc": contact,
                    **(
                        {"prerequisite_any_of": alternatives}
                        if alternatives is not None
                        else {"prerequisite_id": parent_id}
                    ),
                    **({"access": {"professions": row["professions"]}} if "professions" in row else {}),
                    "experience": row["experience"],
                    "silver": row["silver"],
                    "action": {
                        "loot": {"npc_data_id": data_id, "count": count, "per_defeat": 1, "personal_targets": True}
                    },
                }
            )
            prior_missions[mid] = parse_mission(missions[-1], None)
            bindings.append(
                dict(
                    mission_id=mid,
                    scene_class=scene.class_id,
                    giver_server_id=giver.server_id,
                    target_ids=[actor.server_id for actor in encounter],
                )
            )
    if len(missions) != policy["mission_count"] or len({row["mission_id"] for row in missions}) != len(missions):
        raise ValueError("Defeat pack does not match the declared scope")
    return missions, actors, targets, bindings


def build_trials(policy, scenes, prior_missions):
    """Build a sequence of authored clears in an existing unscripted room.

    Requiring the previous turn-in keeps two target sets from being active together.

    Args:
        policy: Source contact, room, target settings, and ordered trials.
        scenes: Mounted scenes keyed by their class IDs.
        prior_missions: Installed mission rules used to check the room contract.

    Returns:
        Native quests, room actors, and quest-gated combat targets.

    Raises:
        ValueError: The room contract or its dry combat space cannot support the trials.
    """
    source, room = (scenes[policy[key]] for key in ("source_class", "copy_class"))
    resident = [
        quest.copy_scene
        for quest in prior_missions.values()
        if quest.copy_scene and quest.copy_scene.scene_class == room.class_id
    ]
    if (
        not source.start_professions
        or not source.supports_public_return
        or not resident
        or any(copy.events for copy in resident)
        or room.arrival_only
        or room.requires_solo_admission
        or room.exit_to != source.class_id
        or room.ground is None
    ):
        raise ValueError("Trials require an unscripted mounted room returning to the public starting scene")
    giver = next((npc for npc in source.npcs if npc.server_id == policy["contact"]), None)
    if giver is None:
        raise ValueError("Trials require a mounted public contact")
    radius = policy["contact_radius"]
    contact_point(source, source.spawn, giver, radius)
    contact = {"data_id": giver.data_id, "position": list(giver.position), "radius": radius}
    points = trial_points(room, 2 * len(policy["trials"]))
    occupied_ids = {npc.server_id for scene in scenes.values() for npc in scene.npcs}
    missions, actors, targets = [], [], []
    previous = None
    for trial in policy["trials"]:
        mid = trial["id"]
        ids = [policy["actor_base"] + 2 * mid + offset for offset in range(2)]
        if occupied_ids.intersection(ids):
            raise ValueError(f"Trial {mid} overlaps a mounted combat actor")
        occupied_ids.update(ids)
        opponents = trial.get("opponents", [policy["opponent_data_id"]] * len(ids))
        for server_id, data_id in zip(ids, opponents, strict=True):
            actors.append(SceneNpc(server_id, data_id, next(points), 1, 2))
            targets.append(
                {
                    "scene_class": room.class_id,
                    "server_id": server_id,
                    "hp": trial.get("opponent_hp", policy["opponent_hp"]),
                    "requires_mission": mid,
                }
            )
        missions.append(
            {
                "mission_id": mid,
                "scene_class": source.class_id,
                "prerequisite_id": previous,
                "npc": contact,
                "turn_in_npc": contact,
                "action": {
                    "copy_scene": {
                        "scene_class": room.class_id,
                        "min_level": 1,
                        "professions": list(source.start_professions),
                        "excluded_missions": [],
                        "defeat_targets": ids,
                    }
                },
                "experience": trial["experience"],
                "silver": trial["silver"],
            }
        )
        previous = mid
    return missions, {room.class_id: actors}, targets


def trial_offsets():
    """Keep the original twelve slots, then expand in square rings for large groups."""
    for distance in (2.5, 3.5, 4.5):
        yield from ((distance, 0), (0, distance), (-distance, 0), (0, -distance))
    for ring in range(2, 9):
        for side in (-ring, ring):
            for step in range(1 - ring, ring):
                yield 1.25 * side, 1.25 * step
            for step in range(-ring, ring + 1):
                yield 1.25 * step, 1.25 * side


def trial_points(room, count, *, reusable=()):
    """Find separate, reachable positions for the authored trial opponents.

    Args:
        room: Mounted combat room with a ground profile.
        count: Required number of distinct positions.
        reusable: Actor IDs from other trials in an already isolated room.

    Returns:
        An iterator over the checked positions around the entry.

    Raises:
        ValueError: The fixed offsets cannot fit all opponents.
    """
    x, y, z = room.spawn
    occupied = [room.spawn, *(npc.position for npc in room.npcs if npc.server_id not in reusable)]
    points = []
    for dx, dz in trial_offsets():
        try:
            point = tuple(map(wire_height, room.ground.resolve_entry((x + dx, y, z + dz), recovery=True)))
            if not room.accepts_saved_position(point, room.ground_profile):
                continue
            if any(dist(point, other) < 1 for other in (*occupied, *points)):
                continue
            route_to(room, room.spawn, MissionArea(point, 0.6), dry_only=True, max_positions=512)
        except (AssertionError, ValueError):
            continue
        points.append(point)
        if len(points) == count:
            return iter(points)
    raise ValueError(f"Room {room.class_id} lacks {count} separate dry combat positions")


def build_clear_trials(policy, scenes, prior_missions):
    """Compile personal clears on shared room terrain with unique actor identities.

    Args:
        policy: Arenas, mission deposits, dependencies, and authored encounters.
        scenes: Mounted scene profiles keyed by class ID.
        prior_missions: Existing mission rules to preserve and link.

    Returns:
        Native quests, actors grouped by destination, and combat targets.

    Raises:
        ValueError: A dependency, contact, room, or opponent allocation is incompatible.
    """
    entries = policy["trials"]
    rules = {row["id"]: row for row in entries}
    if len(rules) != len(entries) or len(rules) != policy["mission_count"] or rules.keys() & prior_missions.keys():
        raise ValueError("The personal clear IDs must be new, unique and match the declared scope")
    arenas = {arena["room"]: arena for arena in policy["arenas"]}
    if len(arenas) != len(policy["arenas"]) or set(arenas) != {rule["room"] for rule in entries}:
        raise ValueError("Every personal clear must use one declared arena")
    dependencies = {row["id"]: tuple(row.get("predecessors", ())) for row in entries}
    graph = {key: tuple(mid for mid in prior if mid in rules) for key, prior in dependencies.items()}
    missions, actors, targets = [], defaultdict(list), []
    occupied = {npc.server_id for scene in scenes.values() for npc in scene.npcs}
    contacts, positions = {}, {}
    with cache_route_searches():
        for key, spec in arenas.items():
            room = scenes[key]
            source = scenes[room.exit_to]
            resident = [
                quest.copy_scene
                for quest in prior_missions.values()
                if quest.copy_scene is not None and quest.copy_scene.scene_class == key
            ]
            if (
                not source.start_professions
                or not source.supports_public_return
                or any(copy.events or not copy.defeat_targets for copy in resident)
                or room.arrival_only
                or room.requires_solo_admission
                or room.ground is None
            ):
                raise ValueError(f"Room {key} cannot host private combat trials")
            giver = next((npc for npc in source.npcs if npc.server_id == spec["contact"] and npc.force == 1), None)
            if giver is None:
                raise ValueError(f"Room {key} requires a peaceful public contact")
            exits = {source.spawn, room.exit_position or source.spawn}
            exits.update(copy.return_position for copy in resident if copy.return_position is not None)
            for entry in exits:
                contact_point(source, entry, giver, CONTACT_RADIUS)
            contacts[key] = (source, giver)
            reusable = {target for copy in resident for target in copy.defeat_targets} if room.personal_copy else ()
            positions[key] = tuple(
                trial_points(
                    room, max(len(row["opponents"]) for row in entries if row["room"] == key), reusable=reusable
                )
            )

        for mid in TopologicalSorter(graph).static_order():
            row = rules[mid]
            key = row["room"]
            scene, giver = contacts[key]
            for parent in dependencies[mid]:
                if parent in rules and rules[parent]["room"] == key:
                    continue
                prior = prior_missions.get(parent)
                report = prior.turn_in_npc if prior else None
                if report is None or report.area is None or report.scene_class != scene.class_id:
                    raise ValueError(f"Mission {mid} has no local route from prerequisite {parent}")
                contact_point(scene, report.area.position, giver, CONTACT_RADIUS)
            opponents = row["opponents"]
            if not 1 <= len(opponents) <= policy["slots_per_trial"]:
                raise ValueError(f"Mission {mid} has an invalid number of trial opponents")
            ids = [policy["actor_base"] + mid * policy["slots_per_trial"] + offset for offset in range(len(opponents))]
            if occupied.intersection(ids):
                raise ValueError(f"Trial {mid} overlaps a mounted combat actor")
            occupied.update(ids)
            for index, (server_id, data_id) in enumerate(zip(ids, opponents, strict=True)):
                actors[key].append(SceneNpc(server_id, data_id, positions[key][index], 1, 2))
                targets.append(
                    {
                        "scene_class": key,
                        "server_id": server_id,
                        "hp": row["opponent_hp"],
                        "requires_mission": mid,
                        **({"requires_defeated": [ids[index - 1]]} if row.get("ordered") and index else {}),
                    }
                )
            contact = {"data_id": giver.data_id, "position": list(giver.position), "radius": CONTACT_RADIUS}
            prior = dependencies[mid]
            admission = (
                {"prerequisite_any_of": list(prior)}
                if len(prior) > 1
                else {"prerequisite_id": prior[0] if prior else None}
            )
            professions = row.get("professions", list(scene.start_professions))
            if "professions" in row:
                admission["access"] = {"professions": professions}
            if row.get("min_level", 1) > 1:
                admission.setdefault("access", {})["min_level"] = row["min_level"]
            missions.append(
                {
                    "mission_id": mid,
                    "scene_class": scene.class_id,
                    **admission,
                    "npc": contact,
                    "turn_in_npc": contact,
                    "action": {
                        "copy_scene": {
                            "scene_class": key,
                            "min_level": row.get("min_level", 1),
                            "professions": professions,
                            "excluded_missions": [],
                            "defeat_targets": ids,
                        }
                    },
                    "experience": row["experience"],
                    "silver": row["silver"],
                    **({"items": row["items"]} if "items" in row else {}),
                }
            )
    return missions, actors, targets


def build_campaign(policy, plan, graph, totals, scenes, previous, models):
    """Resolve dependencies in both directions between reports and battles.

    Args:
        policy: Local campaign assignments.
        plan: Validated goals and their authored prices.
        graph: Mounted catalog transitions.
        totals: Mounted combat counters.
        scenes: Resolved map and actor profiles.
        previous: Installed quest rules.
        models: Actor identities read from the mission target slots.

    Returns:
        Native quests, personal actors and combat targets.

    Raises:
        ValueError: A catalog or gameplay constraint is unsatisfied.
    """
    order, public, trials = compile_campaign(policy, plan, graph, totals, scenes, previous, models, CONTACT_RADIUS)
    reports = {row["mission_id"]: parse_mission(row, None) for row in public}
    battles, actors, targets = build_clear_trials(trials, scenes, previous | reports)
    for battle in battles:
        battle["action"]["copy_scene"]["return_position"] = battle["turn_in_npc"]["position"]
    by_id = {row["mission_id"]: row for row in public + battles}
    return [by_id[key] for key in order], actors, targets


def mounted_campaign(root, policy, balance, scenes, previous):
    """Build a mixed campaign from the same directory as the running server.

    Args:
        root: Mounted CDN directory.
        policy: Local campaign rules.
        balance: Validated reward and objective policy.
        scenes: Mounted scenes by class.
        previous: Installed missions including any staged predecessors.

    Returns:
        Native quests, personal actors and combat targets.

    Raises:
        ValueError: A contact, counter or graph reference is inconsistent.
    """
    models = mounted_opponents(root, policy["assignments"])
    return build_campaign(
        policy, balance, read_mission_links(root), progress_counts(root, set(models)), scenes, previous, models
    )


def append_scene_actors(doc, actors):
    """Write new actor definitions only into existing inline scene profiles."""
    profiles = doc["scenario"]["profiles"]
    entries = [profiles["scene"], *profiles.get("extra_scene", [])]
    for entry in entries:
        if isinstance(entry, dict) and (additions := actors.pop(entry["class_id"], [])):
            payload = list(entry.get("npcs", []))
            payload.extend(asdict(actor) | {"position": list(actor.position)} for actor in additions)
            entry["npcs"] = [{key: value for key, value in actor.items() if value is not None} for actor in payload]
    if actors:
        raise ValueError(f"No inline world profile for combat scenes {sorted(actors)}")


def attach_refinement_followups(policy, rows, prior, scenes, bag, *, creation_models=None):
    """Issue fresh refinement supplies before a starter lesson opens.

    Args:
        policy: Authored material, profession weapons and preparation quests.
        rows: Editable preparation quests followed by their refinement lessons.
        prior: Existing missions indexed by ID.
        scenes: Mounted scenes indexed by class ID.
        bag: Mounted inventory and refinement settings.
        creation_models: Mounted profession and sex pairs for a public lesson.

    Raises:
        ValueError: A quest, trainer, material, weapon or map route is incompatible.
    """
    rule = bag.refinement
    material = policy["material_id"]
    weapons = policy["weapons"]
    if policy.get("source") == "public" and (
        not creation_models or {str(job) for job, _ in creation_models} - weapons.keys()
    ):
        raise ValueError("Public supplies must include one compatible weapon per playable profession")
    if (
        rule is None
        or rule.material_id != material
        or policy["min_level"] != rule.min_level
        or any(
            key not in rule.eligible_item_ids
            or not bag.items[key].bound
            or bag.items[key].max_stack != 1
            or key not in bag.equipment
            or bag.equipment[key].profession not in (-1, int(profession))
            for profession, key in weapons.items()
        )
    ):
        raise ValueError("The starter refinement supplies must use the mounted first-rank material and equipment")
    authored = {row["mission_id"]: row for row in rows}
    for spec in policy["quests"]:
        key, grant, lesson = spec["id"], authored.get(spec["grant"]), spec.get("lesson")
        mentor = prior.get(lesson)
        if (
            key in prior
            or key in authored
            or grant is None
            or grant.get("auto_accept_next") is not None
            or grant.get("items")
            or grant.get("profession_items")
            or grant.get("turn_in_npc", {}).get("data_id") != spec["report_npc"]
        ):
            raise ValueError(f"Refinement follow-up {key} requires a new quest and matching public mentor")
        if lesson is not None and (
            mentor is None
            or mentor.refine_gear is None
            or mentor.npc is None
            or mentor.npc != mentor.turn_in_npc
            or mentor.scene_class != grant["scene_class"]
        ):
            raise ValueError(f"Refinement follow-up {key} requires a mounted same-scene workshop")
        scene = scenes[grant["scene_class"]]
        copy = grant["action"].get("copy_scene")
        awards = {str(job): weapons[str(job)] for job in copy["professions"]} if copy else weapons
        report = grant["turn_in_npc"]
        trainer_id = mentor.npc.data_id if mentor else report["data_id"]
        trainer_radius = mentor.npc.area.radius if mentor else report["radius"]
        trainer = next(npc for npc in scene.npcs if npc.data_id == trainer_id and npc.force == 1)
        recipient = next(npc for npc in scene.npcs if npc.data_id == report["data_id"] and npc.force == 1)
        with cache_route_searches():
            path = contact_point(scene, recipient.position, trainer, trainer_radius)
            contact_point(scene, path, recipient, report["radius"])
        grant.update(
            auto_accept_next=key,
            items=[{"item_id": material, "quantity": rule.material_quantity}],
            profession_items=awards,
        )
        follow_up = {
            "mission_id": key,
            "scene_class": scene.class_id,
            "prerequisite_id": grant["mission_id"],
            "npc": {"data_id": trainer.data_id, "position": list(trainer.position), "radius": trainer_radius},
            "turn_in_npc": grant["turn_in_npc"],
            "can_abandon": False,
            "action": {
                "refine_gear": {
                    "item_ids": list(awards.values()),
                    "level": 1,
                    "require_inputs": True,
                    "grant_mission_id": grant["mission_id"],
                }
            },
            "experience": policy["experience"],
            "silver": policy["silver"],
        }
        authored[key] = follow_up
        rows.append(follow_up)


@contextmanager
def staged_toml(path, content):
    """Stage a temporary TOML beside its input and remove any unused copy on exit."""
    with NamedTemporaryFile(dir=path.parent, suffix=".toml", delete=False) as stream:
        staging = Path(stream.name)
        stream.write(tomlkit.dumps(content).encode("utf-8"))
    try:
        yield staging
    finally:
        staging.unlink(missing_ok=True)


def combat_output_owner(config, output, combat_output):
    """Reserve distinct new paths next to the map and combat documents.

    Args:
        config: Launch layers with the editable map first.
        output: Proposed world path.
        combat_output: Proposed combat path.

    Returns:
        Existing combat owner, without writing either file.
    """
    owner = config[0]
    combat_owner = ConfigFiles.load(config).owners[COMBAT_OWNER]
    if output in config or combat_output in config or output == combat_output:
        raise ValueError("Both output files must be distinct from the original profiles")
    if (output.parent, combat_output.parent) != (owner.parent, combat_owner.parent) or combat_owner == owner:
        raise ValueError("Output files must be beside their distinct map and combat owners")
    for path in (output, combat_output):
        if path.exists():
            raise FileExistsError(path)
    return combat_owner


@cache_catalog_reads()
def attach_defeats(config, policy, output, combat_output, trials=None, *, clears=None, refinements=None, balance=None):
    """Create a validated map and combat pair without modifying either base profile.

    Args:
        config: Base profile paths starting with the map owner.
        policy: Public field encounter settings.
        output: New map profile beside the map owner.
        combat_output: New combat profile beside the combat owner.
        trials: Optional additional room trials.
        clears: Standalone private trials or a mixed campaign.
        refinements: Optional equipment lessons following combat.
        balance: Shared price plan for a mixed campaign.

    Returns:
        Composition counts and any field bindings.

    Raises:
        ValueError: A new quest conflicts with the base profile or the catalog.
        FileExistsError: Either output would overwrite existing data.
    """
    owner = config[0]
    combat_owner = combat_output_owner(config, output, combat_output)
    settings, primary, options = load_profile(config)
    base = parse_missions(options["quest"])
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    if clears is None:
        rows, actors, targets, bindings = build_encounters(policy, scenes, base)
    elif "assignments" in clears:
        root = Path(settings["game_profession_cdn_root"])
        if balance is None:
            raise ValueError("A mixed campaign requires its balance plan")
        rows, actors, targets = mounted_campaign(root, clears, balance, scenes, base)
        bindings = []
    else:
        rows, actors, targets = build_clear_trials(clears, scenes, base)
        bindings = []
    if refinements is not None:
        source = "cultivation" if clears is not None else "public"
        if refinements.get("source", "cultivation") != source:
            raise ValueError("Refinement supplies must match the generated preparation quests")
        attach_refinement_followups(
            refinements, rows, base, scenes, options["bag"], creation_models=options.get("creation_models")
        )
    if trials is not None:
        trial_rows, trial_actors, trial_targets = build_trials(trials, scenes, base)
        if actors.keys() & trial_actors.keys():
            raise ValueError("Trial rooms must be separate from public encounter scenes")
        rows.extend(trial_rows)
        actors.update(trial_actors)
        targets.extend(trial_targets)
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    if clears is not None:
        if cultivation := clears.get("cultivation"):
            if options.get("cultivation") is not None:
                raise ValueError("Cultivation pack would replace an existing progression profile")
            parse_cultivation(cultivation, parse_missions([*options["quest"], *rows]))
            world["scenario"]["profiles"]["cultivation"] = cultivation
        for scene in world["scenario"]["profiles"]["extra_scene"]:
            if isinstance(scene, dict) and scene["class_id"] in actors:
                scene["personal_copy"] = True
    report = publish_encounters(config, combat_owner, world, base, rows, actors, targets, output, combat_output)
    return report, bindings


def publish_encounters(config, combat_owner, world, base, rows, actors, targets, output, combat_output):
    """Stage both profiles and preserve all previous missions when adding combat.

    Args:
        config: Launch layers with the original map first.
        combat_owner: Combat layer returned by combat_output_owner.
        world: Editable map document with any new scenes or routes.
        base: Missions resolved before editing.
        rows: Validated mission additions.
        actors: New scene populations, consumed on success.
        targets: Combat bindings for new actors.
        output: New world file.
        combat_output: New combat file.

    Returns:
        Reloaded quest and opponent counts.
    """
    owner = config[0]
    combat = tomlkit.parse(combat_owner.read_text(encoding="utf-8-sig"))
    append_scene_actors(world, actors)
    combat["scenario"]["profiles"]["combat"]["targets"].extend(targets)
    with staged_toml(owner, world) as map_input, staged_toml(combat_owner, combat) as combat_input:
        if os.name == "nt":
            combat_input.rename(combat_output)
        else:
            combat_output.hardlink_to(combat_input)
        try:
            mapped = {owner: map_input, combat_owner: combat_output}
            edited = [mapped.get(path, path) for path in config]
            _, _, original = load_profile(edited)
            if parse_missions(original["quest"]) != base:
                raise ValueError("Adding combat actors changed an existing quest rule")

            def build(_):
                """Use the authored rows already checked against the world terrain."""
                return rows

            report = attach_quests(edited, output, build, "Includes the authored combat pack.")
        except BaseException:
            if not output.exists():
                combat_output.unlink()
            raise
    return report | {"opponents": len(targets)}


def main():
    """Compile a checked combat pack in the operator's mounted world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", action="append", type=Path, required=True)
    packs = parser.add_mutually_exclusive_group(required=True)
    packs.add_argument("--pack", type=Path)
    packs.add_argument("--clears", type=Path)
    parser.add_argument("--trials", type=Path)
    parser.add_argument("--refinements", type=Path, help="Refinement lessons prepared by new quests in this pack")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--combat-output", type=Path, required=True)
    parser.add_argument("--bindings", type=Path)
    args = parser.parse_args()
    config = [path.resolve() for path in args.config]
    output, combat_output = args.output.resolve(), args.combat_output.resolve()
    path = args.bindings.resolve() if args.bindings is not None else None
    inputs = {*config, (args.pack or args.clears).resolve()}
    if args.trials is not None:
        inputs.add(args.trials.resolve())
    if args.refinements is not None:
        inputs.add(args.refinements.resolve())
    if {output, combat_output} & inputs:
        parser.error("Output files must be distinct from the original profiles and packs")
    if path is not None and (path in {*inputs, output, combat_output} or path.exists()):
        parser.error("--bindings must be a new file distinct from the pack and launch profiles")
    if path is not None and not path.parent.is_dir():
        parser.error("--bindings requires an existing parent directory")
    if args.clears is not None and (args.trials is not None or path is not None):
        parser.error("--clears uses a self-contained trial and contact pack")
    with (args.pack or args.clears).open("rb") as stream:
        policy = tomllib.load(stream)
    balance = None
    if args.clears and "assignments" in policy:
        balance = BalancePlan.model_validate(read_profile_document(args.clears.with_name("quest-balance.toml")))
    trials = tomllib.loads(args.trials.read_text(encoding="utf-8")) if args.trials else None
    refinements = tomllib.loads(args.refinements.read_text(encoding="utf-8")) if args.refinements else None
    report, bindings = attach_defeats(
        config,
        policy,
        output,
        combat_output,
        trials,
        clears=policy if args.clears else None,
        refinements=refinements,
        balance=balance,
    )
    if path is not None:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(bindings, stream, indent=2)
            stream.write("\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()

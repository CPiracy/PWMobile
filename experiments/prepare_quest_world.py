#!/usr/bin/env python3
"""Assemble reviewed quest rules and mounted copy layouts into two launch documents."""

import argparse
import os
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Annotated

import tomlkit
from prepare_mounted_copy_scene import copy_scene_profile
from pydantic import Field, TypeAdapter, field_validator
from quest_attacks import AttackPlan, complete_attacks
from quest_encounters import EncounterPlan

from pwm.config.base import Model, Name, read_profile_document
from pwm.config.combat import Combat, Target
from pwm.config.documents import ConfigFiles
from pwm.config.inventory import CatalogBag, RefinementStep
from pwm.config.mission_catalog import (
    localized_rows,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.mission_rules import LootAction, read_mission_rules, select_mission_rules
from pwm.config.profile_fields import Distance, Id, IdKey, ItemAmount
from pwm.config.quests import Copy, DistinctIds, DistinctMissionIds, MissionId, ProfessionItems
from pwm.config.scenario import argument_name, resolve_scenario
from pwm.config.starter_missions import fixed_reward, mission_documents
from pwm.game.global_equipment import WEAPON_SLOT
from pwm.game.global_item_data import backpack_from_tables


class RefinementPlan(Model):
    """Derive a first-rank workshop from the reviewed mission's item reward."""

    grant_after: MissionId
    npc_data_id: Id | None = None
    min_level: Id
    radius: Distance
    ladder: list[RefinementStep] | None = None

    @field_validator("radius")
    @classmethod
    def integral_radius(cls, radius):
        """Require a radius representable by the ordinary refinement rule.

        Args:
            radius: Configured distance from the workshop's NPC.

        Returns:
            The distance in whole world units.

        Raises:
            ValueError: The radius cannot be represented by a positive item integer.
        """
        if int(radius) != radius or not 0 < radius < 2**31:
            raise ValueError("Refinement radius must be a positive whole number")
        return int(radius)


class WorldPlan(Model):
    """Choose local copies, mount admission, shared trials and an optional workshop."""

    layouts: Annotated[list[Name], Field(min_length=1)]
    practice_target_hp: Id | None = None
    encounters: EncounterPlan | None = None
    mount_min_level: dict[IdKey, Id]
    combat_targets: list[Target] = Field(default_factory=list)
    basic_attacks: AttackPlan | None = None
    pole_swim_scenes: DistinctIds = Field(default_factory=list)
    shared_copies: DistinctMissionIds = Field(default_factory=list)
    refinement: RefinementPlan | None = None


def reference(path, destination):
    """Represent a resolved local reference relative to the generated document.

    Args:
        path: Resolved referenced file or directory.
        destination: Directory owning the generated document.

    Returns:
        Relative reference when the paths share a filesystem, otherwise an absolute path.
    """
    try:
        return os.path.relpath(path, destination)
    except ValueError:
        return str(path)


def rebased_reference(original, resolved, destination):
    """Keep authored absolute references and rebase relative ones.

    Args:
        original: Original reference in its owning document.
        resolved: Reference resolved by the scenario reader.
        destination: Directory owning the generated document.

    Returns:
        A reference to the same input from the new location.
    """
    if Path(original).is_absolute():
        return str(resolved)
    return reference(resolved, destination)


def rebase_scene(scene, resolved, destination):
    """Relocate nested terrain references while preserving the scene table.

    Args:
        scene: Editable TOML scene table.
        resolved: Scene with terrain references resolved by the scenario reader.
        destination: Directory owning the generated document.
    """
    for field in ("ground_poles", "ground_mesh"):
        value = scene.get(field)
        if isinstance(value, str):
            scene[field] = rebased_reference(value, resolved[field], destination)
        elif isinstance(value, list):
            scene[field] = [
                rebased_reference(original, path, destination)
                for original, path in zip(value, resolved[field], strict=True)
            ]


def relocate_document(source, destination, *, arguments=None):
    """Move the document's path references without rebuilding its TOML structure.

    Args:
        source: Source map or mission document.
        destination: Directory owning the generated document.
        arguments: Resolved scenario across all layers when a source is partial.

    Returns:
        Editable TOML with references resolved against their original owner.
    """
    document = tomlkit.parse(source.read_text(encoding="utf-8"))
    if arguments is None:
        arguments = resolve_scenario(ConfigFiles.load([source]))
    scenario = document.get("scenario", {})
    for key, value in scenario.get("inputs", {}).items():
        resolved = arguments[argument_name(key)]
        if isinstance(value, str):
            scenario["inputs"][key] = rebased_reference(value, resolved, destination)
        else:
            scenario["inputs"][key] = [
                rebased_reference(original, path, destination) for original, path in zip(value, resolved, strict=True)
            ]
    profiles = scenario.get("profiles", {})
    for key, profile in profiles.items():
        resolved = arguments[argument_name(key)]
        if isinstance(profile, str):
            profiles[key] = rebased_reference(profile, resolved, destination)
        elif key == "extra_scene":
            for index, value in enumerate(profile):
                if isinstance(value, str):
                    profile[index] = rebased_reference(value, resolved[index], destination)
                else:
                    rebase_scene(value, resolved[index], destination)
        elif key == "quest" and isinstance(profile, list) and all(isinstance(item, str) for item in profile):
            profiles[key] = [
                rebased_reference(original, path, destination) for original, path in zip(profile, resolved, strict=True)
            ]
        elif key in ("scene", "home_scene"):
            rebase_scene(profile, resolved, destination)
        elif key == "bigworld_chat" and isinstance(profile.get("relay_directory"), str):
            profile["relay_directory"] = rebased_reference(
                profile["relay_directory"], resolved["relay_directory"], destination
            )
    return document


def path_list(paths):
    """Normalize a single local reference or a list of references.

    Args:
        paths: Optional path or collection returned by the scenario reader.

    Returns:
        Ordered paths suitable for the existing rule and reward readers.
    """
    if paths is None:
        return []
    return paths if isinstance(paths, list) else [paths]


def reviewed_inputs(root, arguments, review_dir, *, refinement=None):
    """Validate the compiled rule selections and fixed reward references.

    Args:
        root: Mounted numeric catalog root.
        arguments: Resolved base scenario inputs.
        review_dir: Existing directory produced by the quest balance compiler.
        refinement: Optional workshop whose predecessor may have a reviewed reward.

    Returns:
        The validated rule and reward file paths and the workshop's reviewed reward, if present.

    Raises:
        ValueError: A reviewed selector or reward is missing, ambiguous or invalid.
    """
    rules = review_dir / "rules.toml"
    rewards = review_dir / "rewards.toml"
    selected_rules = read_mission_rules(rules)
    read_mission_rules([*path_list(arguments.get("game_mission_rules")), rules])
    rows = read_mission_server_rows(root)
    selected = select_mission_rules(rows, selected_rules)
    prices, reviewed_prices = {}, {}
    for path, entries in mission_documents(
        [*path_list(arguments.get("game_starter_rewards")), rewards], section="rewards"
    ):
        if not isinstance(entries, dict):
            raise ValueError(f"{path}: Expected fixed rewards keyed by bonus ID")
        for key, reward in entries.items():
            if not key.isdecimal() or int(key) <= 0 or str(int(key)) in prices:
                raise ValueError(f"{path}: Invalid or duplicate bonus reference {key}")
            canonical = str(int(key))
            prices[canonical] = reward
            if path == rewards:
                reviewed_prices[canonical] = reward
    for key, rule in selected.items():
        if rule.fallback_reward is None:
            fixed_reward(prices, rows[key], key)
        elif int(rows[key]["BonusID"]) > 0:
            raise ValueError(f"Fallback reward conflicts with bonus reference for mission {key}")
    training_reward = None
    if refinement is not None and refinement.grant_after in selected:
        bonus = str(int(rows[refinement.grant_after]["BonusID"]))
        training_reward = reviewed_prices.get(bonus)
    return rules, rewards, training_reward


def prepare_training_bag(arguments, plan, reward):
    """Extend the mounted bag selection only when the reviewed training grant is configured.

    The ordinary refinement rule is shared by all eligible weapons. Keep the
    existing selection and reject incompatible settings that would change
    the behavior of another shop or refinement scenario.

    Args:
        arguments: Resolved base scenario inputs, including the bag and mounted item tables.
        plan: Optional authored first-rank workshop settings.
        reward: Reviewed predecessor reward, or None when absent from the current seed.

    Returns:
        Extended table-backed bag profile, or None if the training grant is absent.

    Raises:
        ValueError: The reward, bag or refinement requirements cannot be supported.
    """
    if plan is None or reward is None or "profession_items" not in reward:
        return None
    weapons = TypeAdapter(ProfessionItems).validate_python(reward["profession_items"])
    materials = reward.get("items")
    if not isinstance(materials, list) or len(materials) != 1:
        raise ValueError("Refinement training requires exactly one material reward")
    material = ItemAmount.model_validate(materials[0])
    if material.quantity != 1:
        raise ValueError("Refinement training requires one unit of its material")
    base, tables = arguments.get("game_bag"), arguments.get("game_bag_data")
    if base is None or tables is None:
        raise ValueError("Refinement training requires a table-backed backpack")
    selection = CatalogBag.model_validate(read_profile_document(base) if isinstance(base, Path) else base).model_dump(
        exclude_none=True
    )
    target_ids = list(dict.fromkeys(weapons.values()))
    trainer = plan.npc_data_id
    if trainer is None:
        root = arguments["game_profession_cdn_root"]
        catalog = read_mission_links(root)
        links = catalog[plan.grant_after][1]
        step = links.get("NextMisID0")
        if len(links) != 1 or step not in catalog or not catalog[step][0] or catalog[step][2] != (2, 13):
            raise ValueError("A workshop requires one mounted training contact after the equipment grant")
        trainer = int(localized_rows(root, "MisDictionary", {step}, ("TarNpcDataID0",))[step]["TarNpcDataID0"])
        if trainer <= 0:
            raise ValueError("Missing mounted training contact")
    costs = {
        "material_id": material.item_id,
        "material_quantity": material.quantity,
        "min_level": plan.min_level,
        "npc_data_id": trainer,
        "npc_radius": int(plan.radius),
    }
    existing = selection.get("refinement", {})
    if existing:
        if any(existing.get(key) != value for key, value in costs.items()):
            raise ValueError("Refinement training conflicts with the base refinement rule")
        prior_ids = existing.get("item_ids") or [existing["item_id"]]
        target_ids = list(dict.fromkeys([*prior_ids, *target_ids]))
    if plan.ladder is not None:
        ladder = [step.model_dump() for step in plan.ladder]
        if existing.get("ladder") not in (None, ladder):
            raise ValueError("Training ladder conflicts with the base refinement rule")
        costs["ladder"] = ladder
    selection["refinement"] = (
        {key: value for key, value in existing.items() if key not in {"item_id", "item_ids"}}
        | costs
        | {"item_ids": target_ids}
    )
    for item_id in (*weapons.values(), material.item_id):
        selection["items"].setdefault(str(item_id), {"bound": True})
    bag = backpack_from_tables(tables, selection)
    for profession, item_id in weapons.items():
        equipment = bag.equipment.get(item_id)
        if (
            equipment is None
            or equipment.slot != WEAPON_SLOT
            or equipment.profession not in (-1, int(profession))
            or not equipment.min_level <= plan.min_level <= equipment.max_level
        ):
            raise ValueError(f"Refinement reward item {item_id} is not a weapon available to profession {profession}")
    return selection


def derive_shared_copy_rules(paths, mission_ids, root, destination):
    """Derive only the base rule documents containing a selected shared trial.

    The authored invitation and entrance gates must agree. Keep the existing
    settings in these documents, leaving profession expansion to the rule
    compiler after it has resolved the complete prerequisite graph.

    Args:
        paths: Ordered rule file references in the base launch scenario.
        mission_ids: Mounted mission IDs chosen for common admission.
        root: Mounted numeric quest catalog root.
        destination: Directory owning generated profiles.

    Returns:
        Mapping of each replaced input to its generated path and TOML content.

    Raises:
        ValueError: A requested mission lacks one unambiguous shared copy rule.
    """
    if not mission_ids:
        return {}
    if not paths:
        raise ValueError("Shared copies require base mission rules")
    selected = select_mission_rules(read_mission_server_rows(root), read_mission_rules(paths))
    selectors = set()
    for mission_id in mission_ids:
        rule = selected.get(mission_id)
        if (
            rule is None
            or rule.client_accept is None
            or not isinstance(rule.action, Copy)
            or rule.branch is not None
            or rule.client_accept.allowed_professions != rule.action.copy_scene.allowed_professions
        ):
            raise ValueError(f"Shared copy {mission_id} requires matching unbranched invitation and entry gates")
        selectors.add(rule.limit_id if rule.mission_id is None else (rule.limit_id, rule.mission_id))
    derivatives = {}
    for index, path in enumerate(paths, start=1):
        rules = read_mission_rules(path)
        matches = selectors.intersection(rules)
        if not matches:
            continue
        entries = []
        for selector, rule in rules.items():
            values = rule.model_dump(exclude_unset=True, exclude_none=True)
            if selector in matches:
                values["shared_professions"] = True
            entries.append(values)
        generated = destination / f"shared-copy-rules-{index}.toml"
        derivatives[path] = generated, tomlkit.dumps({"rules": entries})
    return derivatives


def prepare_map_scenes(document, world, world_path, root, arguments, destination):
    """Apply mount admission and generate the requested mounted copy profiles.

    Args:
        document: Editable map TOML.
        world: Validated world preparation plan.
        world_path: Owner of the relative copy layouts.
        root: Mounted catalog root.
        arguments: Resolved original scenario settings for existing scene references.
        destination: Directory owning the generated map document.

    Raises:
        ValueError: A scene, mount rule or copy layout is missing or repeated.
    """
    profiles = document.get("scenario", {}).get("profiles", {})
    if "scene" not in profiles:
        raise ValueError("Map document requires a primary scene")
    existing = {}
    for scene, resolved in zip(
        [profiles["scene"], *profiles.get("extra_scene", [])],
        [arguments["game_scene"], *arguments.get("game_extra_scene", [])],
        strict=True,
    ):
        profile = scene if isinstance(scene, Mapping) else read_profile_document(resolved)
        class_id = profile["class_id"]
        if class_id in existing:
            raise ValueError(f"Duplicate scene class {class_id}")
        existing[class_id] = scene
    for key in world.pole_swim_scenes:
        scene = existing.get(key)
        if not isinstance(scene, Mapping) or not scene.get("ground_poles") or not scene.get("require_ground_contact"):
            raise ValueError(f"Surface swimming requires an inline scene with checked terrain for {key}")
        scene["allow_pole_swim"] = True
    for key, level in world.mount_min_level.items():
        scene = existing.get(int(key))
        if not isinstance(scene, Mapping):
            raise ValueError(f"Mount level requires an existing inline scene {key}")
        scene["mount_min_level"] = level
    if "extra_scene" not in profiles:
        profiles["extra_scene"] = tomlkit.aot()
    layouts = [read_profile_document((world_path.parent / name).resolve()) for name in world.layouts]
    if world.encounters:
        contacts = read_mission_contacts(root, set(map(int, world.encounters.actors)))
        layouts.extend(world.encounters.layout(root, key, contacts[key]) for key in sorted(contacts))
    for layout in layouts:
        profile = copy_scene_profile(root, layout)
        profile["ground_poles"] = reference(Path(profile["ground_poles"]), destination)
        class_id = profile["class_id"]
        if class_id in existing:
            raise ValueError(f"Duplicate scene class {class_id}")
        existing[class_id] = profile
        profiles["extra_scene"].append(tomlkit.item(profile))


def open_defeat_combat_targets(root, rules):
    """Expand verified selected personal defeat rules into ordinary combat target rows.

    Args:
        root: Mounted numeric catalog root.
        rules: Selected rules for the current review.

    Returns:
        Mission-gated combat rows with the authored health and no shared respawn.
    """
    selected = {
        rule.mission_id: rule.action.loot
        for rule in rules
        if isinstance(rule.action, LootAction) and rule.action.loot.open_defeat_type is not None
    }
    if not selected:
        return []
    contacts = localized_rows(root, "MisDictionary", selected.keys(), ("TarNpcSceneID0",))
    return [
        dict(
            scene_class=int(contacts[key]["TarNpcSceneID0"]),
            server_id=spawn.server_id,
            hp=loot.open_defeat_hp,
            requires_mission=key,
            experience=0,
        )
        for key, loot in selected.items()
        for spawn in loot.spawn
    ]


def prepare_combat_profile(base, world, rules, *, open_targets=()):
    """Bind opponents only for active private defeats and profession practice runs.

    Args:
        base: Resolved base attacks and targets.
        world: Local author settings for mounted private maps.
        rules: Validated quest rules for this profile.
        open_targets: Already checked personal targets from selected open-defeat rules.

    Returns:
        The validated combined combat configuration.

    Raises:
        ValueError: A target is absent, duplicated or awards extra experience.
    """
    expected = {
        (rule.mission_id, spawn.server_id)
        for rule in rules
        if rule.turn_in_on_defeat and isinstance(rule.action, LootAction)
        for spawn in rule.action.loot.spawn
    }
    additions = [target.model_dump(exclude_unset=True) for target in world.combat_targets]
    if any(type(target.get("requires_mission")) is not int for target in additions):
        raise ValueError("Private combat target coverage mismatch")
    provided = {(target["requires_mission"], target["server_id"]) for target in additions}
    if expected != provided or len(provided) != len(additions):
        raise ValueError("Private combat target coverage mismatch")
    if any(
        set(target) != {"scene_class", "server_id", "hp", "requires_mission", "experience"} or target["experience"] != 0
        for target in additions
    ):
        raise ValueError("Private combat requires a mission-gated opponent without additional awards")
    encounters = world.encounters
    for rule in rules:
        step = (
            rule.client_steps[0]
            if isinstance(rule.action, Copy) and rule.client_steps and not rule.branch
            else rule.mission_id
        )
        if encounters and str(step) in encounters.actors:
            actor = encounters.actors[str(step)]
            if not isinstance(rule.action, Copy) or rule.action.copy_scene.defeat_targets != [actor]:
                raise ValueError(f"Unmatched encounter target for mission {rule.mission_id}")
            hp = encounters.hp
        elif rule.client_steps and rule.branch and isinstance(rule.action, Copy):
            hp = world.practice_target_hp
            if hp is None:
                raise ValueError("A class practice requires configured target health")
        else:
            continue
        trial = rule.action.copy_scene
        additions.extend(
            dict(
                scene_class=trial.scene_class,
                server_id=target_id,
                hp=hp,
                requires_mission=rule.mission_id,
                experience=0,
            )
            for target_id in trial.defeat_targets or ()
        )
    targets = [*base["targets"], *additions, *open_targets]
    if len({(target["scene_class"], target["server_id"]) for target in targets}) != len(targets):
        raise ValueError("Duplicate combat target")
    combined = {**base, "targets": targets}
    Combat.model_validate(combined)
    return combined


def encode_nulls(value):
    """Preserve explicit legacy JSON null fields in generated TOML profiles."""
    if value is None:
        return {"json_null": True}
    if isinstance(value, dict):
        return {key: encode_nulls(child) for key, child in value.items()}
    if isinstance(value, list):
        return [encode_nulls(child) for child in value]
    return value


def write_world_outputs(contents, launch_paths, root, shared_copies):
    """Create exclusive outputs and validate their launch settings before retaining them.

    Args:
        contents: Generated file contents keyed by destination.
        launch_paths: The map and mission launch documents.
        root: Mounted quest catalog used to verify shared selectors.
        shared_copies: Mission IDs requiring shared admission in the result.

    Raises:
        OSError: An output cannot be created without replacing an existing file.
        ValueError: An output is already present, or the generated scenario or rules are invalid.
    """
    if any(path.exists() or path.is_symlink() for path in contents):
        raise ValueError("All generated profile paths must be new")
    missing = []
    directory = launch_paths[0].parent
    while not directory.exists():
        missing.append(directory)
        directory = directory.parent
    created, created_directories = [], []
    try:
        for directory in reversed(missing):
            directory.mkdir()
            created_directories.append(directory)
        for path, content in contents.items():
            with path.open("x", encoding="utf-8") as file:
                created.append(path)
                file.write(content)
        arguments = resolve_scenario(ConfigFiles.load(launch_paths))
        if shared_copies:
            selected = select_mission_rules(
                read_mission_server_rows(root), read_mission_rules(path_list(arguments.get("game_mission_rules")))
            )
            if any(
                mission_id not in selected or not selected[mission_id].shared_professions
                for mission_id in shared_copies
            ):
                raise ValueError("Generated rule selection lost a shared copy")
    except BaseException:
        for path in reversed(created):
            with suppress(FileNotFoundError):
                path.unlink()
        for directory in reversed(created_directories):
            with suppress(OSError):
                directory.rmdir()
        raise


def prepare_world(maps, missions, world_path, review_dir, output_dir):
    """Assemble launch documents and optional shared trial rules from original inputs.

    Args:
        maps: Existing map scenario document.
        missions: Existing mission scenario document.
        world_path: Copy layouts, mount levels, shared trials and an optional training workshop.
        review_dir: Directory containing compiled reviewed rules and rewards.
        output_dir: Destination for the generated TOML documents.

    Raises:
        ValueError: An input, reviewed reference or requested scene is invalid.
        OSError: An output cannot be created without replacing an existing file.
    """
    maps, missions, world_path, review_dir, output_dir = (
        path.resolve() for path in (maps, missions, world_path, review_dir, output_dir)
    )
    destinations = [output_dir / "maps.toml", output_dir / "lab-missions.toml"]
    if any(path.exists() or path.is_symlink() for path in destinations):
        raise ValueError("Both generated profile paths must be new")
    source_files = ConfigFiles.load([maps, missions])
    arguments = resolve_scenario(source_files)
    root = arguments.get("game_profession_cdn_root")
    if root is None:
        raise ValueError("Map scenario requires a mounted profession CDN root")
    if output_dir.is_relative_to(root):
        raise ValueError("Write generated profiles outside the mounted resource tree")
    world = WorldPlan.model_validate(read_profile_document(world_path))
    rules, rewards, training_reward = reviewed_inputs(root, arguments, review_dir, refinement=world.refinement)
    training_bag = prepare_training_bag(arguments, world.refinement, training_reward)
    base_rules = path_list(arguments.get("game_mission_rules"))
    derivatives = derive_shared_copy_rules(base_rules, world.shared_copies, root, output_dir)
    map_document = relocate_document(maps, output_dir)
    mission_document = relocate_document(missions, output_dir)
    prepare_map_scenes(map_document, world, world_path, root, arguments, output_dir)
    selected = list(read_mission_rules(rules).values())
    open_targets = open_defeat_combat_targets(root, selected)
    if (
        world.basic_attacks
        or world.encounters
        or open_targets
        or world.combat_targets
        or any(rule.turn_in_on_defeat or (rule.client_steps and rule.branch) for rule in selected)
    ):
        base = arguments.get("game_combat")
        if base is None:
            raise ValueError("Private defeats require a base combat profile")
        base = read_profile_document(base) if isinstance(base, Path) else base
        if world.basic_attacks:
            base = {**base, "attacks": complete_attacks(root, base["attacks"], world.basic_attacks)}
        combined = prepare_combat_profile(base, world, selected, open_targets=open_targets)
        for document in (map_document, mission_document):
            profiles = document.get("scenario", {}).get("profiles", {})
            if "combat" in profiles:
                profiles["combat"] = tomlkit.item(encode_nulls(combined))
                break
        else:
            raise ValueError("Missing combat profile in the output documents")
    for key, path in (("mission_rules", rules), ("starter_rewards", rewards)):
        owner = source_files.owners.get(("scenario", "inputs", key))
        document = map_document if owner == maps else mission_document
        inputs = document.setdefault("scenario", tomlkit.table()).setdefault("inputs", tomlkit.table())
        previous = inputs.get(key, [])
        previous = [previous] if isinstance(previous, str) else list(previous)
        if key == "mission_rules" and derivatives:
            previous = [
                reference(derivatives[source][0], output_dir) if source in derivatives else original
                for source, original in zip(base_rules, previous, strict=True)
            ]
        inputs[key] = [*previous, reference(path, output_dir)]
    if training_bag is not None:
        bag_path = output_dir / "training-bag.toml"
        bag_profiles = [
            profiles
            for document in (map_document, mission_document)
            if "bag" in (profiles := document.get("scenario", {}).get("profiles", {}))
        ]
        if not bag_profiles:
            raise ValueError("Missing backpack profile in the output documents")
        bag_profiles[0]["bag"] = reference(bag_path, output_dir)
        for profiles in bag_profiles[1:]:
            del profiles["bag"]
    contents = dict(zip(destinations, (map_document.as_string(), mission_document.as_string()), strict=True))
    if training_bag is not None:
        contents[bag_path] = tomlkit.dumps(training_bag)
    contents.update(derivatives.values())
    write_world_outputs(contents, destinations, root, world.shared_copies)


def main(argv=None):
    """Create launch profiles and optional shared trial rules from reviewed inputs.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps", type=Path, required=True, help="Base map TOML document")
    parser.add_argument("--missions", type=Path, required=True, help="Base mission TOML document")
    parser.add_argument("--world", type=Path, required=True, help="Authored quest world layout TOML")
    parser.add_argument("--review-dir", type=Path, required=True, help="Directory with compiled rules and rewards TOML")
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="Destination for generated launch documents and rules"
    )
    args = parser.parse_args(argv)
    try:
        prepare_world(args.maps, args.missions, args.world, args.review_dir, args.output_dir)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

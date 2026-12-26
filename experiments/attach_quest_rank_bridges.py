"""Reconnect rank reports with a missing catalog parent to an earned local trial."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_quest_attuned import contact, native_bonus
from attach_quest_defeats import CONTACT_RADIUS, append_scene_actors
from attach_quest_dialogues import contact_point, load_profile
from attach_quest_progression_levels import grounded_position
from attach_quest_rank_ladder import publish_ladder
from audit_mission_limits import load_tables
from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    read_mission_links,
)
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions


def resolve_bridge(binding, links, admission, proof, rank, scene, professions, bonus):
    """Reuse a completed rank without bypassing a live predecessor or duplicating a title.

    Args:
        binding: Operator-selected replacement for an absent predecessor.
        links: Mission graph in the mounted version.
        admission: Catalog limit on the pending report.
        proof: Existing report proving the same trial.
        rank: Rank binding for the first public fight.
        scene: Destination named in the mission dictionary.
        professions: Jobs whose home is the destination.
        bonus: Numeric title and currency grants.

    Returns:
        Proof and reward portion of the new report.

    Raises:
        ValueError: A native path is present or the local proof refers to another award.
    """
    key, missing = binding["mission_id"], binding["missing_parent"]
    trial = proof.cultivation_trial_id
    public = [entry for entry in rank["public_trials"] if entry["mission_id"] == trial]
    if (
        missing in links
        or links[key][0]
        or links[key][2] != (1, 5)
        or [value for value in admission["m_PreMisIDOr"] if value > 0] != [missing]
        or any(
            value > 0
            for name in ("m_PreMisIDAnd", "m_PreMisIDNot")
            for value in admission.get(name, ())
        )
        or proof.scene_class != scene
        or proof.reach_cultivation != rank["level"]
        or trial not in rank["trial_missions"]
        or len(public) != 1
        or not professions
        or set(professions) != set(public[0]["professions"])
        or proof.access is None
        or set(proof.access.professions) != set(professions)
        or admission["m_LowLevel"] < public[0]["min_role_level"]
        or not bonus.get("title_id")
        or proof.title_id == bonus["title_id"]
    ):
        raise ValueError(
            f"Existing rank cannot replace the catalog predecessor for report {key}"
        )
    return {
        "mission_id": key,
        "prerequisite_id": binding["after"],
        "scene_class": scene,
        "access": {
            "min_level": admission["m_LowLevel"],
            "professions": sorted(professions),
        },
        "action": {"reach_cultivation": rank["level"], "cultivation_trial_id": trial},
        **bonus,
    }


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output):
    """Attach verified local mentors and titles to existing home-city routes.

    Args:
        configs: Launch layers, starting with the mission owner.
        policy: Operator-selected proof and contacts.
        apk: Local numeric table source.
        schema: Field definitions matching the source.
        output: A new world beside the source.

    Returns:
        Installed reports, with no additional rank transitions.
    """
    owner = configs[0]
    if owner.parent != output.parent or output in configs or output.exists():
        raise ValueError("Choose a new world beside the existing map")
    launch, primary, options = load_profile(configs)
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    existing = parse_missions(options["quest"])
    root = Path(launch["game_profession_cdn_root"])
    links = read_mission_links(root)
    tables = {
        key: values
        for key, (values, _) in load_tables(
            apk,
            schema.read_text(encoding="utf-8-sig"),
            ("MisBase", "MisBonus", "MisLimit", "XiuZhenLevel"),
        ).items()
    }
    bindings = policy["reports"]
    keys = {row["mission_id"] for row in bindings}
    if not keys or len(keys) != len(bindings) or keys.intersection(existing):
        raise ValueError("Rank reports must be unique new IDs")
    targets = localized_rows(
        root, "MisDictionary", keys, ("TarNpcSceneID0", "TarNpcDataID0"), integers=True
    )
    ids = {int(row["TarNpcDataID0"]) for row in targets.values()}
    attrs = localized_rows(
        root, "NpcAttr", ids, ("ForceId", "Level", "CombatNPC"), integers=True
    )
    world = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    profile = world["scenario"]["profiles"]
    actors = defaultdict(list)
    for binding in bindings:
        key = binding["mission_id"]
        scene = scenes[int(targets[key]["TarNpcSceneID0"])]
        model = int(targets[key]["TarNpcDataID0"])
        proof = existing[binding["after"]]
        (rank,) = (
            r
            for r in profile["cultivation"]["ranks"]
            if proof.cultivation_trial_id in r["trial_missions"]
        )
        limit = tables["MisLimit"][tables["MisBase"][key]["m_LimitID"]]
        bonus = native_bonus(key, tables, award_experience=False)
        row = resolve_bridge(
            binding,
            links,
            limit,
            proof,
            rank,
            scene.class_id,
            scene.start_professions,
            bonus,
        )
        if (
            tables["XiuZhenLevel"][rank["rank_id"]]["m_UnlockTitleId"]
            != bonus["title_id"]
        ):
            raise ValueError(f"Unexpected title for {key}")
        traits = attrs[model]
        if (
            int(traits["CombatNPC"])
            or int(traits["ForceId"]) != 1
            or any(n.data_id == model for n in scene.npcs)
        ):
            raise ValueError(f"Unavailable mentor {model}")
        point = grounded_position(scene, binding["position"])
        actor = SceneNpc(binding["actor_id"], model, point, int(traits["Level"]), 1)
        contact_point(scene, proof.turn_in_npc.area.position, actor, CONTACT_RADIUS)
        actors[scene.class_id].append(actor)
        row["npc"] = contact(actor, CONTACT_RADIUS)
        profile["quest"].append(row)
    append_scene_actors(world, actors)
    publish_ladder(configs, world, existing, {}, keys, output)
    return {"added": sorted(keys), "loaded": len(existing) + len(keys)}


def main(argv=None):
    """Publish a new profile after checking its full dependency graph."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World, combat and support files",
    )
    for option in ("pack", "apk", "schema", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args(argv)
    with cache_route_searches():
        result = attach(
            [path.resolve() for path in args.config],
            read_profile_document(args.pack),
            args.apk,
            args.schema,
            args.output.resolve(),
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()

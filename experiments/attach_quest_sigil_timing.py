"""Attach a confirmed sigil handover and the following numeric countdown."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

import tomlkit
from acceptance_navigation import route_to
from attach_quest_attuned import native_bonus
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile, toml_values
from attach_quest_progression_levels import publish_profiles
from attach_quest_veteran_reports import selected_reward_catalog
from audit_mission_limits import load_tables
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import read_mission_links
from pwm.config.profile_fields import Id
from pwm.game.global_missions import parse_missions


class SigilTiming(Model):
    """The existing recovered seal, the issued sigil, and its activation deadline."""

    pickup: Id
    activation: Id
    wait: Id
    seal: Id
    sigil: Id
    level: Id
    seconds: Id


def build_sigil_quests(policy, previous, awards):
    """Consume the earned sigil and record activation before starting the timer."""
    operation = previous.item_operation
    contact = previous.turn_in_npc
    if (
        previous.mission_id != policy.pickup
        or operation is None
        or (operation.kind, operation.item_id, operation.count) != ("pickup", policy.seal, 1)
        or contact is None
        or contact.area is None
        or contact.scene_class != previous.scene_class
    ):
        raise ValueError("Sigil activation requires the collected seal and its mounted public contact")
    common = {
        "scene_class": previous.scene_class,
        "npc": {"data_id": contact.data_id, "position": list(contact.area.position), "radius": contact.area.radius},
        "access": {"min_level": policy.level},
    }
    activated = {
        **common,
        "mission_id": policy.activation,
        "prerequisite_id": policy.pickup,
        "action": {
            "item_operation": {
                "kind": "deliver",
                "item_id": policy.sigil,
                "count": 1,
                "source_id": contact.data_id,
                "scene_class": previous.scene_class,
            }
        },
        **awards[policy.activation],
    }
    elapsed = {
        **common,
        "mission_id": policy.wait,
        "prerequisite_id": policy.activation,
        "action": {"countdown_seconds": policy.seconds},
        **awards[policy.wait],
    }
    return activated, elapsed


def verified_awards(policy, root, apk, schema):
    """Confirm the source chain, its role gate, timer and original sigil item."""
    tables = {
        name: rows
        for name, (rows, _) in load_tables(apk, schema, ("MisBase", "MisBonus", "MisLimit", "MisTimer")).items()
    }
    links = read_mission_links(root)
    for key, parent, logic in ((policy.activation, policy.pickup, 13), (policy.wait, policy.activation, 12)):
        base = tables["MisBase"][key]
        limit = tables["MisLimit"][base["m_LimitID"]]
        if (
            links[key][0]
            or links[key][2] != (5, logic)
            or links[parent][1].get("NextMisID0") != key
            or [item for item in limit["m_PreMisIDOr"] if item > 0] != [parent]
            or base["m_AutoAccept"] != 0
            or limit["m_LowLevel"] != policy.level
        ):
            raise ValueError(f"Unsupported sigil chain source at {key}")
    timer = tables["MisBase"][policy.wait]["m_LogicID"][0]
    awards = {
        key: native_bonus(key, tables, award_experience=True) for key in (policy.pickup, policy.activation, policy.wait)
    }
    if tables["MisTimer"][timer]["m_CountDownTime"] != policy.seconds or awards[policy.pickup].get("items") != [
        {"item_id": policy.sigil, "quantity": 1}
    ]:
        raise ValueError("The source countdown or sigil award does not match the mounted edition")
    return awards


def attach(configs, policy, apk, schema, output, bag_output):
    """Preserve the play-tested seal hunt and publish its activated continuation."""
    owner = configs[0]
    if output in configs or output == bag_output or output.parent != owner.parent or output.exists():
        raise ValueError("Sigil output must be a new profile beside the original quest owner")
    if ConfigFiles.load(configs).owners.get(("scenario", "profiles", "quest")) != owner:
        raise ValueError("Pass the world that defines scenario.profiles.quest first")
    settings, primary, options = load_profile(configs)
    awards = verified_awards(
        policy, Path(settings["game_profession_cdn_root"]), apk, schema.read_text(encoding="utf-8-sig")
    )
    previous = parse_missions(options["quest"])
    parent = previous[policy.pickup]
    rows = build_sigil_quests(policy, parent, awards)
    scene = next(scene for scene in (primary, *options["extra_scenes"]) if scene.class_id == parent.scene_class)
    if not scene.supports_public_return or not scene.require_ground_contact:
        raise ValueError("The sigil must be handed in at a checked public contact")
    route_to(scene, scene.spawn, parent.turn_in_npc.area, dry_only=True)
    with selected_reward_catalog(configs, bag_output, {policy.sigil}) as (bag_world, *extras):
        world = tomlkit.parse(bag_world.read_text(encoding="utf-8-sig"))
        quests = world["scenario"]["profiles"]["quest"]
        quest = next(row for row in quests if row["mission_id"] == policy.pickup)
        if quest.get("items"):
            raise ValueError("The mounted seal report already grants another item")
        quest["items"] = awards[policy.pickup]["items"]
        quests.extend(tomlkit.item(toml_values(list(rows))))
        with staged_toml(owner, world) as stage:
            _, _, resolved = load_profile([stage, *extras])
            after = parse_missions(resolved["quest"])
            expected = previous | {policy.pickup: replace(parent, items=((policy.sigil, 1),))}
            if after.keys() - previous.keys() != {policy.activation, policy.wait} or any(
                after[key] != value for key, value in expected.items()
            ):
                raise ValueError("The sigil handover changed an unrelated mission")
            publish_profiles(((stage, output),))
    return {"base": len(previous), "added": len(rows), "loaded": len(after)}


def main(argv=None):
    """Compose a verified native countdown over the existing local seal hunt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    for name in ("pack", "apk", "schema", "output", "bag-output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args(argv)
    output = attach(
        [path.resolve() for path in args.config],
        SigilTiming.model_validate(read_profile_document(args.pack)),
        args.apk,
        args.schema,
        args.output.resolve(),
        args.bag_output.resolve(),
    )
    print(json.dumps(output))


if __name__ == "__main__":
    main()

"""Extend an existing mounted profile with its authored refinement lessons."""

import argparse
import json
import os
import tomllib
from dataclasses import replace
from pathlib import Path

import tomlkit
from attach_quest_defeats import attach_refinement_followups, staged_toml
from attach_quest_dialogues import load_profile, toml_values
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.config.world import read_quest_profile
from pwm.game.global_cultivation import CultivationRanks
from pwm.game.global_game import parse_cultivation
from pwm.game.global_missions import parse_mission, parse_missions


@cache_catalog_reads()
def attach_refinements(config, policy, output):
    """Write a profile that changes only the named trial rewards and adds the lessons.

    Args:
        config: Existing launch files, beginning with the file owning the quest list.
        policy: Authored equipment grant and refinement follow-up rules.
        output: New launch file beside its quest owner.

    Returns:
        Counts of original, changed, added and loaded missions.

    Raises:
        FileExistsError: The destination already exists.
        ValueError: The profile ownership, source trials or resulting rules disagree.
    """
    owner, *extras = config
    field = ("scenario", "profiles", "quest")
    if output in config or output.parent != owner.parent or ConfigFiles.load(config).owners.get(field) != owner:
        raise ValueError("Pass the quest owner first and choose a new output beside it")
    if output.exists():
        raise FileExistsError(output)
    settings, primary, options = load_profile(config)
    before = parse_missions(options["quest"])
    grants = {row["grant"] for row in policy["quests"]}
    if not grants or len(grants) != len(policy["quests"]) or grants - before.keys():
        raise ValueError("A refinement pack must name distinct mounted preparation quests")
    source = policy.get("source", "cultivation")
    if source == "cultivation":
        cultivation = parse_cultivation(options.get("cultivation"), before)
        if not isinstance(cultivation, CultivationRanks) or grants - cultivation.trials.keys():
            raise ValueError("Cultivation supplies require mounted trials")
    elif source == "public":
        if any(before[key].copy_scene or before[key].turn_in_npc is None for key in grants):
            raise ValueError("Public supplies require mounted preparation quests with a local recipient")
        models = options.get("creation_models")
        if not models or {str(job) for job, _ in models} - policy["weapons"].keys():
            raise ValueError("Public supplies must include one compatible weapon per playable profession")
    else:
        raise ValueError("Refinement source must be 'cultivation' or 'public'")
    raw = read_quest_profile(settings["game_quest"])
    raw = raw if isinstance(raw, list) else [raw]
    changed = [row for row in raw if row["mission_id"] in grants]
    if len(changed) != len(grants):
        raise ValueError("The refinement grant rows must belong to the editable quest owner")
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    before_count = len(changed)
    attach_refinement_followups(policy, changed, before, scenes, options["bag"])
    revised, added = changed[:before_count], changed[before_count:]
    expected = (
        before
        | {
            row["mission_id"]: replace(
                before[row["mission_id"]],
                auto_accept_next=row["auto_accept_next"],
                items=tuple((item["item_id"], item["quantity"]) for item in row["items"]),
                profession_items=row["profession_items"],
            )
            for row in revised
        }
        | {row["mission_id"]: parse_mission(row, None) for row in added}
    )
    document = tomlkit.parse(owner.read_text(encoding="utf-8-sig"))
    document["scenario"]["profiles"]["quest"] = toml_values([*raw, *added])
    with staged_toml(owner, document) as stage:
        _, _, combined = load_profile([stage, *extras])
        after = parse_missions(combined["quest"])
        if after != expected or any(combined.get(key) != options.get(key) for key in ("cultivation", "combat")):
            raise ValueError("The refinement pack changed an unrelated mission, cultivation or combat rule")
        if os.name == "nt":
            stage.rename(output)
        else:
            output.hardlink_to(stage)
    return {"base": len(before), "changed": len(revised), "added": len(added), "loaded": len(after)}


def main():
    """Run the mounted refinement overlay compiler from command-line configuration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    policy = tomllib.loads(args.pack.read_text(encoding="utf-8-sig"))
    print(json.dumps(attach_refinements([path.resolve() for path in args.config], policy, args.output.resolve())))


if __name__ == "__main__":
    main()

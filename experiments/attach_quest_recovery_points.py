"""Attach reviewed recovery selections to the existing quest world profile."""

import argparse
import json
from pathlib import Path

from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import publish_profiles
from prepare_quest_world import relocate_document
from pwm.config.base import read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario


def attach(configs, pack, output):
    """Validate a recovery-only overlay using the normal startup loader.

    Args:
        configs: World owner followed by the remaining launch profiles.
        pack: Reviewed recovery point selections.
        output: New world profile to publish after validation.

    Returns:
        Resolved recovery coordinates indexed by selected scene ID.

    Raises:
        ValueError: A selection is invalid or conflicts with an existing setting.
        OSError: An input cannot be read or the output cannot be created.
    """
    policy = read_profile_document(pack)
    scenario = policy.get("scenario", {})
    profiles = scenario.get("profiles", {})
    if set(policy) != {"scenario"} or set(scenario) != {"profiles"} or set(profiles) != {"recovery_points"}:
        raise ValueError("The package must contain only scenario.profiles.recovery_points")
    selections = profiles["recovery_points"]
    if not isinstance(selections, dict) or not selections:
        raise ValueError("The package must select recovery points for at least one scene")
    if output.resolve() in {path.resolve() for path in (*configs, pack)}:
        raise ValueError("The output must differ from the input profiles and package")
    launch = resolve_scenario(ConfigFiles.load(configs))
    if duplicates := selections.keys() & (launch.get("game_recovery_points") or {}).keys():
        raise ValueError(f"Recovery selections already exist for {', '.join(sorted(duplicates))}")
    owner, *layers = configs
    world = relocate_document(owner, output.parent, arguments=launch)
    profiles = world["scenario"]["profiles"]
    profiles["recovery_points"] = {**profiles.get("recovery_points", {}), **selections}
    with staged_toml(output, world) as stage:
        settings, primary, options = load_profile((stage, *layers))
        if any(settings["game_recovery_points"].get(key) != value for key, value in selections.items()):
            raise ValueError("The published profile would lose recovery selections")
        resolved = {
            scene.class_id: scene.recovery_point
            for scene in (primary, *options["extra_scenes"])
            if str(scene.class_id) in selections
        }
        publish_profiles(((stage, output),))
    return resolved


def main():
    """Publish a new world profile with the selected Safe points."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, action="append", required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps({"recovery_points": attach(args.config, args.pack, args.output)}, sort_keys=True))


if __name__ == "__main__":
    main()

"""Restore late practice ranks to a completed campaign without replaying quest authoring."""

import argparse
import json
from pathlib import Path

import tomlkit
from prepare_quest_level_nine import Pilot, build_practice

from pwm.config.base import read_profile_document


def restore(world, source, policy, output):
    """Add missing ranks to a sibling of the mounted campaign profile.

    Keeping the document beside its owner preserves relative map and bag references.
    An older introduction may not replace an already earned campaign requirement.

    Args:
        world: Assembled map document with inline starter nodes.
        source: Original practice list used before attaching the campaign.
        policy: Route definitions used for that campaign.
        output: New TOML file beside the map document.

    Returns:
        Number of recovered practice nodes.

    Raises:
        ValueError: The profile does not match the campaign or a node conflicts.
        OSError: A source is unreadable or the new file cannot be created.
    """
    if output.parent.resolve() != world.parent.resolve() or output.suffix.lower() != ".toml":
        raise ValueError("Choose a sibling TOML output to preserve relative profile references")
    document = tomlkit.parse(world.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    current = profiles.get("practice")
    if not isinstance(current, list) or not all(node in current for node in build_practice(policy)):
        raise ValueError("The selected world must already have the campaign starter nodes")
    combined = build_practice(policy, current, source)
    profiles["practice"] = combined
    rendered = tomlkit.dumps(document)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(rendered)
    return len(combined) - len(current)


def main():
    """Recover ranks in a new local profile and report the change to the operator."""
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "source", "policy", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    policy = Pilot.model_validate(read_profile_document(args.policy))
    count = restore(args.world, args.source, policy, args.output)
    print(json.dumps({"world": str(args.output), "restored_nodes": count}))


if __name__ == "__main__":
    main()

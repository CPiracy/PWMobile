"""Attach an authored public cultivation trial, report and round trip."""

import argparse
import json
import tomllib
from pathlib import Path

import tomlkit

from pwm.game.global_missions import parse_mission


def attach(base, pack, output):
    """Write a companion map profile with the specified proof and report.

    Args:
        base: Existing assembled map TOML.
        pack: Authored trial and return-route TOML.
        output: New map TOML beside the base's relative companions.

    Returns:
        Report identity and the two public routes added.

    Raises:
        ValueError: The author's links disagree with the mounted profiles.
    """
    if base.resolve().parent != output.resolve().parent:
        raise ValueError("Keep the new map profile beside the source's relative companions")
    with pack.open("rb") as file:
        policy = tomllib.load(file)
    document = tomlkit.parse(base.read_text(encoding="utf-8-sig"))
    profiles = document["scenario"]["profiles"]
    missions = {row["mission_id"]: row for row in profiles["quest"]}
    scenes = {row["class_id"]: row for row in (profiles["scene"], *profiles["extra_scene"])}
    rank_key = policy["rank"]["rank_id"]
    proof_id = policy["rank"]["trial_mission"]
    minimum = policy["rank"]["min_role_level"]
    rank = next(row for row in profiles["cultivation"]["ranks"] if row["rank_id"] == rank_key)
    report = policy["report"]
    trial = missions[proof_id]
    report_id = report["mission_id"]
    if (
        report_id in missions or proof_id in rank["trial_missions"]
        or report["prerequisite_id"] != proof_id or report["access"]["min_level"] != minimum
        or report["action"] != {"reach_cultivation": rank["level"], "cultivation_trial_id": proof_id}
        or not trial.get("action", {}).get("loot", {}).get("personal_targets")
    ):
        raise ValueError("The public battle and new report must prove the same unassigned rank")
    contacts = [row.get("turn_in_npc") for row in missions.values() if row["scene_class"] == report["scene_class"]]
    if report["npc"] not in contacts:
        raise ValueError("The report must reuse a mounted contact")
    endpoints = {(trial["scene_class"], report["scene_class"]), (report["scene_class"], trial["scene_class"])}
    routes = policy["routes"]
    if len(routes) != 2 or {(row["scene_class"], row["destination_scene"]) for row in routes} != endpoints:
        raise ValueError("The report and battle scenes require a public round trip")
    parse_mission(report, None)
    for row in routes:
        scene = scenes[row["scene_class"]]
        previous = scene.setdefault("feitian_routes", [])
        if any(route["destination_scene"] == row["destination_scene"] for route in previous):
            raise ValueError("The public route is already mounted")
        previous.append({key: value for key, value in row.items() if key != "scene_class"})
    rank["trial_missions"].append(proof_id)
    rank.setdefault("public_trials", []).append({
        "mission_id": proof_id,
        "min_role_level": minimum,
        "professions": report["access"]["professions"],
    })
    profiles["quest"].append(report)
    with output.open("x", encoding="utf-8", newline="") as file:
        file.write(tomlkit.dumps(document))
    return {"report": report_id, "proof": proof_id, "public_routes": sorted(endpoints)}


def main():
    """Load named profiles and print the attached author rule identities."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(attach(args.base, args.pack, args.output)))


if __name__ == "__main__":
    main()

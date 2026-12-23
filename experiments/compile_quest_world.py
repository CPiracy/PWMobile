#!/usr/bin/env python3
"""Compile a quest world repeatedly until no new reviewed route is available."""

import argparse
import json
import sys
from contextlib import redirect_stdout, suppress
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

import tomlkit
from acceptance_navigation import cache_route_searches
from compile_authored_mission_rules import export_toml
from compile_quest_balance import compile_balance
from compile_quest_batches import assemble
from prepare_quest_world import prepare_world
from quest_batch_routes import Admissions
from quest_encounters import EncounterPlan
from quest_level_goals import materialize_levels

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.config.scenario import resolve_scenario


def prepare_pass(stage, draft, maps, missions, world):
    """Build a complete overlay and launch documents in a private staging directory.

    Args:
        stage: Existing private staging directory beside the final output.
        draft: Compiled rule and reward data for all active offers.
        maps: Original map scenario.
        missions: Original mission scenario.
        world: Authored world layout and admission plan.
    """
    review = stage / "review"
    export_toml(review, draft)
    for artifact in review.iterdir():
        artifact.rename(stage / artifact.name)
    review.rmdir()
    prepare_world(maps, missions, world, stage, stage)


def apply_pass(document, previous, combined, result):
    """Validate monotonic compiler progress and retain the original TOML comments.

    Args:
        document: Editable authored balance document.
        previous: Plain balance data supplied to the compiler.
        combined: Compiler's proposed balance data.
        result: Diagnostics for this pass.

    Raises:
        ValueError: A pass removed or changed a prior offer, or misreported additions.
    """
    old = previous["offers"]
    new = combined["offers"]
    added = [str(key) for key in result["added"]]
    if (
        len(added) != len(set(added))
        or set(added) != new.keys() - old.keys()
        or any(new.get(key) != offer for key, offer in old.items())
        or combined.keys() != previous.keys()
        or any(combined.get(key) != value for key, value in previous.items() if key != "offers")
        or result["admitted_routes"].keys() != set(result["added"])
    ):
        raise ValueError("Quest compiler did not report monotonic offer progress")
    for key in added:
        document["offers"][key] = new[key]


def publish_review(stage, output):
    """Publish the complete review in a new directory without replacing files.

    Args:
        stage: Final validated staging directory with all review artifacts.
        output: Exclusive destination beside the staging directory.

    Raises:
        OSError: An output directory or file could not be created.
    """
    output.mkdir()
    created = []
    try:
        for artifact in stage.iterdir():
            destination = output / artifact.name
            with destination.open("xb") as stream:
                created.append(destination)
                with artifact.open("rb") as source:
                    copyfileobj(source, stream)
    except BaseException:
        for destination in reversed(created):
            with suppress(FileNotFoundError):
                destination.unlink()
        with suppress(OSError):
            output.rmdir()
        raise


@cache_catalog_reads()
@cache_route_searches()
def compile_world(
    baseline_path,
    balance_path,
    policy_path,
    maps,
    missions,
    world,
    profiles,
    output,
    *,
    preserve_balance=None,
    source_spawn_review=None,
):
    """Build the full review and recompute reachability until a pass adds nothing.

    Recompile each cumulative offer set against the original world documents.
    Reusing the preceding generated world as its base would duplicate overlays
    and preserve stale contacts or profession gates between passes.

    Args:
        baseline_path: Original numeric-reference inspection.
        balance_path: Authored balance plan including the starting offers.
        policy_path: Local approvals and missing dependency fields.
        maps: Original map scenario.
        missions: Original mission scenario.
        world: Authored layouts and admission settings.
        profiles: Additional scenario documents in launch order.
        output: New destination for the final review and launch documents.
        preserve_balance: Previously accepted TOML whose offer IDs must remain available.
        source_spawn_review: External fingerprinted target audit for optional source positions.

    Returns:
        Initial, added and unassigned counts and total number of passes.

    Raises:
        ValueError: An authored input or generated pass is invalid.
        OSError: The destination or an intermediate output cannot be created.
    """
    output = output.parent.resolve() / output.name
    if output.exists() or output.is_symlink():
        raise ValueError("The generated review directory must be new")
    maps, missions, world = (path.resolve() for path in (maps, missions, world))
    root = resolve_scenario(ConfigFiles.load([maps, missions])).get("game_profession_cdn_root")
    if root is None:
        raise ValueError("Map scenario requires a mounted profession CDN root")
    if output.is_relative_to(root):
        raise ValueError("Write generated reviews outside the mounted resource tree")
    baseline = read_json_profile(baseline_path)
    source_options = (
        {"source_review": read_json_profile(source_spawn_review)} if source_spawn_review is not None else {}
    )
    if "encounters" in (settings := read_profile_document(world)):
        source_options["encounters"] = EncounterPlan.model_validate(settings["encounters"])
    document = tomlkit.parse(balance_path.read_text(encoding="utf-8-sig"))
    materialize_levels(document, root)
    required = set()
    if preserve_balance is not None:
        accepted = read_profile_document(preserve_balance).get("offers")
        if (
            not isinstance(accepted, dict)
            or not accepted
            or any(not key.isascii() or not key.isdecimal() or key.startswith("0") for key in accepted)
        ):
            raise ValueError("Previously accepted balance must contain positive numeric offer IDs")
        required.update(accepted)
    admissions = Admissions.model_validate(read_profile_document(policy_path))
    draft = compile_balance(baseline, document.unwrap())
    initial_count = len(document["offers"])
    profiles = [path.resolve() for path in profiles]
    missing = []
    parent = output.parent
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    created = []
    try:
        for directory in reversed(missing):
            directory.mkdir()
            created.append(directory)
        added, admitted_routes = [], {}
        open_defeat_records = {}
        counts = []
        while True:
            with TemporaryDirectory(prefix=".quest-world-", dir=output.parent) as directory:
                stage = Path(directory)
                prepare_pass(stage, draft, maps, missions, world)
                previous = document.unwrap()
                with redirect_stdout(sys.stderr):
                    combined, result = assemble(
                        baseline,
                        previous,
                        admissions,
                        [stage / "maps.toml", stage / "lab-missions.toml", *profiles],
                        **source_options,
                    )
                apply_pass(document, previous, combined, result)
                open_defeat_records.update(result.get("open_defeats", {}))
                counts.append(len(result["added"]))
                if result["added"]:
                    added.extend(result["added"])
                    admitted_routes.update(result["admitted_routes"])
                    draft = compile_balance(baseline, combined)
                    continue
                if lost := required - combined["offers"].keys():
                    raise ValueError("Missing previously approved offers: " + ", ".join(sorted(lost, key=int)))
                summary = {
                    "previous": initial_count,
                    "passes": len(counts),
                    "added": len(added),
                    "remaining": result["remaining"],
                }
                result.update(
                    previous=initial_count,
                    added=added,
                    admitted_routes=admitted_routes,
                    passes=len(counts),
                    additions_per_pass=counts,
                )
                if open_defeat_records:
                    result["open_defeats"] = open_defeat_records
                (stage / "balance.toml").write_text(document.as_string(), encoding="utf-8")
                (stage / "batch.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
                publish_review(stage, output)
                return summary
    finally:
        for directory in reversed(created):
            with suppress(OSError):
                directory.rmdir()


def main(argv=None):
    """Run the cumulative quest compiler using the local authored inputs.

    Args:
        argv: Optional command-line arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="Complete original report with numeric references")
    parser.add_argument("--balance", type=Path, required=True, help="Authored quest balance TOML")
    parser.add_argument("--policy", type=Path, required=True, help="Local approvals and missing dependency fields")
    parser.add_argument("--maps", type=Path, required=True, help="Original map scenario TOML")
    parser.add_argument("--missions", type=Path, required=True, help="Original mission scenario TOML")
    parser.add_argument("--world", type=Path, required=True, help="Authored copy layouts and admission settings")
    parser.add_argument("--profile", type=Path, action="append", default=[], help="Additional launch profile, in order")
    parser.add_argument(
        "--preserve-balance", type=Path, help="Require every previously accepted offer ID in the rebuilt world"
    )
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for the complete review")
    parser.add_argument(
        "--source-spawn-review", type=Path, help="External fingerprinted offline target audit with ground checks"
    )
    args = parser.parse_args(argv)
    try:
        summary = compile_world(
            args.baseline,
            args.balance,
            args.policy,
            args.maps,
            args.missions,
            args.world,
            args.profile,
            args.output_dir,
            preserve_balance=args.preserve_balance,
            source_spawn_review=args.source_spawn_review,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

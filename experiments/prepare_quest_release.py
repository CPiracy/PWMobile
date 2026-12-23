"""Build a complete batch and its independent post-load review from one set of local inputs."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from prepare_quest_catalog import prepare
from quest_batch_report import compare_packages

from pwm.config.base import read_json_profile
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario


def verify_release(before, after, comparison, index):
    """Compare the pre-build gates, reloaded inventory and previous accepted batch.

    Args:
        before: Source conditions selected before generating the profile.
        after: Conditions independently recomputed from the post-load batch.
        comparison: Changes relative to the previous audited package.
        index: Per-mission evidence for the generated world.

    Returns:
        Counts of loaded, held and changed objectives for the operator.

    Raises:
        ValueError: A prior offer disappeared or the evidence describes another build.
    """
    missions = index["missions"]
    counts = Counter(row["stage"] for row in missions.values())
    live = {int(key) for key, row in missions.items() if row["stage"] == "loaded"}
    delta = comparison["active"]
    if (
        before != after
        or before["missions"].keys() != missions.keys()
        or counts.keys() - {"loaded", "draft", "unbound"}
        or counts != index["summary"]["stages"]
        or delta["lost"]
        or len(live) != comparison["baseline"]["active"] + len(delta["added"])
        or any(set(delta[name]) - live for name in ("added", "changed_rules", "changed_rewards"))
    ):
        raise ValueError("Quest release and post-load evidence disagree")
    return dict(
        loaded=len(live),
        remaining=len(missions) - len(live),
        draft=counts["draft"],
        unbound=counts["unbound"],
        added=len(delta["added"]),
        changed_rules=len(delta["changed_rules"]),
        changed_rewards=len(delta["changed_rewards"]),
    )


def build_release(args, root, directory):
    """Run the same isolated command-line checks used for individual batch reviews.

    The initial target inventory must come from the prior accepted world. The
    independent final inventory uses the new world. A held objective can never
    supply its own spawn evidence for the same pass.

    Args:
        args: Operator-selected profiles, source documents and policies.
        root: Resolved local catalog used by the original world.
        directory: Empty staging directory beside the requested destination.

    Returns:
        Verified counts after loading the new profile.

    Raises:
        subprocess.CalledProcessError: A component rejected its inputs.
        ValueError: The old and new author or admission sets disagree.
    """
    schema = sys.stdin.buffer.read() if args.schema == Path("-") else args.schema.read_bytes()
    source = ["--apk", args.apk, "--schema", "-", "--catalog-root", root]
    policy = args.policy_dir
    access = ["--access-policy", policy / "quest-access.toml"]
    groups = ["--policy", policy / "quest-batches.toml"]
    extra = [item for profile in args.profile for item in ("--profile", profile)]
    base, batch = directory / "base.json", directory / "batch"
    gates, review = directory / "gates", directory / "review"

    def report(tool, output, *options):
        """Keep subprocess output separate from the final machine-readable summary."""
        with output.open("xb") as stream:
            subprocess.run(
                [sys.executable, Path(__file__).with_name(tool + ".py"), *options],
                input=schema if "--schema" in options else b"",
                stdout=stream,
                check=True,
            )

    report("inspect_missing_missions", base, "--profile", args.maps, "--profile", args.missions, *extra, "--references")
    report(
        "compile_quest_access",
        directory / "access.json",
        *source,
        *groups,
        *access,
        "--balance",
        policy / "quest-balance.toml",
        "--output-dir",
        gates,
    )
    targets = directory / "previous-targets.json"
    report("audit_mission_targets", targets, *source, "--baseline", base, "--package", args.previous, "--check-ground")
    report(
        "compile_quest_world",
        directory / "world.json",
        "--baseline",
        base,
        "--balance",
        gates / "balance.toml",
        *groups,
        "--world",
        policy / "quest-world.toml",
        "--maps",
        args.maps,
        "--missions",
        args.missions,
        *extra,
        "--preserve-balance",
        args.previous / "balance.toml",
        "--source-spawn-review",
        targets,
        "--output-dir",
        batch,
    )
    report(
        "inspect_missing_missions",
        batch / "remaining.json",
        "--profile",
        batch / "maps.toml",
        "--profile",
        batch / "lab-missions.toml",
        *extra,
        "--references",
    )
    report(
        "audit_quest_balance",
        batch / "audit.json",
        "--catalog-root",
        root,
        "--baseline",
        base,
        "--remaining",
        batch / "remaining.json",
        "--balance",
        batch / "balance.toml",
    )
    report(
        "prepare_quest_catalog",
        directory / "review.json",
        *source,
        *access,
        "--package",
        batch,
        "--baseline",
        base,
        "--repeat-policy",
        policy / "quest-repeat.toml",
        "--level",
        str(args.level),
        "--output-dir",
        review,
    )
    delta = compare_packages(args.previous, batch)
    result = verify_release(
        read_json_profile(gates / "admission-checks.json"),
        read_json_profile(review / "admission-checks.json"),
        delta,
        read_json_profile(review / "catalog.json"),
    )
    (directory / "comparison.json").write_text(json.dumps(delta, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    """Publish a new, offline review directory only after all checks pass."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps", type=Path, required=True, help="Original map document before generated overlays")
    parser.add_argument(
        "--missions", type=Path, required=True, help="Original quest document before generated overlays"
    )
    parser.add_argument("--profile", type=Path, action="append", default=[], help="Additional launch document in order")
    parser.add_argument("--previous", type=Path, required=True, help="Previous verified batch to retain and compare")
    parser.add_argument("--policy-dir", type=Path, required=True, help="Directory containing the quest policy TOMLs")
    parser.add_argument("--apk", type=Path, required=True, help="Matching local numeric reference")
    parser.add_argument("--schema", type=Path, required=True, help="Matching table declarations or - for stdin")
    parser.add_argument("--level", type=int, required=True, help="Level for the conditions-only projection")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory outside the CDN")
    args = parser.parse_args()
    try:
        root = resolve_scenario(ConfigFiles.load([args.maps, args.missions])).get("game_profession_cdn_root")
        if root is None:
            raise ValueError("Missing mounted profession resource catalog")
        result = prepare(root, args.output_dir, lambda directory: build_release(args, root, directory))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

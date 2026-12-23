"""Prepare one independently inspectable offline quest catalog for balance review."""

import argparse
import hashlib
import json
import sys
import tempfile
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

from audit_mission_targets import audit
from compile_quest_access import GatePolicy, admission_report, build_records
from quest_access_paths import analyze_paths
from quest_batch_evidence import collect_evidence
from quest_batch_report import read_package
from quest_client_action_plans import compile_client_action_plans
from quest_draft_review import write_review
from quest_repeat_policy import RepeatPolicy, build_repeat_records, summarize
from quest_speech_plans import compile_speech_plans
from quest_transition_plans import compile_transition_plans

from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.profession_starts import read_starts


def build_index(package, gates, review):
    """Join mission prices to source and loading evidence without double counting.

    A held speaker can have a validated rule and several independent facts. Only
    the loader decides whether this rule exists in the world. The nominal price
    describes one objective and is never an earned balance.

    Args:
        package: Checked post-load batch.
        gates: Fresh source admission analysis keyed by mission ID.
        review: Recompiled offline TOML sections.

    Returns:
        Mutually exclusive stages and independent evidence per mission.

    Raises:
        ValueError: Inputs disagree on their identity sets or enabled conditions.
    """
    if (
        review.get("mode") != "review_only"
        or package.goals.keys() != gates.keys()
        or package.active != package.selected
        or package.remaining != package.pending.keys()
        or package.active & package.remaining
        or package.active | package.remaining != package.goals.keys()
        or set(review.get("drafts", {})) != {str(k) for k, v in package.pending.items() if v["offer"] is not None}
    ):
        raise ValueError("Quest catalog scopes disagree")
    for key, access in package.plan.access.items():
        gate = gates.get(int(key))
        if not gate or gate["blocked"] or gate["access"] != access:
            raise ValueError(f"Stale enabled admission for {key}")
    facts = defaultdict(list)
    for name, items in sorted(review.items()):
        if name != "mode":
            for key in items:
                if int(key) not in package.remaining:
                    raise ValueError(f"Unexpected held evidence for {key}")
                facts[int(key)].append(name)
    stages = Counter()
    goals = defaultdict(Counter)
    missions = {}
    prepared = len(facts)
    for key, goal in sorted(package.goals.items()):
        sections = facts.get(key, [])
        stage = "loaded" if key in package.active else "draft" if "drafts" in sections else "unbound"
        stages[stage] += 1
        goals[goal.kind][stage] += 1
        missions[key] = dict(
            stage=stage,
            goal=goal.kind,
            pay=goal.pay,
            nominal=package.plan.payouts[goal.pay].model_dump(mode="json", exclude_none=True),
            facts=sections,
            reason=package.pending.get(key, {}).get("reason"),
            enabled_access=str(key) in package.plan.access,
            admission_blocks=gates[key]["blocked"],
        )
    return dict(
        mode="review_only",
        version=1,
        summary=dict(stages=stages, goals=dict(goals), prepared=prepared),
        missions=missions,
    )


def prepare(root, output, compile_all):
    """Publish a new complete review directory only after all compilers succeed.

    Args:
        root: Mounted resources that must stay read-only.
        output: New directory under an existing local parent.
        compile_all: Populate a temporary directory and return a review summary.

    Returns:
        Summary returned by the offline compiler.

    Raises:
        ValueError: Destination exists or points inside the resource tree.
    """
    if output.exists() or output.is_symlink() or output.resolve().is_relative_to(root.resolve()):
        raise ValueError("Use a new directory outside the CDN")
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        directory = Path(temp) / "review"
        directory.mkdir()
        result = compile_all(directory)
        directory.rename(output)
    return result


def compile_catalog(args, directory):
    """Resolve each offline evidence family against the same batch and mounted root.

    Args:
        args: Parsed operator inputs, independent of any running world.
        directory: Staging directory for one completed export.

    Returns:
        Numeric counts across comparable scopes. The path projection considers
        only entry conditions, not the feasibility of the underlying objectives.
    """
    root, apk = args.catalog_root, args.apk
    schema = sys.stdin.read() if args.schema == Path("-") else args.schema.read_text(encoding="utf-8-sig")
    package = read_package(args.package)
    gate_policy = GatePolicy.model_validate(read_profile_document(args.access_policy))
    repeat_policy = RepeatPolicy.model_validate(read_profile_document(args.repeat_policy))
    gates = build_records(apk, schema, root, set(package.goals), gate_policy)
    evidence = collect_evidence(package, root)
    review_path = directory / "review.toml"
    write_review(review_path, read_json_profile(args.baseline), package, evidence)
    index = build_index(package, gates, tomllib.loads(review_path.read_text(encoding="utf-8")))
    professions = read_starts(next((root / "UpdateResPackage/ResData").glob("*/Table/ProfessionConfig_Com_JD.txt")))
    prices = {k: v["nominal"] for k, v in index["missions"].items()}
    paths = analyze_paths(gates, prices, professions=sorted(professions), level=args.level)
    actions = compile_client_action_plans(root)
    repeats = build_repeat_records(apk, schema, root, package.plan, repeat_policy)
    speech = compile_speech_plans(root, apk, schema, {k for k in package.remaining if package.goals[k].kind == "speak"})
    moves = compile_transition_plans(
        root, apk, schema, {k for k, g in package.goals.items() if g.kind == "change_scene"}
    )
    targets = audit(apk, schema, root, args.baseline, args.package, check_ground=True)
    summary = index["summary"]
    summary.update(
        admissions=sum(not row["blocked"] for row in gates.values()),
        conditions_only=dict(level=args.level, **paths["summary"]),
        speakers=dict(
            plans=len(speech.plans),
            contacts=len(speech.confirmed_contacts()),
            ready_to_bind=sum(p.ready_to_bind for p in speech.plans),
        ),
        client_actions=dict(plans=len(actions.plans), source_complete=sum(p.source_complete for p in actions.plans)),
        destinations=len(moves.plans),
        repeats=summarize(repeats),
        targets=len(targets["missions"]),
    )
    files = {
        "admission-checks": admission_report(gates, package.plan.access),
        "paths": paths,
        "actions": actions.model_dump(mode="json"),
        "speakers": speech.model_dump(mode="json"),
        "transitions": moves.model_dump(mode="json"),
        "targets": targets,
        "repeats": repeats,
        "evidence": evidence,
    }
    for name, report in files.items():
        (directory / f"{name}.json").write_text(
            json.dumps(report, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
        )
    index["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.iterdir())}
    (directory / "catalog.json").write_text(
        json.dumps(index, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return summary


def main():
    """Run the full review locally without changing the source or release package."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="Audited batch directory")
    parser.add_argument("--baseline", type=Path, required=True, help="Original numeric baseline")
    parser.add_argument("--catalog-root", type=Path, required=True, help="Mounted resource directory")
    parser.add_argument("--apk", type=Path, required=True, help="Offline numeric reference")
    parser.add_argument("--schema", type=Path, required=True, help="Matching numeric declarations, or - for stdin")
    parser.add_argument("--access-policy", type=Path, required=True, help="Admission decisions for this batch")
    parser.add_argument("--repeat-policy", type=Path, required=True, help="Reviewed repeat families")
    parser.add_argument("--level", type=int, required=True, help="Fixed level for the conditions-only projection")
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for the review")
    args = parser.parse_args()
    try:
        summary = prepare(args.catalog_root, args.output_dir, lambda directory: compile_catalog(args, directory))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()

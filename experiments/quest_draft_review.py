"""Export pending action rules and independent facts for offline balance review."""

import tomlkit
from compile_quest_balance import compile_balance
from quest_batch_report import Package

from pwm.config.mission_rules import Rule


def objective_facts(objective):
    """Keep only resolved parameters, without assuming the role has met them.

    Args:
        objective: Numeric evidence for one held objective.

    Returns:
        One fact section and its values, or None without a verified binding.
    """
    level = objective.get("level")
    if level and not level["reason"]:
        return "levels", {k: v for k, v in level.items() if v is not None}
    letter = objective.get("letter")
    if letter and letter["reason"] is None:
        return "letters", {k: v for k, v in letter.items() if v is not None}
    rank = objective.get("cultivation")
    if rank and rank["status"] == "ready":
        return "ranks", {k: v for k, v in rank.items() if k not in {"status", "eligible_ranks"} and v is not None}
    travel = objective.get("destination")
    if travel and travel["destination_scene"]:
        return "destinations", {key: travel[key] for key in ("source", "destination_scene", "reason")}
    contact = objective.get("contact")
    if not contact or contact["movement"] != "grounded" or contact["script_required"]:
        return None
    if set(contact["reasons"]) - {"target_absent"}:
        return None
    if contact["ordinary_contact"] and contact["lone_report_speaker"]:
        return "speakers", {"source": "target_and_report", "npc": contact["target"], "scene": contact["scene"]}
    if contact["report_only_ordinary_contact"] and contact["report_only_lone_speaker"]:
        return "speakers", {"source": "report_only", "npc": contact["report_target"], "scene": contact["report_scene"]}
    return None


def trade_facts(record):
    """Return reviewed series facts in TOML form without assigning prices or choices."""
    if not record or record.get("reason") is not None or not record.get("steps"):
        return None
    values = {key: value for key, value in record.items() if value is not None and key != "steps"}
    values["steps"] = [{key: value for key, value in step.items() if value is not None} for step in record["steps"]]
    return values


def write_review(path, baseline, package: Package, evidence):
    """Recompile held offers and export their rules outside the game profile.

    Include the active subset in the consistency check to detect conflicts
    with released prices. Never publish an active rule or a loadable section.

    Args:
        path: New path for the review document.
        baseline: Original numeric reference report for the entire plan.
        package: Post-load package whose pending offers are being reviewed.
        evidence: Independent checks from the same package and mounted catalog.

    Raises:
        ValueError: Snapshots disagree or a proposed rule fails validation.
        OSError: The path exists or the document could not be written.
    """
    if (
        package.selected != package.active
        or package.remaining != package.pending.keys()
        or evidence.keys() != package.remaining
    ):
        raise ValueError("Quest review requires matching pending and post-load sets")
    offers = {}
    sections = {
        name: {} for name in ("drafts", "levels", "ranks", "speakers", "destinations", "letters", "areas", "trades")
    }
    for key in sorted(package.remaining):
        record, pending = evidence[key], package.pending[key]
        objective = record["objective"]
        if (
            key != record["mission_id"]
            or package.goals[key].kind != pending["goal"]
            or objective["kind"] != pending["goal"]
            or objective["offer"] != pending["offer"]
        ):
            raise ValueError(f"Inconsistent review evidence for mission {key}")
        if trade := trade_facts(objective.get("trade")):
            sections["trades"][str(trade["root_mission_id"])] = trade
        if pending["offer"] is not None:
            offers[str(key)] = pending["offer"]
        if fact := objective_facts(objective):
            name, values = fact
            sections[name][str(key)] = values
        steps = [
            {
                "step": action["step"],
                "logic_ids": action["logic_ids"],
                "radii": [slot["radius"] for slot in action["slots"]],
                "seconds": [slot["seconds"] for slot in action["slots"]],
            }
            for action in record["entry"].get("actions", ())
            if action["known_area_action"]
        ]
        if steps:
            sections["areas"][str(key)] = {"steps": steps}

    plan = package.plan.model_dump(exclude_unset=True)
    plan["offers"].update(offers)
    draft = compile_balance(baseline, plan)
    for rule in draft["rules"]:
        key = rule["mission_id"]
        if str(key) not in offers:
            continue
        goal = package.goals[key]
        entry = evidence[key]["entry"]
        sections["drafts"][str(key)] = {
            "goal": goal.kind,
            "reason": package.pending[key]["reason"],
            "source": entry["kind"],
            "parents": entry["parents"],
            "pay": goal.pay,
            "rule": Rule.model_validate(rule).model_dump(mode="json", exclude_none=True, exclude_unset=True),
            "reward": package.plan.payouts[goal.pay].model_dump(mode="json", exclude_none=True),
        }
    document = tomlkit.document()
    document.add(tomlkit.comment("Offline review only. Pending rules have no runtime admission or earned reward."))
    document.add(tomlkit.comment("Other sections are independent facts and can overlap drafts. See the JSON checks."))
    document.add(
        tomlkit.comment("Trades are contact-chain evidence only: price, variant, runtime and route remain unresolved.")
    )
    document["mode"] = "review_only"
    for name, items in sections.items():
        if items:
            document[name] = items
    text = document.as_string()
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(text)

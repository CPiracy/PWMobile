"""Group dormant level milestones into verified, non-playable replay batches."""

from quest_batch_report import read_package

from pwm.config.base import read_profile_document
from pwm.config.mission_catalog import read_mission_server_rows
from pwm.config.mission_levels import raw_level, read_personal_level_sources


def checked_step(package, key, source, row, reserve):
    """Match one inactive offer with its fresh threshold, predecessor and reserved price.

    Args:
        package: Saved, independently checked quest package.
        key: Pending milestone ID.
        source: Mounted threshold evidence or a rejection record.
        row: Mounted mission reward references.
        reserve: Prices keyed by the original numeric bonus reference.

    Returns:
        Minimal numeric objective and price for an isolated test.

    Raises:
        ValueError: Admission, price, level or identity cannot be established.
    """
    error = f"Unverified level replay for mission {key}"
    if not source or source.get("reason") is not None or not row:
        raise ValueError(error)
    goal = package.goals[key]
    draft = package.pending[key]
    parent = source["parent"]
    fields = {"personal_level_report": True, "automatic_from": [{"mission_id": parent, "column": "NextMisID0"}]}
    dependency = dict(source="automatic", parents=[parent], fields=fields, blocked=None, automatic_sibling=None)
    payout = package.plan.payouts[goal.pay].model_dump(exclude_none=True)
    bonus = row.get("BonusID")
    if (
        key not in package.remaining
        or parent not in package.remaining
        or parent not in package.pending
        or str(key) in package.plan.access
        or goal.kind != "reach_level"
        or draft["goal"] != goal.kind
        or draft["offer"] != fields
        or draft["dependency"] != dependency
        or (goal.stage, goal.level) != (source["stage"], source["level"])
        or source["raw_level"] != raw_level(goal.stage, goal.level)
        or set(payout) != {"experience", "silver"}
        or payout["experience"] != 0
        or not isinstance(bonus, str)
        or not bonus.isdecimal()
        or int(bonus) <= 0
        or reserve.get(bonus) != payout
    ):
        raise ValueError(error)
    return dict(mission_id=key, parent=parent, raw_level=source["raw_level"], silver=payout["silver"])


def level_runs(package, sources, rows, reserve):
    """Order whole linear runs behind their unresolved external prerequisites.

    Args:
        package: Saved quest package with an outstanding worklist.
        sources: Current threshold evidence by mission ID.
        rows: Fresh server mission references by ID.
        reserve: Already prepared rewards for inactive missions.

    Returns:
        Disjoint, strictly increasing runs in external predecessor order.

    Raises:
        ValueError: Evidence changed or a run is ambiguous, cyclic or non-increasing.
    """
    next_step = {}
    selected = set()
    for key, draft in package.pending.items():
        if draft["reason"] != "pending_parent" or draft["goal"] != "reach_level":
            continue
        if draft["dependency"]["source"] != "automatic" and not (draft["offer"] or {}).get("personal_level_report"):
            continue
        step = checked_step(package, key, sources.get(key), rows.get(key), reserve)
        parent = step["parent"]
        if parent in next_step:
            raise ValueError(f"Competing level rewards after mission {parent}")
        next_step[parent] = step
        selected.add(key)

    chains = []
    for key in sorted(next_step.keys() - selected):
        series = []
        while key in next_step:
            step = next_step.pop(key)
            if series and series[-1]["raw_level"] >= step["raw_level"]:
                raise ValueError(f"Non-increasing threshold after mission {key}")
            series.append(step)
            key = step["mission_id"]
        chains.append(series)
    if next_step:
        raise ValueError(f"Cyclic level reports at mission {min(next_step)}")
    return chains


def prepare_levels(directory, root):
    """Reload numeric evidence for dormant personal reports without modifying the package.

    Args:
        directory: Generated author package.
        root: Mounted numeric tables.

    Returns:
        Checked runs, the number of pending level objectives and the remaining IDs.

    Raises:
        ValueError: Saved or mounted evidence is inconsistent.
    """
    package = read_package(directory)
    pending = {key for key, row in package.pending.items() if row["goal"] == "reach_level"}
    reserve = read_profile_document(directory / "reserve-rewards.toml")["rewards"]
    chains = level_runs(package, read_personal_level_sources(root, pending), read_mission_server_rows(root), reserve)
    return chains, len(pending), len(package.remaining)

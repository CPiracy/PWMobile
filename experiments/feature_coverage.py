"""Summarize support for player actions listed in the Global research ledger."""

import argparse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
LEDGER = "research/feature-coverage.md"
LEVELS = ("Открыто", "Стенд", "Global", "Сверено")
TARGETS = ("Учтено", "Уточнить")
COLUMNS = ("ID", "Группа", "Действие", "Цель", "Уровень", "Что подтверждено и где ограничение")


@dataclass(frozen=True)
class Action:
    """Track a single player action across Git revisions of the ledger."""

    group: str
    title: str
    target: str
    level: str


def parse_ledger(text, *, release=None):
    """Load action rows and reject ambiguous or incomplete entries.

    Stable IDs distinguish a change in support from a newly listed action.
    Descriptions and evidence can change without altering the counts.

    Args:
        text: Markdown ledger containing action tables.
        release: Optional target release to select after validating the full ledger.

    Returns:
        A dictionary mapping stable IDs to actions.

    Raises:
        ValueError: A row has an invalid ID, duplicate ID, or unsupported status.
    """
    actions = {}
    in_actions = False
    for number, line in enumerate(text.splitlines(), 1):
        if not line.startswith("|"):
            in_actions = False
            continue
        columns = tuple(field.strip() for field in re.split(r"(?<!\\)\|", line)[1:-1])
        if columns == COLUMNS:
            in_actions = True
            continue
        if not in_actions or (columns and all(re.fullmatch(r":?-{3,}:?", field) for field in columns)):
            continue
        if not line.endswith("|") or len(columns) != len(COLUMNS):
            raise ValueError(f"{LEDGER}:{number}: expected {len(COLUMNS)} columns")
        key, group, title, target, level, evidence = columns
        key, group = key.strip("`"), group.strip("`")
        if (not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", key) or key in actions
                or not re.fullmatch(r"PW-[A-Z]+(?:-[A-Z]+)*", group)
                or not title or target not in TARGETS or level not in LEVELS or not evidence):
            raise ValueError(f"{LEDGER}:{number}: invalid or duplicate action {key}")
        if level != LEVELS[0] and "](" not in evidence:
            raise ValueError(f"{LEDGER}:{number}: action {key} has no evidence link")
        actions[key] = Action(group, title, target, level)
    if not actions:
        raise ValueError(f"{LEDGER}: no player actions")
    if release is None:
        return actions
    if release not in ("v0.1", "v0.2"):
        raise ValueError(f"Unknown release {release}")
    selected = {}
    for key, action in actions.items():
        voice = key.startswith("chat-voice-") or key == "chat-speech-to-text"
        if release == ("v0.2" if voice else "v0.1"):
            selected[key] = action
    return selected


def count_support(actions):
    """Count each action once on the target scope or the candidate list.

    Args:
        actions: Parsed ledger keyed by stable action ID.

    Returns:
        Target actions by group and level, and candidates by group.
    """
    levels, candidates = Counter(), Counter()
    for action in actions.values():
        if action.target == TARGETS[0]:
            levels[action.group, action.level] += 1
        else:
            candidates[action.group] += 1
    return levels, candidates


def compare_actions(before, after):
    """Describe support changes on shared target IDs and changes to the scope.

    Args:
        before: Ledger at the baseline revision.
        after: Working-tree ledger.

    Returns:
        Lines describing additions, exclusions and support changes.
    """
    changes = []
    for key in sorted(before.keys() | after.keys()):
        previous, current = before.get(key), after.get(key)
        if previous is None:
            changes.append(f"- `{key}` добавлено в реестр ({current.target}, {current.level}).")
        elif current is None:
            changes.append(f"- `{key}` исключено из реестра ({previous.target}, {previous.level}).")
        else:
            if previous.target != current.target:
                changes.append(f"- `{key}` изменение цели — {previous.target} → {current.target}.")
            if previous.level != current.level:
                scope = " (применимость уточняется)" if current.target == TARGETS[1] else ""
                changes.append(f"- `{key}` — {previous.level} → {current.level}{scope}.")
    return changes


def print_summary(actions):
    """Print cumulative support and exclusive levels for each group.

    Args:
        actions: Parsed ledger keyed by stable action ID.
    """
    levels, candidates = count_support(actions)
    totals = [sum(count for (_, level), count in levels.items() if level == name) for name in LEVELS]
    target = sum(totals)
    print(f"Поддержано {sum(totals[1:])} из {target} учтённых действий.")
    print(f"Проверено в Global {sum(totals[2:])} из {target}. Сверено с оригиналом {totals[3]} из {target}.")
    print(f"Открыто {totals[0]}. Требуют уточнения применимости {sum(candidates.values())}.\n")
    print("| Группа | Учтено | Открыто | Стенд | Global | Сверено | Уточнить |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for group in sorted({action.group for action in actions.values()}):
        counts = [levels[group, level] for level in LEVELS]
        formatted = " | ".join(map(str, counts))
        print(f"| `{group}` | {sum(counts)} | {formatted} | {candidates[group]} |")


def main():
    """Report the current ledger and optionally compare it with a Git revision."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", metavar="REF", help="Compare support levels with a Git revision")
    parser.add_argument("--release", choices=("v0.1", "v0.2"), help="Limit both snapshots to a release")
    args = parser.parse_args()
    try:
        current = parse_ledger((ROOT / LEDGER).read_text(encoding="utf-8"), release=args.release)
        changes = None
        if args.base is not None:
            result = subprocess.run(
                ["git", "-C", str(ROOT), "show", "--end-of-options", f"{args.base}:{LEDGER}"],
                capture_output=True, encoding="utf-8", check=True,
            )
            changes = compare_actions(parse_ledger(result.stdout, release=args.release), current)
    except subprocess.CalledProcessError:
        parser.exit(1, f"Could not read {LEDGER} at {args.base}.\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print_summary(current)
    if changes is not None:
        print("\nИзменения относительно выбранного снимка\n")
        print("\n".join(changes) if changes else "Объём цели и уровни поддержки совпадают.")


if __name__ == "__main__":
    main()

"""Replay validated level-report chains in fresh, synthetic transactional worlds."""

import argparse
import json
import struct
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from quest_level_batches import prepare_levels

from pwm.api.local_world import LocalWorldServer
from pwm.db import missions as mission_store
from pwm.db.wallet import wallet_balance
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_shop import SILVER_COIN
from pwm.game.navigation import PoleGrid

ACCOUNT = "level-trial"
SPAWN = (0.25, 4.0, 0.25)
STARTING_STATS = {"1:0": {"max_hp": 100, "max_mp": 50, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}


class TrialBlocked(RuntimeError):
    """The chain could not continue using the actual server operations."""


def require(condition, reason):
    """Require an observed trial invariant.

    Args:
        condition: Result of the actual game or persistence check.
        reason: Diagnostic reason if the invariant does not hold.

    Raises:
        TrialBlocked: The required condition did not hold.
    """
    if not condition:
        raise TrialBlocked(reason)


@contextmanager
def serve(path, chain):
    """Open a synthetic world with an ordinary control report and level goals.

    Args:
        path: SQLite file for the isolated character.
        chain: Ordered validated level milestones.

    Yields:
        Running game server bound to the isolated world.
    """
    header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 10.0, 6, 1)
    cells = struct.pack("<IBBHH", 0, 1, 0, 400, 350) * 6
    scene = Scene(
        41,
        SPAWN,
        ground=PoleGrid(header + cells),
        require_ground_contact=True,
        npcs=(SceneNpc(6002, 602, SPAWN, 1, 0),),
    )
    quests = [
        dict(
            scene_class=scene.class_id,
            mission_id=chain[0]["parent"],
            npc={"data_id": 602, "position": list(SPAWN), "radius": 0.2},
            action={"complete_on_accept": True},
            auto_accept_next=chain[0]["mission_id"],
        )
    ]
    for index, step in enumerate(chain):
        profile = dict(
            scene_class=scene.class_id,
            mission_id=step["mission_id"],
            prerequisite_id=step["parent"],
            npc=None,
            action={"reach_level": step["raw_level"]},
            personal_level_report=True,
            silver=step["silver"],
            can_abandon=False,
        )
        if index + 1 < len(chain):
            profile["auto_accept_next"] = chain[index + 1]["mission_id"]
        quests.append(profile)
    maximum = max(2, *(step["raw_level"] for step in chain))
    progression = {
        "automatic": {
            "max_auto_level": maximum,
            "server_level": maximum,
            "levels": {
                str(level): {"exp_required": 1, "stat_increases_by_profession": {"1": {}}}
                for level in range(1, maximum)
            },
        }
    }
    with LocalWorldServer(path, port=0, accounts={ACCOUNT: "x" * 32}) as world:
        with GlobalGameServer(
            world,
            port=0,
            scene=scene,
            send_mask=b"synthetic",
            quest=quests,
            progression=progression,
            starting_stats=STARTING_STATS,
            mail=[],
        ) as game:
            yield game


@contextmanager
def attach(game, role_id):
    """Attach an acknowledged neutral connection to the saved synthetic character.

    Args:
        game: Active isolated game server.
        role_id: ID of the persisted character.

    Yields:
        Handler registered for personal report validation.
    """
    saved = game.role(ACCOUNT, role_id)
    handler = object.__new__(GameHandler)
    handler.server = game
    handler.scene = game.scenes[saved["scene_class"]]
    handler.account, handler.role_id = game.world.accounts[ACCOUNT], role_id
    handler.request = object()
    handler.account.game_socket = handler.request
    handler.account.token = handler.token = "synthetic-level"
    handler.account.deadline = float("inf")
    handler.position = tuple(saved[axis] for axis in "xyz")
    handler.scene_acknowledged = True
    handler.role_selection_pending = False
    handler.practice_aircraft = handler.airbus_ride = handler.copy_mount = handler.jump_attempt = None
    handler.publish_experience = Mock()
    handler.publish_completed_mission = Mock()
    handler.reply = Mock()
    game.connections.add(handler)
    try:
        yield handler
    finally:
        game.connections.remove(handler)


def snapshot(game, role_id, mission_id):
    """Read persisted progression, stage and wallet state.

    Args:
        game: Active isolated game server.
        role_id: Synthetic character ID.
        mission_id: Mission to inspect.

    Returns:
        Tuple of level, mission stage, silver balance and residual experience.
    """
    role = game.role(ACCOUNT, role_id)
    with game.world.transaction() as database:
        return (
            role["level"],
            mission_store.mission_stage(database, role_id, mission_id),
            wallet_balance(database, role_id, SILVER_COIN, game.wallet_defaults[SILVER_COIN]),
            role["experience"],
        )


def replay_step(game, role_id, handler, step):
    """Verify early refusal, earned progression, explicit turn-in and duplicate refusal.

    Args:
        game: Active isolated game server.
        role_id: Synthetic character ID.
        handler: Current acknowledged connection.
        step: The validated milestone definition.

    Returns:
        JSON-compatible result for the successfully verified milestone.

    Raises:
        TrialBlocked: A required level, reward or mission condition was not met.
    """
    mission_id, threshold = step["mission_id"], step["raw_level"]
    quest = game.missions[mission_id]
    level, stage, silver, experience = snapshot(game, role_id, mission_id)
    require(stage == mission_store.ACCEPTED, "missing_automatic_accept")
    early_refused = None
    if level < threshold:
        if threshold - level > 1:
            require(game.grant_experience(ACCOUNT, role_id, threshold - level - 1), "experience_refused")
        handler.sync_missions()
        require(
            snapshot(game, role_id, mission_id) == (threshold - 1, stage, silver, experience), "pre_threshold_state"
        )
        require(
            game.change_mission(ACCOUNT, role_id, quest, commit=True, reading_handler=handler) is None,
            "early_claim_succeeded",
        )
        require(
            snapshot(game, role_id, mission_id) == (threshold - 1, stage, silver, experience),
            "early_claim_changed_state",
        )
        early_refused = True
        require(game.grant_experience(ACCOUNT, role_id, 1), "experience_refused")
    level = max(level, threshold)
    handler.sync_missions()
    require(
        snapshot(game, role_id, mission_id) == (level, mission_store.COMPLETED, silver, experience),
        "progression_changed_reward",
    )
    require(game.change_mission(ACCOUNT, role_id, quest, commit=True, reading_handler=handler), "claim_refused")
    expected = (level, mission_store.TURNED_IN, silver + step["silver"], experience)
    require(snapshot(game, role_id, mission_id) == expected, "claim_state_or_reward_mismatch")
    require(
        game.change_mission(ACCOUNT, role_id, quest, commit=True, reading_handler=handler) is None,
        "duplicate_claim_succeeded",
    )
    require(snapshot(game, role_id, mission_id) == expected, "duplicate_claim_changed_state")
    return {
        "mission_id": mission_id,
        "raw_level": threshold,
        "level": level,
        "experience": experience,
        "silver": step["silver"],
        "early_refused": early_refused,
        "early_reason": None if early_refused else "threshold_already_attained",
        "repeat_refused": True,
    }


def replay_chain(chain, path):
    """Run one ordered line and reopen its database after the first milestone.

    Args:
        chain: Validated ordered level milestones.
        path: New SQLite path dedicated to this line.

    Returns:
        JSON-compatible line report containing only verified milestones.

    Raises:
        FileExistsError: The supplied database already exists.
    """
    if path.exists():
        raise FileExistsError(path)
    parent_id, first_id = chain[0]["parent"], chain[0]["mission_id"]
    result = {
        "control_parent_id": parent_id,
        "control_parent_is_synthetic": True,
        "restarted": False,
        "status": "blocked",
        "silver": 0,
        "steps": [],
    }
    try:
        with serve(path, chain) as game:
            role_id = game.create_role(ACCOUNT, "Milestone", {2: 0, 3: 1}, [])["id"]
            with attach(game, role_id) as handler:
                before = snapshot(game, role_id, first_id)
                require(before[0] == 1 and before[1] is None and before[3] == 0, "initial_state")
                require(
                    game.change_mission(ACCOUNT, role_id, game.missions[first_id], commit=True, reading_handler=handler)
                    is None,
                    "claim_before_parent",
                )
                require(snapshot(game, role_id, first_id) == before, "premature_claim_changed_state")
                require(game.change_mission(ACCOUNT, role_id, game.missions[parent_id], commit=False), "control_accept")
                require(game.change_mission(ACCOUNT, role_id, game.missions[parent_id], commit=True), "control_report")
                require(
                    snapshot(game, role_id, first_id) == (1, mission_store.ACCEPTED, before[2], 0), "control_reward"
                )
                first = replay_step(game, role_id, handler, chain[0])
                persisted = snapshot(game, role_id, first_id)
        with serve(path, chain) as game:
            with attach(game, role_id) as handler:
                require(snapshot(game, role_id, first_id) == persisted, "restart_state_mismatch")
                require(
                    game.change_mission(ACCOUNT, role_id, game.missions[first_id], commit=True, reading_handler=handler)
                    is None,
                    "restart_duplicate_claim_succeeded",
                )
                require(snapshot(game, role_id, first_id) == persisted, "restart_duplicate_changed_state")
                result["restarted"] = True
                result["steps"].append(first)
                for step in chain[1:]:
                    result["steps"].append(replay_step(game, role_id, handler, step))
                result["silver"] = snapshot(game, role_id, chain[-1]["mission_id"])[2] - before[2]
                require(result["silver"] == sum(step["silver"] for step in result["steps"]), "total_reward_mismatch")
                result["status"] = "completed"
    except TrialBlocked as error:
        result["reason"] = str(error)
    result["verified_silver"] = sum(step["silver"] for step in result["steps"])
    result["early_refusals"] = sum(step["early_refused"] is True for step in result["steps"])
    result["repeat_refusals"] = sum(step["repeat_refused"] for step in result["steps"])
    result["before_parent_refused"] = bool(result["steps"])
    return result


def replay_levels(chains, directory):
    """Replay validated level-report lines using independent synthetic SQLite worlds.

    Args:
        chains: Nonempty ordered lists of validated milestone definitions.
        directory: Directory for independent new SQLite databases.

    Returns:
        JSON-compatible coverage and per-line progress report. The synthetic
        control prerequisites are excluded from verified mission IDs.

    Raises:
        FileExistsError: A database already occupies a planned trial path.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = [directory / f"level-{index + 1}.db" for index in range(len(chains))]
    if any(path.exists() for path in paths):
        raise FileExistsError("Level replay requires new databases")
    results = [replay_chain(chain, path) for chain, path in zip(chains, paths, strict=True)]
    return {
        "level_method": "server_grant_experience_one_xp_per_level",
        "verified_ids": [step["mission_id"] for line in results for step in line["steps"]],
        "chains": results,
    }


def main(argv=None):
    """Run isolated level mechanics without changing the saved quest package.

    Args:
        argv: Optional arguments overriding the process command line.

    Returns:
        Zero for a nonempty verified batch, one for an empty or incomplete run.

    Raises:
        ValueError: Mounted evidence and the package disagree.
        FileExistsError: The output path is already occupied.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path, help="Generated quest package")
    parser.add_argument("--root", required=True, type=Path, help="Mounted numeric catalog")
    parser.add_argument("--output", required=True, type=Path, help="New JSON report path")
    args = parser.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(args.output)
    runs, pending, remaining = prepare_levels(args.package, args.root)
    expected = [step["mission_id"] for chain in runs for step in chain]
    with TemporaryDirectory(prefix="level-runs-") as work:
        result = replay_levels(runs, work)
    missing = [line["control_parent_id"] for line in result["chains"] if line["status"] != "completed"]
    result.update(
        scope="isolated_level_mechanics",
        pending_level_goals=pending,
        remaining_world_missions=remaining,
        blocked_runs=missing,
    )
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2, sort_keys=True, allow_nan=False)
        file.write("\n")
    print(
        json.dumps(
            {"scope": result["scope"], "runs": len(runs), "verified": len(result["verified_ids"]), "blocked": missing}
        )
    )
    return int(not runs or bool(missing) or result["verified_ids"] != expected)


if __name__ == "__main__":
    raise SystemExit(main())

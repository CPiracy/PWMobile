"""Verify isolated progression replays without accepting a real external prerequisite."""

import json

import pytest
import quest_level_replay as replay
from quest_level_replay import replay_levels


def test_replay_levels(tmp_path):
    """Exercise separate persisted lines, high levels, repeats and explicit threshold checks.

    Args:
        tmp_path: Isolated directory for the synthetic SQLite worlds.
    """
    chains = [
        [
            {"mission_id": 101, "parent": 100, "raw_level": 2, "silver": 7},
            {"mission_id": 102, "parent": 101, "raw_level": 4, "silver": 11},
            {"mission_id": 103, "parent": 102, "raw_level": 799, "silver": 13},
        ],
        [
            {"mission_id": 201, "parent": 200, "raw_level": 3, "silver": 17},
            {"mission_id": 202, "parent": 201, "raw_level": 3, "silver": 19},
        ],
    ]
    result = replay_levels(chains, tmp_path)
    assert json.loads(json.dumps(result)) == result
    assert result["level_method"] == "server_grant_experience_one_xp_per_level"
    assert result["verified_ids"] == [101, 102, 103, 201, 202]
    first, second = result["chains"]
    assert all(line["restarted"] and line["status"] == "completed" for line in (first, second))
    assert first["control_parent_id"] == 100 and second["control_parent_id"] == 200
    assert first["silver"] == 31 and second["silver"] == 36
    assert [step["level"] for step in first["steps"]] == [2, 4, 799]
    assert all(step["experience"] == 0 for line in (first, second) for step in line["steps"])
    assert all(step["early_refused"] and step["repeat_refused"] for step in first["steps"])
    assert second["steps"][0]["early_refused"] is True
    assert second["steps"][1]["early_refused"] is None
    assert second["steps"][1]["repeat_refused"] is True
    assert len(list(tmp_path.glob("*.db"))) == 2


@pytest.mark.parametrize("scenario", ["valid", "empty", "receipt_failure"])
def test_study_cli_reports_partial_results_without_promoting_milestones(tmp_path, monkeypatch, scenario, capsys):
    """Keep the original pending count and flag empty or failed replays.

    Args:
        tmp_path: Isolated report location.
        monkeypatch: Provide approved numeric evidence and an optional failed step.
        scenario: Happy path, no eligible runs, or one incomplete checkpoint.
        capsys: Capture the scope of the CLI summary.
    """
    report = tmp_path / "levels.json"
    args = ["--package", "batch", "--root", "catalog", "--output", str(report)]
    chain = [{"mission_id": 81, "parent": 80, "raw_level": 5, "silver": 11}]
    runs = [] if scenario == "empty" else [chain]
    monkeypatch.setattr(replay, "prepare_levels", lambda *_: (runs, 5, 17))
    if scenario == "receipt_failure":

        def fail_claim(*_):
            """Model a rejected persisted payout.

            Args:
                *_: Ordinary step inputs.

            Raises:
                TrialBlocked: Always, in place of a saved receipt.
            """
            raise replay.TrialBlocked("claim_refused")

        monkeypatch.setattr(replay, "replay_step", fail_claim)
    assert replay.main(args) == (0 if scenario == "valid" else 1)
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["scope"] == "isolated_level_mechanics"
    saved = report.read_bytes()
    result = json.loads(saved)
    assert result["scope"] == "isolated_level_mechanics"
    assert result["pending_level_goals"] == 5 and result["remaining_world_missions"] == 17
    assert result["verified_ids"] == ([81] if scenario == "valid" else [])
    assert 80 not in result["verified_ids"]
    if scenario == "receipt_failure":
        assert result["chains"][0]["reason"] == "claim_refused"
    with pytest.raises(FileExistsError):
        replay.main(args)
    assert report.read_bytes() == saved and list(tmp_path.iterdir()) == [report]


@pytest.mark.parametrize(
    "claim_succeeded,reason",
    [(True, "claim_state_or_reward_mismatch"), (False, "duplicate_claim_changed_state")],
)
def test_replay_rejects_unexpected_experience_at_level_limit(tmp_path, monkeypatch, claim_succeeded, reason):
    """Detect surplus experience even when the milestone cannot raise the level.

    Args:
        tmp_path: Isolated replay database directory.
        monkeypatch: Replace the server method for this test only.
        claim_succeeded: Inject the award on the first or the repeated claim.
        reason: Failure expected at the corresponding checkpoint.
    """
    original = replay.GlobalGameServer.change_mission

    def grant_unexpected_experience(game, account_id, role_id, quest, **kwargs):
        """Inject an erroneous experience award after the targeted claim attempt.

        Args:
            game: Server handling the claim.
            account_id: Quest owner's account.
            role_id: Character claiming the reward.
            quest: Active milestone.
            **kwargs: Options forwarded to the real handler.

        Returns:
            The unmodified claim result.
        """
        result = original(game, account_id, role_id, quest, **kwargs)
        if quest.mission_id == 81 and game.role(account_id, role_id)["level"] == 2 and bool(result) == claim_succeeded:
            assert game.grant_experience(account_id, role_id, 1)
        return result

    monkeypatch.setattr(replay.GlobalGameServer, "change_mission", grant_unexpected_experience)
    chain = [{"mission_id": 81, "parent": 80, "raw_level": 2, "silver": 11}]
    result = replay_levels([chain], tmp_path)
    assert result["verified_ids"] == []
    assert result["chains"][0]["status"] == "blocked"
    assert result["chains"][0]["reason"] == reason


def test_preexisting_later_path_refuses_entire_replay(tmp_path):
    """Keep both earlier and later reports untouched if a path is occupied.

    Args:
        tmp_path: Isolated directory with one occupied name.
    """
    path = tmp_path / "level-2.db"
    path.write_bytes(b"earlier")
    chains = [[{"mission_id": k, "parent": k - 1, "raw_level": 2, "silver": 5}] for k in (21, 31)]
    with pytest.raises(FileExistsError):
        replay_levels(chains, tmp_path)
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == b"earlier"

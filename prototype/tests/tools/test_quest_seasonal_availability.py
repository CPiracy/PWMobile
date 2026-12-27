"""Check exact and partial calendar evidence for mounted seasonal offers."""

import json

import pytest
from quest_profile_balance import read_saved_states, route_classification, target_histories

from pwm.config.profile_fields import Window
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionProfile
from pwm.game.global_world_time import DAY_SECONDS

OFFSET = 4 * 3600
START = 100 * DAY_SECONDS + 8 * 3600
END = 103 * DAY_SECONDS + 6 * 3600


@pytest.fixture
def history():
    """Mount a seasonal daily, its successor and an unrelated ordinary quest."""
    seasonal = MissionProfile(
        11,
        171,
        None,
        None,
        None,
        2,
        None,
        repeat_daily=True,
        offer_window=Window(starts_at=START, ends_at=END),
    )
    quests = {
        171: seasonal,
        172: MissionProfile(11, 172, None, None, None, 2, 171),
        173: MissionProfile(11, 173, None, None, None, 2, None),
    }
    models = {"4:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    mounted = Scene(11, (0.25, 2.5, 0.25)), {"world_day_offset": OFFSET}

    def report(snapshot=None, target=171):
        """Read a single row from the mounted analysis of this saved role."""
        states = None if snapshot is None else {"4:0": snapshot}
        return target_histories(
            quests,
            models,
            [target],
            saved_states=states,
            mounted=mounted,
        )["models"]["4:0"][target]

    return report


@pytest.mark.parametrize(
    "now,kind,day",
    [
        (START - 1, "not_open_yet", 100),
        (START, "open", 100),
        (END - 1, "open", 103),
        (END, "closed", 103),
    ],
)
def test_season_uses_inclusive_open_and_exclusive_close(history, now, kind, day):
    """Match the native endpoint rules and derive today's quota from the timestamp."""
    row = history({"stages": {}, "world_time": now})
    assert row["offer"]["kind"] == kind
    assert row["offer"]["starts_at"] == START and row["offer"]["ends_at"] == END
    if kind == "open":
        assert row["turn_ins"] == [171]
        assert row["daily"]["world_day"] == day
    else:
        assert row["reason"] == "offer_" + kind


@pytest.mark.parametrize(
    "day,kind",
    [
        (99, "not_open_yet"),
        (100, "time_unverified"),
        (101, "open"),
        (103, "time_unverified"),
        (104, "closed"),
    ],
)
def test_world_day_only_exposes_uncertainty_when_it_crosses_an_offer_edge(history, day, kind):
    """Use a whole day as evidence where every second has the same result."""
    row = history({"stages": {}, "world_day": day})
    assert row["offer"]["kind"] == kind
    if kind != "open":
        assert row["reason"] == "offer_" + kind


@pytest.mark.parametrize("stage", [ACCEPTED, COMPLETED])
def test_seasonal_attempt_outlives_the_offer(history, stage):
    """Allow a real saved acceptance or completion to reach its payout after close."""
    row = history({"stages": {171: stage}, "world_time": END + DAY_SECONDS})
    assert row["offer"]["kind"] == row["daily"]["kind"] == "resume"
    assert row["turn_ins"] == [171]


def test_expired_paid_seasonal_target_cannot_reopen_or_fund_a_missing_parent(history):
    """Keep the original payout available to dependents without granting another attempt."""
    expired = END + DAY_SECONDS
    paid = {"stages": {171: TURNED_IN}, "world_time": expired, "daily_payout_days": {171: 103}}
    assert history(paid)["reason"] == "offer_closed"
    assert history(paid, 172)["turn_ins"] == [172]
    unresolved = history({"stages": {}, "world_time": expired}, 172)
    assert unresolved["unavailable_predecessors"] == {171: "offer_closed"}
    assert "turn_ins" not in unresolved


def test_fresh_projection_distinguishes_unknown_window_from_ordinary_offer(history):
    """Preserve the structural path without classifying an undated opening as witnessed."""
    row = history()
    assert row["turn_ins"] == [171]
    assert row["offer"]["kind"] == "time_unverified"
    assert route_classification(row) == "offer_time_unverified"
    dependent = history(target=172)
    assert dependent["turn_ins"] == [171, 172]
    assert route_classification(dependent) == "offer_time_unverified"
    assert route_classification(history(target=173)) == "admission_witness"


def test_snapshot_clock_respects_mounted_reset(history):
    """Use the prior world day just before reset and reject a conflicting explicit day."""
    timestamp = 104 * DAY_SECONDS + OFFSET - 1
    row = history({"stages": {}, "world_time": timestamp}, 173)
    assert row["turn_ins"] == [173]
    with pytest.raises(ValueError, match="world_time and world_day disagree"):
        history({"stages": {}, "world_time": timestamp, "world_day": 104}, 173)


@pytest.mark.parametrize("timestamp", [-1, True, 1.5])
def test_invalid_saved_world_time_is_rejected(tmp_path, timestamp):
    """Require nonnegative Unix seconds in saved scene and quota reports."""
    path = tmp_path / "saved.json"
    path.write_text(json.dumps({"4:0": {"stages": {}, "world_time": timestamp}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid saved role 4:0"):
        read_saved_states(path)


def test_known_daily_payout_remains_decisive_on_an_unknown_season_edge(history):
    """Report a known same-day refusal even if the exact closing second is unavailable."""
    row = history({"stages": {171: TURNED_IN}, "world_day": 103, "daily_payout_days": {171: 103}})
    assert row["reason"] == "daily_used"
    assert row["offer"]["kind"] == "time_unverified"

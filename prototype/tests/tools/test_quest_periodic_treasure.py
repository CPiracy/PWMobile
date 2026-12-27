"""Check shared treasure hunt quotas against the mounted campaign rules."""

import pytest
from quest_profile_balance import target_histories

from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_game import Scene
from pwm.game.global_missions import MissionProfile


@pytest.fixture
def two_mounted_maps():
    """Place two hunt variants on distinct maps in the common server quota."""
    quests = {key: MissionProfile(11, key, None, None, None, 2, None, repeat_daily=True) for key in (3502, 3503, 5261)}
    models = {"4:0": {"quest_xp_bound": {"level": 1}, "experience_thresholds": {1: 0}}}
    mounted = Scene(11, (0.25, 2.5, 0.25)), {"treasure_hunts": {3502: 25603, 3503: 25602}}
    return quests, models, mounted


@pytest.mark.parametrize(
    "stage,paid,day,kind",
    [
        (ACCEPTED, None, 100, "pool_active"),
        (COMPLETED, None, 101, "pool_active"),
        (ACCEPTED, None, None, "pool_active"),
        (TURNED_IN, 100, 99, "pool_paid"),
        (TURNED_IN, 100, 100, "pool_paid"),
        (TURNED_IN, 100, 101, "start"),
    ],
)
def test_shared_hunt_quota_crosses_maps_but_not_ordinary_dailies(two_mounted_maps, stage, paid, day, kind):
    """Match saved active and paid siblings while retaining a normal daily offer."""
    quests, models, mounted = two_mounted_maps
    saved = {"stages": {3502: stage}, "daily_payout_days": {3502: paid} if paid is not None else {}}
    if day is not None:
        saved["world_day"] = day
    targets = target_histories(
        quests,
        models,
        [3503, 5261],
        saved_states={"4:0": saved},
        mounted=mounted,
    )["models"]["4:0"]
    treasure, daily = targets[3503], targets[5261]
    assert treasure["daily"]["kind"] == kind
    assert treasure["daily"]["treasure_map_item_id"] == 25602
    if kind.startswith("pool_"):
        assert treasure["reason"] == "daily_" + kind
        assert treasure["daily"]["blocking_mission_ids"] == [3502]
        assert "turn_ins" not in treasure
    else:
        assert treasure["turn_ins"] == [3503]
    assert daily["daily"]["kind"] == ("start" if day is not None else "calendar_unverified")
    assert daily["turn_ins"] == [5261]


def test_accepted_hunt_remains_resumable_after_world_reset(two_mounted_maps):
    """A later date cannot open a different hunt while the prior one is pending."""
    quests, models, mounted = two_mounted_maps
    snapshot = {"stages": {3502: ACCEPTED}, "world_day": 101}
    rows = target_histories(
        quests,
        models,
        [3502, 3503],
        saved_states={"4:0": snapshot},
        mounted=mounted,
    )["models"]["4:0"]
    assert rows[3502]["daily"]["kind"] == "resume"
    assert rows[3502]["turn_ins"] == [3502]
    assert rows[3503]["reason"] == "daily_pool_active"


def test_another_model_does_not_inherit_the_treasure_quota(two_mounted_maps):
    """Treat the quota as role-local even for a second model of the same profession."""
    quests, models, mounted = two_mounted_maps
    same_class = models | {"4:1": models["4:0"]}
    saved = {"4:0": {"stages": {3502: ACCEPTED}, "world_day": 100}, "4:1": {"stages": {}, "world_day": 100}}
    rows = target_histories(quests, same_class, [3503], saved_states=saved, mounted=mounted)["models"]
    assert rows["4:0"][3503]["reason"] == "daily_pool_active"
    assert rows["4:1"][3503]["daily"]["kind"] == "start"

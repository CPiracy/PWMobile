"""Exercise authored contributions and native progression edges before building a world."""

from pathlib import Path

import pytest
from attach_quest_barrier import Barrier, check_chain, check_stock, lesson_source

from pwm.config.base import read_profile_document

DOCUMENT = read_profile_document(Path(__file__).parents[2] / "config/acceptance/quest-barrier.toml")


def test_complete_barrier_requires_distinct_receipts_and_a_single_terminal_threshold():
    """Cover both the construction sequence and the separate improvement lesson."""
    pack = Barrier.model_validate(DOCUMENT)
    assert pack.ids == {4233, 4234, 4235, 4236, 4237, 4238, 4239}
    assert pack.chain == [4230, 4232, 4233, 4235, 4236, 4237, 4238, 4239, 4234, 4280, 4281]
    with pytest.raises(ValueError):
        Barrier.model_validate(DOCUMENT | {"improvement": 4237})
    with pytest.raises(ValueError):
        Barrier.model_validate(DOCUMENT | {"contributions": DOCUMENT["contributions"][:1] * 6})


def test_admission_checks_both_directions_and_the_native_automatic_flag():
    """Reject shortcuts, extra predecessors and accidentally detached automatic stages."""
    row = {"AutoAccept": "1", "AutoComit": "0", "LogicID1": "-1", "LogicID2": "-1"}
    rule = {"m_LowLevel": 239, "m_PreMisIDOr": [44, -1], "m_IsLoop": -1}
    link = (False, {"NextMisID0": 45}, (3, 47))
    assert check_chain(44, 45, link, 47, row, rule, True) == 239
    for previous, incoming, native, when in [
        (43, link, rule, True),
        (44, (False, {"NextMisID0": 46}, (3, 47)), rule, True),
        (44, link, rule | {"m_PreMisIDNot": [460]}, True),
        (44, link, rule | {"m_IsLoop": 1}, True),
        (44, link, rule, False),
    ]:
        with pytest.raises(ValueError, match="45"):
            check_chain(previous, 45, incoming, 47, row, native, when)


def test_stock_is_a_real_nonpremium_source_for_every_step():
    """Require a source even when several distinct stages spend the same material."""
    pack = Barrier.model_validate(DOCUMENT)
    offers = {
        str(step.material): {"id": step.material, "currency": 0, "quantity": 1, "price": 5}
        for step in pack.contributions
    }
    assert check_stock(pack.contributions, offers) == 60
    for invalid in ({"currency": 1}, {"quantity": 2}, {"price": 0}):
        with pytest.raises(ValueError, match="2000"):
            check_stock(pack.contributions, offers | {"2000": offers["2000"] | invalid})


def test_lesson_uses_only_the_real_equipped_rating_and_a_usable_bound_pack():
    """Reject flat bonuses and an unlock outside the level of the lesson."""
    lesson = Barrier.model_validate(DOCUMENT).lesson
    artifact = {"m_SkillCombat": 450, "m_BaseColor": 2, "m_SkillId": 15}
    pack = {"m_IsChest": True, "m_CanUse": True, "m_BindType": 1, "m_MinLevelRequire": 50}
    actual = lesson_source(lesson, 99, artifact, pack, 239, 1)
    assert actual["artifacts"]["13"]["equipped_rating"] == 450
    assert actual["artifacts"]["13"]["acquisition_material"] == {"item_id": 2584, "position": 0}
    for pre, rule, item in [
        (240, artifact, pack),
        (1, artifact | {"m_SkillCombat": 0}, pack),
        (99, artifact, pack | {"m_CanUse": False}),
    ]:
        with pytest.raises(ValueError, match="rating"):
            lesson_source(lesson, pre, rule, item, 239, 1)
